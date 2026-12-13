"""Entrega de alertas no banco (V0015, ADR-0037): colunas, CHECKs, aviso só no commit, pendentes,
marcação, lock por linha e a passada completa com repositórios reais."""

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg import errors

from agrovigilance.application.send_alerts import send_pending
from agrovigilance.domain.alert_delivery import SkipReason
from agrovigilance.domain.alert_policy import should_alert
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_profile import Bound, BoundKind, Severity
from agrovigilance.domain.spraying_window import Assessment, Level, Violation
from agrovigilance.infrastructure.database.core.alert_deliveries.repository import (
    AlertDeliveryRepository,
)
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from agrovigilance.infrastructure.database.core.producer_contacts.repository import (
    ProducerContactRepository,
)
from scripts.migrate import migrate
from tests.integration.migrations_helper import migrate_up_to

pytestmark = pytest.mark.integration

SP = ZoneInfo("America/Sao_Paulo")
SCHEDULED = datetime(2030, 6, 11, 15, tzinfo=SP)  # bem no futuro: só `now` explícito decide
WIND = Bound(BoundKind.MAX, 10, 12, reason="deriva", source="Antuniassi")
TOO_WINDY = Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING)
PHONE = "+5527999990000"


def assessment(level, scheduled=SCHEDULED):
    if level is Level.POSTPONE:
        return Assessment(level, scheduled, (TOO_WINDY,), scheduled + timedelta(hours=3))
    return Assessment(level, scheduled, ())


def open_schedule(conn, tenant, scheduled, field="f1"):
    """O agendamento em aberto do talhão no snapshot (CA16); `None` = nenhum."""
    conn.execute(
        "INSERT INTO read.field_snapshot (tenant_id, field_id, scheduled_spraying_for)"
        " VALUES (%s, %s, %s)"
        " ON CONFLICT (tenant_id, field_id) DO UPDATE SET scheduled_spraying_for = EXCLUDED.scheduled_spraying_for",
        (tenant, field, scheduled),
    )


def record(conn, tenant, level, created_at, scheduled=SCHEDULED, field="f1", **snapshot):
    """Grava sem anti-spam: aqui o que importa é a entrega, não a decisão. O agendamento fica aberto."""
    open_schedule(conn, tenant, scheduled, field)
    return AlertRepository(conn).record_if(
        tenant, field, assessment(level, scheduled), created_at, lambda last: True, **snapshot
    )


def add_contact(conn, tenant, phone=PHONE):
    conn.execute(
        "INSERT INTO core.producer_contacts (producer_id, name, phone) VALUES (%s, 'Pai', %s)",
        (tenant, phone),
    )


def state(conn):
    return conn.execute(
        "SELECT level, sent_at IS NOT NULL, skip_reason FROM core.alerts ORDER BY created_at"
    ).fetchall()


class RecordingChannel:
    name = "console"

    def __init__(self):
        self.sent = []

    def send(self, phone, text):
        self.sent.append((phone, text))


def drain(conn, channel, now):
    return send_pending(
        pending=AlertRepository(conn),
        contacts=ProducerContactRepository(conn),
        deliveries=AlertDeliveryRepository(conn),
        channel=channel,
        now=now,
    )


def at(day, hour, minute=0):
    return datetime(2030, 6, day, hour, minute, tzinfo=SP)


# --- CA11 / CA15: colunas e CHECKs da V0015 ---


def test_ca11_alert_stores_what_the_snapshot_had_and_pending_returns_it(conn, tenant):
    record(
        conn,
        tenant,
        Level.POSTPONE,
        at(10, 12),
        product="Opera",
        product_class=ProductClass.FUNGICIDE,
        equipment=Equipment.DRONE,
    )

    assert conn.execute("SELECT product, product_class, equipment FROM core.alerts").fetchone() == (
        "Opera",
        "fungicida",
        "drone",
    )
    with AlertRepository(conn).claim() as groups:
        [alert] = groups[0].pending
    assert (alert.product, alert.product_class, alert.equipment) == (
        "Opera",
        ProductClass.FUNGICIDE,
        Equipment.DRONE,
    )


