"""Uma passada do notifier (CA4 a CA9, CA13): fakes atrás das portas, sem banco nem canal."""

import logging
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from agrovigilance.application.send_alerts import send_pending
from agrovigilance.domain.alert_delivery import Alert, Group, SkipReason
from agrovigilance.domain.alert_text import render
from agrovigilance.domain.spraying_window import Level

SP = ZoneInfo("America/Sao_Paulo")  # UTC-3
SCHEDULED = datetime(2026, 12, 20, 15, tzinfo=SP)
NOON = datetime(2026, 12, 10, 12, tzinfo=SP)


def alert(n, level=Level.OK, tenant="t1", field="f1", scheduled=SCHEDULED, created=None):
    return Alert(
        id=f"a{n}",
        tenant_id=tenant,
        field_id=field,
        field_name=f"Talhão {field}",
        timezone=SP,
        scheduled_for=scheduled,
        level=level,
        created_at=created or NOON - timedelta(hours=10) + timedelta(minutes=n),
        suggested_start=scheduled + timedelta(hours=3) if level is Level.POSTPONE else None,
    )


class FakePending:
    def __init__(self, *groups):
        self.groups = list(groups)
        self.sent, self.skipped, self.claims = [], [], 0

    @contextmanager
    def claim(self):
        self.claims += 1
        yield self.groups

    def mark_sent(self, alert_id, now):
        self.sent.append(alert_id)

    def mark_skipped(self, alert_id, reason, now):
        self.skipped.append((alert_id, reason))


class FakeContacts:
    def __init__(self, by_tenant):
        self.by_tenant = by_tenant

    def phones(self, tenant_id):
        return list(self.by_tenant.get(tenant_id, []))


class FakeChannel:
    name = "console"

    def __init__(self, fail_for=()):
        self.sent, self.fail_for = [], set(fail_for)

    def send(self, phone, message):
        if phone in self.fail_for:
            raise ConnectionError("canal fora")
        self.sent.append((phone, message))


def run(pending, contacts, channel, now=NOON):
    return send_pending(
        pending=pending, contacts=contacts, deliveries=FakeDeliveries(), channel=channel, now=now
    )


def one(*alerts, last=None):
    return FakePending(Group(tuple(alerts), last))


# --- CA1/CA9: envio, e sent_at só depois do canal ---


def test_ca1_sends_the_rendered_text_and_marks_it_sent():
    a = alert(1, Level.POSTPONE)
    pending, channel = one(a), FakeChannel()

    result = run(pending, FakeContacts({"t1": ["+5527999990000"]}), channel)

    assert channel.sent == [("+5527999990000", render(a))]
    assert pending.sent == ["a1"] and pending.skipped == []
    assert result.sent == 1


def test_ca8_goes_to_every_contact_of_the_producer_and_only_to_them():
    pending, channel = one(alert(1)), FakeChannel()
    contacts = FakeContacts(
        {"t1": ["+5527999990001", "+5527999990002"], "outro": ["+5527999990003"]}
    )

    run(pending, contacts, channel)

    assert sorted(p for p, _ in channel.sent) == ["+5527999990001", "+5527999990002"]
    assert pending.sent == ["a1"]  # marcado uma vez só, não uma por contato


def test_ca8_no_contact_keeps_it_pending_with_a_warning_naming_tenant_and_field(caplog):
    pending, channel = one(alert(1, tenant="produtor-x", field="grota")), FakeChannel()

    with caplog.at_level(logging.WARNING):
        result = run(pending, FakeContacts({}), channel)

    assert channel.sent == [] and pending.sent == [] and pending.skipped == []
    assert result.no_contact == 1 and result.sent == 0
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("produtor-x" in r.getMessage() and "grota" in r.getMessage() for r in warnings)


def test_ca8_contact_added_later_is_picked_up_by_the_next_pass():
    pending, channel = one(alert(1)), FakeChannel()
    contacts = FakeContacts({})
    run(pending, contacts, channel)
    contacts.by_tenant["t1"] = ["+5527999990000"]

    run(pending, contacts, channel)

    assert pending.sent == ["a1"] and len(channel.sent) == 1


def test_ca9_channel_failure_keeps_pending_logs_and_does_not_raise(caplog):
    pending, channel = one(alert(1)), FakeChannel(fail_for={"+5527999990000"})

    with caplog.at_level(logging.ERROR):
        result = run(pending, FakeContacts({"t1": ["+5527999990000"]}), channel)

    assert pending.sent == [] and pending.skipped == []
    assert result.failed == 1 and result.sent == 0
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