def test_ca11_without_snapshot_data_the_columns_are_null(conn, tenant):
    record(conn, tenant, Level.OK, at(10, 12))
    assert conn.execute("SELECT product, product_class, equipment FROM core.alerts").fetchone() == (
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    "assignment",
    [
        "product_class = 'veneno'",
        "equipment = 'foguete'",
        "skipped_at = now(), skip_reason = 'porque_sim'",
        "skipped_at = now()",  # motivo e data nulos juntos
        "skip_reason = 'expired'",
        "sent_at = now(), skipped_at = now(), skip_reason = 'expired'",  # enviado e pulado
    ],
)
def test_ca15_checks_refuse_inconsistent_rows(conn, tenant, assignment):
    record(conn, tenant, Level.OK, at(10, 12))
    with pytest.raises(errors.CheckViolation):
        conn.execute(f"UPDATE core.alerts SET {assignment}")


@pytest.mark.parametrize("reason", [r.value for r in SkipReason])
def test_ca15_valid_skip_is_accepted(conn, tenant, reason):
    record(conn, tenant, Level.OK, at(10, 12))
    conn.execute(f"UPDATE core.alerts SET skipped_at = now(), skip_reason = '{reason}'")


def test_ca15_pending_index_ignores_sent_and_skipped(conn):
    defs = [
        r[0]
        for r in conn.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'alerts'")
        if "sent_at IS NULL" in r[0]
    ]
    assert defs and all("skipped_at IS NULL" in d for d in defs)


def test_ca15_v0015_keeps_old_alerts_with_null_product_and_equipment(db, tmp_path):
    migrate_up_to(db, 14, tmp_path)
    with psycopg.connect(db, autocommit=True) as conn:
        producer = conn.execute(
            "INSERT INTO core.producers (name) VALUES ('P') RETURNING id"
        ).fetchone()[0]
        for level, sent in (("ok", None), ("attention", at(10, 9))):
            conn.execute(
                "INSERT INTO core.alerts (tenant_id, field_id, scheduled_for, level, created_at, sent_at)"
                " VALUES (%s, 'f1', %s, %s, %s, %s)",
                (str(producer), SCHEDULED, level, at(10, 8), sent),
            )
        before = conn.execute(
            "SELECT id, tenant_id, field_id, scheduled_for, level, suggested_start, created_at, sent_at"
            " FROM core.alerts ORDER BY level"
        ).fetchall()

        applied = migrate(db)

        assert applied == ["V0015__alert_delivery.sql", "V0016__alert_deliveries.sql"]
        after = conn.execute(
            "SELECT id, tenant_id, field_id, scheduled_for, level, suggested_start, created_at, sent_at"
            " FROM core.alerts ORDER BY level"
        ).fetchall()
        assert after == before and len(after) == 2
        assert (
            conn.execute(
                "SELECT product, product_class, equipment, skipped_at, skip_reason FROM core.alerts"
            ).fetchall()
            == [(None, None, None, None, None)] * 2
        )


# --- CA2: o aviso só sai no commit ---