def test_ca9_next_pass_tries_again():
    pending, contacts = one(alert(1)), FakeContacts({"t1": ["+5527999990000"]})
    run(pending, contacts, FakeChannel(fail_for={"+5527999990000"}))
    assert pending.sent == []

    result = run(pending, contacts, FakeChannel())

    assert pending.sent == ["a1"] and result.sent == 1


def test_ca9_sent_at_only_after_every_contact_succeeded():
    pending = one(alert(1))
    contacts = FakeContacts({"t1": ["+5527999990001", "+5527999990002"]})
    channel = FakeChannel(fail_for={"+5527999990002"})  # o segundo contato falha

    result = run(pending, contacts, channel)

    assert pending.sent == []  # pelo menos uma vez: o primeiro recebe de novo na próxima
    assert result.failed == 1


def test_ca9_one_failing_alert_does_not_stop_the_others():
    pending = FakePending(
        Group((alert(1, field="f1"),), None), Group((alert(2, field="f2", tenant="t2"),), None)
    )
    contacts = FakeContacts({"t1": ["+5527999990001"], "t2": ["+5527999990002"]})

    result = run(pending, contacts, FakeChannel(fail_for={"+5527999990001"}))

    assert pending.sent == ["a2"]
    assert (result.sent, result.failed) == (1, 1)


def test_sent_and_skipped_never_overlap_for_the_same_alert():
    older, newer = alert(1, Level.OK), alert(2, Level.POSTPONE)
    pending = one(older, newer)

    run(pending, FakeContacts({"t1": ["+5527999990000"]}), FakeChannel())

    assert pending.sent == ["a2"]
    assert pending.skipped == [("a1", SkipReason.SUPERSEDED)]


# --- CA4: silêncio ---


@pytest.mark.parametrize(
    ("hour", "minute", "sent"),
    [(20, 59, True), (21, 0, False), (5, 59, False), (6, 0, True)],
)
def test_ca4_borders_of_the_quiet_hours_in_the_farm_timezone(hour, minute, sent):
    day = 10 if hour >= 12 else 11  # 05:59 e 06:00 do dia seguinte; o agendamento é dia 20
    now = datetime(2026, 12, day, hour, minute, tzinfo=SP).astimezone(
        UTC
    )  # a suíte roda em Kiritimati
    pending, channel = one(alert(1)), FakeChannel()

    result = run(pending, FakeContacts({"t1": ["+5527999990000"]}), channel, now=now)

    assert (pending.sent == ["a1"]) is sent
    assert result.sent == int(sent) and result.quiet == int(not sent)
    if not sent:
        assert channel.sent == [] and pending.skipped == []  # segura: continua pendente


def test_ca4_quiet_holds_even_what_would_be_skipped():
    # Nada é marcado no silêncio: a decisão (mais recente, sem novidade) vem às 6h.
    pending = one(alert(1, Level.OK), alert(2, Level.POSTPONE), last=Level.POSTPONE)
    now = datetime(2026, 12, 11, 2, tzinfo=SP)

    run(pending, FakeContacts({"t1": ["+5527999990000"]}), FakeChannel(), now=now)

    assert pending.sent == [] and pending.skipped == []


def test_ca4_each_alert_uses_its_own_farm_timezone():
    tokyo = ZoneInfo("Asia/Tokyo")
    # 23:00 em São Paulo (silêncio) é 11:00 do dia seguinte em Tóquio.
    now = datetime(2026, 12, 10, 23, tzinfo=SP)
    sp_alert = alert(1, field="sp")
    tokyo_alert = replace(alert(2, field="tk", tenant="t2"), timezone=tokyo)
    pending = FakePending(Group((sp_alert,), None), Group((tokyo_alert,), None))
    contacts = FakeContacts({"t1": ["+5527999990001"], "t2": ["+5527999990002"]})

    run(pending, contacts, FakeChannel(), now=now)

    assert pending.sent == ["a2"]


# --- CA5/CA6/CA7: marcação ---


def test_ca5_ca6_ca7_skips_are_marked_with_their_reason_and_counted():
    superseded_group = Group(
        (alert(1, Level.OK, field="f1"), alert(2, Level.ATTENTION, field="f1")), None
    )
    unchanged_group = Group((alert(3, Level.POSTPONE, field="f2"),), Level.POSTPONE)
    expired_group = Group(
        (alert(4, Level.OK, field="f3", scheduled=NOON - timedelta(hours=1)),), None
    )
    pending = FakePending(superseded_group, unchanged_group, expired_group)

    result = run(pending, FakeContacts({"t1": ["+5527999990000"]}), FakeChannel())

    assert sorted(pending.skipped) == [
        ("a1", SkipReason.SUPERSEDED),
        ("a3", SkipReason.UNCHANGED),
        ("a4", SkipReason.EXPIRED),
    ]
    assert pending.sent == ["a2"]
    assert result.sent == 1
    assert result.skipped.get(SkipReason.SUPERSEDED, 0) == 1
    assert result.skipped.get(SkipReason.UNCHANGED, 0) == 1
    assert result.skipped.get(SkipReason.EXPIRED, 0) == 1


def test_ca7_expired_is_not_sent_even_with_contacts():
    pending, channel = (
        one(alert(1, scheduled=NOON - timedelta(minutes=1))),
        FakeChannel(),
    )
    run(pending, FakeContacts({"t1": ["+5527999990000"]}), channel)
    assert channel.sent == [] and pending.skipped == [("a1", SkipReason.EXPIRED)]


def test_ca6_unchanged_is_marked_without_needing_a_contact():
    pending = one(alert(1, Level.POSTPONE), last=Level.POSTPONE)
    run(pending, FakeContacts({}), FakeChannel())
    assert pending.skipped == [("a1", SkipReason.UNCHANGED)]


def test_empty_pass_counts_zero_everywhere():
    result = run(FakePending(), FakeContacts({}), FakeChannel())
    assert (result.sent, result.quiet, result.no_contact, result.failed) == (0, 0, 0, 0)
    assert sum(result.skipped.values()) == 0


def test_no_contact_in_one_group_does_not_block_the_next_producers():
    pending = FakePending(
        Group((alert(1, tenant="sem-contato", field="f1"),), None),
        Group((alert(2, tenant="t2", field="f2"),), None),
    )

    result = run(pending, FakeContacts({"t2": ["+5527999990002"]}), FakeChannel())

    assert pending.sent == ["a2"] and result.no_contact == 1 and result.sent == 1


def test_counters_add_up_across_groups():
    quiet_now = datetime(2026, 12, 10, 23, tzinfo=SP)
    quiet = FakePending(
        Group((alert(1, field="f1"),), None),
        Group((alert(2, field="f2"), alert(3, field="f2")), None),
    )
    assert run(quiet, FakeContacts({}), FakeChannel(), now=quiet_now).quiet == 3

    groups = [Group((alert(n, tenant=f"t{n}", field=f"f{n}"),), None) for n in (1, 2, 3)]
    assert run(FakePending(*groups), FakeContacts({}), FakeChannel()).no_contact == 3

    contacts = FakeContacts({f"t{n}": ["+5527999990000"] for n in (1, 2, 3)})
    assert run(FakePending(*groups), contacts, FakeChannel()).sent == 3
    failing = FakeChannel(fail_for={"+5527999990000"})
    assert run(FakePending(*groups), contacts, failing).failed == 3

    superseded = FakePending(
        Group((alert(1, field="f1"), alert(2, field="f1")), None),
        Group((alert(3, field="f2"), alert(4, field="f2")), None),
    )
    result = run(superseded, FakeContacts({}), FakeChannel())
    assert result.skipped.get(SkipReason.SUPERSEDED, 0) == 2


def test_ca16_group_of_a_schedule_no_longer_open_is_superseded_and_not_sent():
    pending = FakePending(Group((alert(1, Level.NO_WINDOW),), None, schedule_open=False))
    channel = FakeChannel()

    result = run(pending, FakeContacts({"t1": ["+5527999990000"]}), channel)

    assert channel.sent == [] and pending.sent == []
    assert pending.skipped == [("a1", SkipReason.SUPERSEDED)]
    assert result.skipped.get(SkipReason.SUPERSEDED, 0) == 1


# --- whatsapp-channel: entrega por contato (CA5, CA6, CA7, invariantes) ---
# Interface assumida (spec, "Desenho escolhido"): `send_pending(pending=, contacts=, deliveries=,
# channel=, now=)`; `Channel.name` é o valor gravado em `channel`; `Channel.send` devolve o id do provedor.