@pytest.fixture
def listener(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("LISTEN core_alerts")
        yield conn


def notifications(listener, wait=0.5):
    return [n.payload for n in listener.notifies(timeout=wait)]


def test_ca2_recorded_alert_notifies_exactly_once_with_its_id(conn, tenant, listener):
    record(conn, tenant, Level.OK, at(10, 12))

    alert_id = str(conn.execute("SELECT id FROM core.alerts").fetchone()[0])
    assert notifications(listener) == [alert_id]


def test_ca2_notice_is_sent_in_the_commit_not_before(db, conn, tenant, listener):
    with psycopg.connect(db) as writer, writer.transaction():  # transação do chamador em volta
        record(writer, tenant, Level.OK, at(10, 12))
        assert notifications(listener) == []  # gravado, mas ainda sem commit
    assert len(notifications(listener)) == 1


def test_ca2_rollback_sends_no_notice_and_leaves_no_alert(db, conn, tenant, listener):
    with psycopg.connect(db) as writer, pytest.raises(RuntimeError), writer.transaction():
        record(writer, tenant, Level.OK, at(10, 12))
        raise RuntimeError("falha depois do record_if")

    assert notifications(listener) == []
    assert state(conn) == []


def test_ca2_anti_spam_refusal_sends_no_notice(conn, tenant, listener):
    refused = AlertRepository(conn).record_if(
        tenant, "f1", assessment(Level.OK), at(10, 12), lambda last: False
    )

    assert refused is False
    assert notifications(listener) == []


def test_ca2_failed_write_sends_no_notice(conn, tenant, listener):
    broken = Assessment(Level.NO_WINDOW, SCHEDULED, (TOO_WINDY, TOO_WINDY))  # PK das violações
    with pytest.raises(errors.UniqueViolation):
        AlertRepository(conn).record_if(tenant, "f1", broken, at(10, 12), lambda last: True)

    assert notifications(listener) == []


def test_ca2_one_notice_per_recorded_alert(conn, tenant, listener):
    record(conn, tenant, Level.OK, at(10, 12))
    record(conn, tenant, Level.POSTPONE, at(10, 13))

    ids = [str(r[0]) for r in conn.execute("SELECT id FROM core.alerts ORDER BY created_at")]
    assert notifications(listener) == ids


# --- CA5/CA6/CA7/CA8/CA9: pendentes e marcação com o banco real ---


def test_pending_groups_carry_field_timezone_violations_and_last_sent_level(conn, tenant):
    record(conn, tenant, Level.POSTPONE, at(10, 12))
    with AlertRepository(conn).claim() as groups:
        [group] = groups
        [alert] = group.pending
        assert group.last_sent_level is None
        assert (alert.tenant_id, alert.field_id, alert.field_name) == (tenant, "f1", "Café")
        assert alert.timezone == SP and alert.level is Level.POSTPONE
        assert alert.scheduled_for == SCHEDULED
        assert alert.suggested_start == SCHEDULED + timedelta(hours=3)
        [v] = alert.violations
        assert (v.condition, v.value, v.bound.ideal, v.bound.reason, v.bound.source) == (
            "wind_max_kmh",
            14.2,
            10,
            "deriva",
            "Antuniassi",
        )
        AlertRepository(conn).mark_sent(alert.id, at(10, 13))

    record(conn, tenant, Level.NO_WINDOW, at(10, 14))
    with AlertRepository(conn).claim() as groups:
        [group] = groups
        assert [a.level for a in group.pending] == [Level.NO_WINDOW]  # o enviado não é pendente
        assert group.last_sent_level is Level.POSTPONE


def test_each_schedule_is_its_own_group(conn, tenant):
    record(conn, tenant, Level.OK, at(10, 12))
    record(conn, tenant, Level.OK, at(10, 12), scheduled=SCHEDULED + timedelta(hours=1))
    with AlertRepository(conn).claim() as groups:
        assert sorted(len(g.pending) for g in groups) == [1, 1]


def test_mark_sent_and_mark_skipped_are_readable_back_and_exclusive(conn, tenant):
    record(conn, tenant, Level.OK, at(10, 12))
    record(conn, tenant, Level.ATTENTION, at(10, 13))
    repo = AlertRepository(conn)
    with repo.claim() as groups:
        old, new = (
            groups[0].pending if groups[0].pending[0].level is Level.OK else groups[0].pending[::-1]
        )
        repo.mark_skipped(old.id, SkipReason.SUPERSEDED, at(10, 14))
        repo.mark_sent(new.id, at(10, 14))

    assert conn.execute(
        "SELECT level, sent_at, skipped_at, skip_reason FROM core.alerts ORDER BY created_at"
    ).fetchall() == [
        ("ok", None, at(10, 14), "superseded"),
        ("attention", at(10, 14), None, None),
    ]
    with repo.claim() as groups:
        assert groups == []


def test_the_pass_of_the_ca6_example_sends_only_the_first_postpone(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    record(conn, tenant, Level.POSTPONE, at(10, 20))
    first = drain(conn, channel, at(10, 20, 30))
    record(conn, tenant, Level.NO_WINDOW, at(10, 22))
    held_night = drain(conn, channel, at(10, 22, 30))
    record(conn, tenant, Level.POSTPONE, at(11, 2))
    held_late = drain(conn, channel, at(11, 2, 30))
    morning = drain(conn, channel, at(11, 6))

    assert first.sent == 1 and held_night.quiet == 1 and held_late.quiet == 2
    assert morning.sent == 0 and len(channel.sent) == 1
    assert state(conn) == [
        ("postpone", True, None),
        ("no_window", False, "superseded"),
        ("postpone", False, "unchanged"),
    ]


def test_ca4_ca5_held_overnight_goes_out_at_six_the_newest_only(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    record(conn, tenant, Level.ATTENTION, at(10, 21, 30))
    record(conn, tenant, Level.NO_WINDOW, at(11, 3))

    assert drain(conn, channel, at(11, 5, 59)).sent == 0
    assert state(conn) == [("attention", False, None), ("no_window", False, None)]

    result = drain(conn, channel, at(11, 6))

    assert result.sent == 1 and len(channel.sent) == 1
    assert state(conn) == [("attention", False, "superseded"), ("no_window", True, None)]


def test_ca7_expired_alert_is_marked_and_never_sent(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    record(conn, tenant, Level.POSTPONE, at(10, 12))

    result = drain(conn, channel, SCHEDULED + timedelta(minutes=1))

    assert channel.sent == [] and result.skipped.get(SkipReason.EXPIRED, 0) == 1
    assert state(conn) == [("postpone", False, "expired")]


def test_ca8_every_contact_receives_and_no_contact_waits_with_a_warning(conn, tenant, caplog):
    channel = RecordingChannel()
    record(conn, tenant, Level.OK, at(10, 12))

    with caplog.at_level(logging.WARNING):
        result = drain(conn, channel, at(10, 13))
    assert result.no_contact == 1 and state(conn) == [("ok", False, None)]
    assert any(
        r.levelno == logging.WARNING and tenant in r.getMessage() and "f1" in r.getMessage()
        for r in caplog.records
    )

    add_contact(conn, tenant, "+5527999990001")
    add_contact(conn, tenant, "+5527999990002")
    drain(conn, channel, at(10, 14))

    assert sorted(p for p, _ in channel.sent) == ["+5527999990001", "+5527999990002"]
    assert state(conn) == [("ok", True, None)]


def test_contacts_are_only_the_producers_own(conn, tenant):
    other = conn.execute(
        "INSERT INTO core.producers (name) VALUES ('Outro') RETURNING id"
    ).fetchone()[0]
    add_contact(conn, tenant, "+5527999990001")
    add_contact(conn, str(other), "+5527999990009")

    assert ProducerContactRepository(conn).phones(tenant) == ["+5527999990001"]
    assert ProducerContactRepository(conn).phones("00000000-0000-7000-8000-000000000000") == []


def test_ca9_channel_failure_leaves_it_pending_and_the_next_pass_sends(conn, tenant, caplog):
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))

    class Broken:
        name = "console"

        def send(self, phone, text):
            raise ConnectionError("canal fora")

    with caplog.at_level(logging.ERROR):
        result = drain(conn, Broken(), at(10, 13))
    assert result.failed == 1 and state(conn) == [("ok", False, None)]
    assert conn.execute("SELECT sent_at FROM core.alerts").fetchone() == (None,)

    channel = RecordingChannel()
    drain(conn, channel, at(10, 14))
    assert len(channel.sent) == 1 and state(conn) == [("ok", True, None)]


def test_invariant_losing_the_notice_only_delays_the_alert(conn, tenant):
    # Sem LISTEN nem aviso: o alerta está na tabela e a varredura entrega.
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))
    channel = RecordingChannel()

    assert drain(conn, channel, at(10, 13)).sent == 1
    assert state(conn) == [("ok", True, None)]


# --- CA12: dois notifiers ao mesmo tempo ---


def test_ca12_two_notifiers_never_send_the_same_alert_twice(db, conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))
    sent, inner = [], []

    with psycopg.connect(db, autocommit=True) as conn_b:

        class Rival:
            """O notifier B roda uma passada inteira enquanto o A está dentro do envio."""

            name = "console"

            def send(self, phone, text):
                sent.append("A")
                inner.append(drain(conn_b, RecordingChannelInto(sent, "B"), at(10, 13)))

        drain(conn, Rival(), at(10, 13))

    assert sent == ["A"]  # o B pulou a linha travada e não enviou
    assert inner[0].sent == 0
    assert state(conn) == [("ok", True, None)]


class RecordingChannelInto:
    name = "console"

    def __init__(self, sink, name):
        self.sink, self.label = sink, name

    def send(self, phone, text):
        self.sink.append(self.label)


def test_ca12_a_second_pass_after_the_first_finished_finds_nothing(db, conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))
    first, second = RecordingChannel(), RecordingChannel()

    drain(conn, first, at(10, 13))
    with psycopg.connect(db, autocommit=True) as conn_b:
        drain(conn_b, second, at(10, 13))

    assert len(first.sent) == 1 and second.sent == []


def test_ca12_locked_alert_stays_unmarked_if_the_first_notifier_fails(db, conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))

    class Crash:
        name = "console"

        def send(self, phone, text):
            raise KeyboardInterrupt  # queda do processo no meio do envio

    with pytest.raises(KeyboardInterrupt):
        drain(conn, Crash(), at(10, 13))

    with psycopg.connect(db, autocommit=True) as conn_b:
        rest = RecordingChannel()
        drain(conn_b, rest, at(10, 13))
    assert len(rest.sent) == 1  # o lock soltou e o alerta não se perdeu