class DeliveryChannel:
    name = "whatsapp"

    def __init__(self, fail_for=()):
        self.calls, self.fail_for = [], set(fail_for)

    def send(self, phone, message):
        self.calls.append((phone, message))
        if phone in self.fail_for:
            raise ConnectionError("canal fora")
        return f"wamid.{phone[-4:]}"


class FakeDeliveries:
    def __init__(self):
        self.rows = []  # (alert_id, phone, channel, provider_id, now)

    def delivered(self, alert_id):
        return {r[1] for r in self.rows if r[0] == alert_id}

    def record(self, alert_id, phone, channel, provider_id, now):
        assert (alert_id, phone) not in {(r[0], r[1]) for r in self.rows}  # UNIQUE no banco
        self.rows.append((alert_id, phone, channel, provider_id, now))


def run2(pending, contacts, channel, deliveries, now=NOON):
    return send_pending(
        pending=pending, contacts=contacts, channel=channel, deliveries=deliveries, now=now
    )


A, B, C = "+5527999990001", "+5527999990002", "+5527999990003"


def test_ca5_records_one_delivery_per_contact_with_provider_id_and_marks_sent_after():
    a = alert(1)
    pending, channel, deliveries = one(a), DeliveryChannel(), FakeDeliveries()

    result = run2(pending, FakeContacts({"t1": [A, B]}), channel, deliveries)

    assert sorted(deliveries.rows) == [
        ("a1", A, "whatsapp", "wamid.0001", NOON),
        ("a1", B, "whatsapp", "wamid.0002", NOON),
    ]
    assert [m for _, m in channel.calls] == [render(a), render(a)]  # a mensagem vem do domínio
    assert pending.sent == ["a1"] and result.sent == 1


def test_ca7_console_style_channel_without_provider_id_is_recorded_with_none():
    class Console:
        name = "console"

        def send(self, phone, message):
            return None

    deliveries = FakeDeliveries()
    run2(one(alert(1)), FakeContacts({"t1": [A]}), Console(), deliveries)

    assert [(r[1], r[2], r[3]) for r in deliveries.rows] == [(A, "console", None)]


def test_ca6_partial_failure_keeps_pending_records_the_others_and_attempts_everyone():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    channel = DeliveryChannel(fail_for={A})

    result = run2(pending, FakeContacts({"t1": [A, B, C]}), channel, deliveries)

    assert [p for p, _ in channel.calls] == [A, B, C]  # o erro do primeiro não para os outros
    assert deliveries.delivered("a1") == {B, C}
    assert pending.sent == []
    assert (result.sent, result.failed) == (0, 1)


def test_ca6_next_pass_sends_only_to_contacts_without_delivery_then_marks_sent():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    contacts = FakeContacts({"t1": [A, B, C]})
    run2(pending, contacts, DeliveryChannel(fail_for={A, C}), deliveries)

    second = DeliveryChannel(fail_for={C})
    run2(pending, contacts, second, deliveries)
    assert [p for p, _ in second.calls] == [A, C]  # B já recebeu
    assert pending.sent == []

    third = DeliveryChannel()
    result = run2(pending, contacts, third, deliveries)

    assert [p for p, _ in third.calls] == [C]
    assert pending.sent == ["a1"] and result.sent == 1
    assert deliveries.delivered("a1") == {A, B, C}


def test_invariant_nobody_receives_twice_whatever_the_failure_pattern():
    contacts = [A, B, C, "+5527999990004"]
    patterns = [  # quem falha em cada passada; a última passada não falha ninguém
        [
            set(),
        ],
        [{A}, set()],
        [set(contacts), set(contacts), set()],
        [{A, B}, {B, C}, {C}, set()],
        [{C}, {C}, {C}, {C}, set()],
        [set(contacts[:3]), set(contacts[1:]), set(contacts[::2]), set()],
    ]
    for passes in patterns:
        pending, deliveries = one(alert(1)), FakeDeliveries()
        contact_port = FakeContacts({"t1": contacts})
        successes = []
        for failing in passes:
            if pending.sent:  # completo: o banco não devolveria o alerta como pendente
                break
            channel = DeliveryChannel(fail_for=failing)
            run2(pending, contact_port, channel, deliveries)
            successes += [p for p, _ in channel.calls if p not in failing]
        assert sorted(successes) == sorted(contacts), passes  # exatamente uma vez cada
        assert pending.sent == ["a1"], passes


def test_ca5_sent_at_waits_for_contacts_added_after_a_partial_delivery():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    contacts = FakeContacts({"t1": [A, B]})
    run2(pending, contacts, DeliveryChannel(fail_for={B}), deliveries)
    contacts.by_tenant["t1"].append(C)  # contato novo antes de completar

    channel = DeliveryChannel()
    run2(pending, contacts, channel, deliveries)

    assert sorted(p for p, _ in channel.calls) == [B, C]
    assert pending.sent == ["a1"]
    assert deliveries.delivered("a1") == {A, B, C}


def test_ca5_contact_removed_after_delivery_does_not_block_sent_at():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    contacts = FakeContacts({"t1": [A, B]})
    run2(pending, contacts, DeliveryChannel(fail_for={B}), deliveries)
    contacts.by_tenant["t1"] = [A]  # B saiu; A (já entregue) é o único contato atual

    channel = DeliveryChannel()
    run2(pending, contacts, channel, deliveries)

    assert channel.calls == []
    assert pending.sent == ["a1"]


def test_ca5_sent_at_needs_the_current_contacts_not_just_any_delivery():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    deliveries.rows.append(("a1", "+5500000000000", "whatsapp", "x", NOON))  # ex-contato
    channel = DeliveryChannel()

    run2(pending, FakeContacts({"t1": [A]}), channel, deliveries)

    assert [p for p, _ in channel.calls] == [A] and pending.sent == ["a1"]


def test_invariant_no_delivery_is_recorded_for_a_failed_send():
    pending, deliveries = one(alert(1)), FakeDeliveries()
    run2(pending, FakeContacts({"t1": [A]}), DeliveryChannel(fail_for={A}), deliveries)
    assert deliveries.rows == []


def test_invariant_quiet_hours_send_and_record_nothing():
    pending, deliveries, channel = one(alert(1)), FakeDeliveries(), DeliveryChannel()
    night = datetime(2026, 12, 11, 2, tzinfo=SP)

    run2(pending, FakeContacts({"t1": [A]}), channel, deliveries, now=night)

    assert channel.calls == [] and deliveries.rows == [] and pending.sent == []


def test_invariant_superseded_alert_gets_no_delivery():
    older, newer = alert(1, Level.OK), alert(2, Level.POSTPONE)
    pending, deliveries = one(older, newer), FakeDeliveries()

    run2(pending, FakeContacts({"t1": [A]}), DeliveryChannel(), deliveries)

    assert deliveries.delivered("a1") == set() and deliveries.delivered("a2") == {A}
    assert pending.skipped == [("a1", SkipReason.SUPERSEDED)]


def test_invariant_no_contact_still_holds_without_deliveries(caplog):
    pending, deliveries = one(alert(1)), FakeDeliveries()
    with caplog.at_level(logging.WARNING):
        result = run2(pending, FakeContacts({}), DeliveryChannel(), deliveries)
    assert result.no_contact == 1 and pending.sent == [] and deliveries.rows == []


def test_record_failure_stops_the_pass_instead_of_sending_to_the_others_unrecorded():
    class DbDown(FakeDeliveries):
        def record(self, *args):
            raise OSError("server closed the connection unexpectedly")

    pending, channel = one(alert(1)), DeliveryChannel()

    with pytest.raises(OSError):
        run2(pending, FakeContacts({"t1": [A, B, C]}), channel, DbDown())

    assert [p for p, _ in channel.calls] == [A]  # só o contato cujo registro falhou
    assert pending.sent == []


def test_render_failure_counts_as_failure_of_that_alert_only(monkeypatch):
    from agrovigilance.application import send_alerts

    real = send_alerts.render

    def broken_for_a1(a):
        if a.id == "a1":
            raise ValueError("fuso inválido")
        return real(a)

    monkeypatch.setattr(send_alerts, "render", broken_for_a1)
    pending = FakePending(
        Group((alert(1, field="f1"),), None), Group((alert(2, field="f2", tenant="t2"),), None)
    )
    contacts = FakeContacts({"t1": [A], "t2": [B]})

    result = run2(pending, contacts, DeliveryChannel(), FakeDeliveries())

    assert pending.sent == ["a2"] and (result.sent, result.failed) == (1, 1)