def test_now_in_utc_works_like_local(conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.OK, at(10, 12))
    channel = RecordingChannel()

    drain(conn, channel, at(10, 13).astimezone(UTC))

    assert len(channel.sent) == 1


# --- MUT-2: o último enviado, não o primeiro ---


def test_worsening_after_a_later_sent_level_is_sent(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    record(conn, tenant, Level.POSTPONE, at(10, 8))
    drain(conn, channel, at(10, 8, 30))
    record(conn, tenant, Level.OK, at(10, 13))
    drain(conn, channel, at(10, 13, 30))
    record(conn, tenant, Level.POSTPONE, at(10, 18))

    assert drain(conn, channel, at(10, 18, 30)).sent == 1
    assert state(conn) == [("postpone", True, None), ("ok", True, None), ("postpone", True, None)]


# --- ARCH-3 / ADV-1: o lock é por agendamento ---


def test_ca5_ca12_two_notifiers_never_split_one_schedule(db, conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.POSTPONE, at(10, 8))
    sent_by_b = RecordingChannel()

    with (
        psycopg.connect(db, autocommit=True) as conn_b,
        psycopg.connect(db, autocommit=True) as conn_w,
    ):
        with AlertRepository(conn).claim():  # o notifier A está com o agendamento
            record(
                conn_w, tenant, Level.NO_WINDOW, at(10, 9)
            )  # o worker grava um mais novo no meio
            result_b = drain(conn_b, sent_by_b, at(10, 10))
        assert sent_by_b.sent == [] and result_b.sent == 0  # B não manda nem o velho nem o novo
        assert state(conn) == [("postpone", False, None), ("no_window", False, None)]

        later = RecordingChannel()
        drain(conn, later, at(10, 11))

    assert len(later.sent) == 1  # só o mais recente
    assert state(conn) == [("postpone", False, "superseded"), ("no_window", True, None)]


# --- ARCH-2 / BLAST-2: commit por agendamento ---


def test_a_failure_in_a_later_schedule_keeps_the_marks_of_the_earlier_ones(conn, tenant):
    other = conn.execute(
        "INSERT INTO core.producers (name) VALUES ('Outro') RETURNING id"
    ).fetchone()[0]
    farm = conn.execute(
        "INSERT INTO core.farms (producer_id, name, region, timezone)"
        " VALUES (%s, 'Sítio', 'ES', 'America/Sao_Paulo') RETURNING id",
        (other,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO core.fields (producer_id, field_id, farm_id, name, crop, latitude, longitude)"
        " VALUES (%s, 'f9', %s, 'Outro talhão', 'cafe', -19.0, -40.0)",
        (other, farm),
    )
    add_contact(conn, tenant, "+5527999990001")
    add_contact(conn, str(other), "+5527999990002")
    record(conn, tenant, Level.OK, at(10, 12))
    record(conn, str(other), Level.OK, at(10, 12), field="f9")

    class Contacts(ProducerContactRepository):
        def phones(self, tenant_id):
            if tenant_id == str(other):
                raise RuntimeError("banco caiu")
            return super().phones(tenant_id)

    with pytest.raises(RuntimeError):
        send_pending(
            pending=AlertRepository(conn),
            contacts=Contacts(conn),
            deliveries=AlertDeliveryRepository(conn),
            channel=RecordingChannel(),
            now=at(10, 13),
        )

    assert sorted(
        conn.execute("SELECT tenant_id, sent_at IS NOT NULL FROM core.alerts").fetchall()
    ) == (sorted([(tenant, True), (str(other), False)]))


# --- CA16: agendamento remarcado ou concluído ---


def test_ca16_pending_of_a_rescheduled_spraying_is_superseded_not_sent(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    record(conn, tenant, Level.NO_WINDOW, at(10, 23))  # segurado pelo silêncio
    assert drain(conn, channel, at(10, 23, 30)).quiet == 1
    second = SCHEDULED + timedelta(days=1)  # remarcado para o dia seguinte
    record(conn, tenant, Level.OK, at(11, 5), scheduled=second)

    drain(conn, channel, at(11, 6))

    assert (
        len(channel.sent) == 1
        and "12/06" in channel.sent[0][1].text()
        and "11/06" not in channel.sent[0][1].text()
    )
    assert state(conn) == [("no_window", False, "superseded"), ("ok", True, None)]


@pytest.mark.parametrize("snapshot", ["none", "no_row"])
def test_ca16_concluded_schedule_or_missing_snapshot_is_superseded(conn, tenant, snapshot):
    add_contact(conn, tenant)
    record(conn, tenant, Level.POSTPONE, at(10, 12))
    if snapshot == "none":
        open_schedule(conn, tenant, None)
    else:
        conn.execute("DELETE FROM read.field_snapshot")
    channel = RecordingChannel()

    result = drain(conn, channel, at(10, 13))

    assert channel.sent == [] and result.skipped.get(SkipReason.SUPERSEDED, 0) == 1
    assert state(conn) == [("postpone", False, "superseded")]


# --- CA17: alerta superseded não conta como "último" para o anti-spam ---


def worker_record(conn, tenant, level, created_at, scheduled):
    """Como o worker: agendamento aberto no snapshot + anti-spam real."""
    open_schedule(conn, tenant, scheduled)
    a = assessment(level, scheduled)
    return AlertRepository(conn).record_if(
        tenant, "f1", a, created_at, lambda last: should_alert(a, last, created_at)
    )


def test_ca17_reopened_schedule_is_evaluated_again_and_its_level_is_sent(conn, tenant):
    add_contact(conn, tenant)
    channel = RecordingChannel()
    s2 = SCHEDULED + timedelta(hours=3)
    assert worker_record(conn, tenant, Level.NO_WINDOW, at(10, 22), SCHEDULED)
    assert drain(conn, channel, at(10, 22, 30)).quiet == 1
    assert worker_record(conn, tenant, Level.OK, at(11, 5), s2)  # remarcado
    drain(conn, channel, at(11, 6))  # sai o OK de S2; o no_window de S1 vira superseded
    assert len(channel.sent) == 1

    # Volta ao horário original: o no_window superseded não conta como "último".
    assert worker_record(conn, tenant, Level.NO_WINDOW, at(11, 7), SCHEDULED)
    drain(conn, channel, at(11, 7, 30))

    assert len(channel.sent) == 2 and "11/06 às 15:00" in channel.sent[1][1].text()
    assert "não há janela boa" in channel.sent[1][1].text().lower()


def test_ca17_without_superseded_history_the_anti_spam_decides_as_before(conn, tenant):
    assert worker_record(conn, tenant, Level.NO_WINDOW, at(10, 22), SCHEDULED)
    assert not worker_record(conn, tenant, Level.NO_WINDOW, at(10, 23), SCHEDULED)  # mesmo nível
    repo = AlertRepository(conn)
    with repo.claim() as groups:
        repo.mark_skipped(groups[0].pending[0].id, SkipReason.UNCHANGED, at(10, 23))
    # Pulado por outro motivo (não superseded) continua sendo o último alerta.
    assert not worker_record(conn, tenant, Level.NO_WINDOW, at(10, 23, 30), SCHEDULED)
    assert len(state(conn)) == 1


# --- MUT-7: o grupo é lido depois do lock ---


class LateLock:
    """Proxy da conexão do B: antes do lock do agendamento, deixa o A fazer a passada inteira."""

    def __init__(self, conn, before_lock):
        self._conn, self._before = conn, before_lock

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, query, *args, **kwargs):
        if "pg_try_advisory_lock" in str(query) and self._before:
            self._before.pop()()
        return self._conn.execute(query, *args, **kwargs)


def test_ca12_b_listed_before_a_and_locks_after_a_finished_does_not_resend(db, conn, tenant):
    add_contact(conn, tenant)
    record(conn, tenant, Level.POSTPONE, at(10, 8))
    sent_a, sent_b = RecordingChannel(), RecordingChannel()
    with psycopg.connect(db, autocommit=True) as raw_b:
        late_b = LateLock(raw_b, [lambda: drain(conn, sent_a, at(10, 9))])
        send_pending(
            pending=AlertRepository(late_b),
            contacts=ProducerContactRepository(raw_b),
            deliveries=AlertDeliveryRepository(raw_b),
            channel=sent_b,
            now=at(10, 9),
        )

    assert len(sent_a.sent) == 1 and sent_b.sent == []


# --- PY-2: a marcação só confirma na hora em autocommit ---


def test_claim_refuses_a_connection_that_is_not_autocommit(db, tenant):
    with (
        psycopg.connect(db) as not_autocommit,
        pytest.raises(ValueError, match="autocommit"),
        AlertRepository(not_autocommit).claim(),
    ):
        pass
