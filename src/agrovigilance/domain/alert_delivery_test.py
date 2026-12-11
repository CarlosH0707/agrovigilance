"""Silêncio e regra de quem sai (CA4, CA5, CA6, CA7). Pura: nada de banco nem canal."""

import itertools
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from agrovigilance.domain.alert_delivery import Alert, SkipReason, is_quiet, select
from agrovigilance.domain.spraying_window import Level

SP = ZoneInfo("America/Sao_Paulo")  # UTC-3, sem horário de verão desde 2019
T0 = datetime(2026, 12, 10, 12, tzinfo=UTC)
SCHEDULED = T0 + timedelta(days=1)


def alert(n, level=Level.OK, created=None, scheduled=SCHEDULED):
    return Alert(
        id=f"a{n}",
        tenant_id="t1",
        field_id="f1",
        field_name="Café",
        timezone=SP,
        scheduled_for=scheduled,
        level=level,
        created_at=created or T0 + timedelta(minutes=n),
        suggested_start=scheduled + timedelta(hours=3) if level is Level.POSTPONE else None,
    )


def skipped(selection):
    return {a.id: reason for a, reason in selection.skip}


# --- CA4: horário de silêncio no fuso da fazenda ---


@pytest.mark.parametrize(
    ("local", "quiet"),
    [
        ("20:59", False),
        ("21:00", True),
        ("23:30", True),
        ("00:00", True),
        ("05:59", True),
        ("06:00", False),
        ("12:00", False),
    ],
)
def test_ca4_quiet_hours_borders_in_the_farm_timezone(local, quiet):
    hour, minute = map(int, local.split(":"))
    now = datetime(2026, 12, 10, hour, minute, tzinfo=SP)
    assert is_quiet(now, SP) is quiet
    assert is_quiet(now.astimezone(UTC), SP) is quiet  # o mesmo instante em UTC
    # O fuso do servidor (Kiritimati, UTC+14) não influi.
    assert is_quiet(now.astimezone(ZoneInfo("Pacific/Kiritimati")), SP) is quiet


def test_ca4_quiet_follows_the_farm_not_the_instant():
    # 01:00 UTC é 22:00 em São Paulo (silêncio) e 10:00 em Tóquio (não).
    now = datetime(2026, 12, 10, 1, tzinfo=UTC)
    assert is_quiet(now, SP)
    assert not is_quiet(now, ZoneInfo("Asia/Tokyo"))


# --- CA5: só o mais recente ---


def test_ca5_only_the_newest_pending_is_sent_the_others_are_superseded():
    old, mid, new = alert(1, Level.OK), alert(2, Level.ATTENTION), alert(3, Level.POSTPONE)

    result = select([old, new, mid], None, T0 + timedelta(hours=1))

    assert result.send == new
    assert skipped(result) == {"a1": SkipReason.SUPERSEDED, "a2": SkipReason.SUPERSEDED}


def test_ca5_single_pending_is_sent_and_nothing_is_skipped():
    only = alert(1, Level.NO_WINDOW)
    result = select([only], None, T0 + timedelta(hours=1))
    assert result.send == only and result.skip == ()


def test_ca5_every_pending_ends_up_sent_or_skipped_exactly_once_whatever_the_order():
    pending = [alert(1, Level.OK), alert(2, Level.ATTENTION), alert(3, Level.POSTPONE)]
    for order in itertools.permutations(pending):
        for last in (None, Level.OK, Level.POSTPONE):
            result = select(list(order), last, T0 + timedelta(hours=1))
            handled = [a.id for a, _ in result.skip] + ([result.send.id] if result.send else [])
            assert sorted(handled) == ["a1", "a2", "a3"]
            if result.send is not None:
                assert result.send.id == "a3"  # nunca outro além do mais novo


# --- CA6: sem novidade ---


def test_ca6_same_level_as_last_sent_is_unchanged():
    new = alert(2, Level.POSTPONE)
    result = select([new], Level.POSTPONE, T0 + timedelta(hours=1))
    assert result.send is None
    assert skipped(result) == {"a2": SkipReason.UNCHANGED}


def test_ca6_different_level_from_last_sent_is_sent():
    assert select([alert(2, Level.NO_WINDOW)], Level.POSTPONE, T0).send is not None
    assert select([alert(2, Level.OK)], Level.NO_WINDOW, T0).send is not None


def test_ca6_postpone_no_window_postpone_overnight_sends_nothing():
    # postpone saiu às 20h; às 6h estão pendentes no_window (22h) e postpone (2h).
    no_window = alert(1, Level.NO_WINDOW)
    postpone = alert(2, Level.POSTPONE)

    result = select([no_window, postpone], Level.POSTPONE, T0 + timedelta(hours=1))

    assert result.send is None
    assert skipped(result) == {"a1": SkipReason.SUPERSEDED, "a2": SkipReason.UNCHANGED}


def test_ca6_compares_with_the_last_sent_not_with_the_older_pending():
    # O pendente mais velho tem o mesmo nível do enviado, mas o mais novo é o que conta.
    old, new = alert(1, Level.POSTPONE), alert(2, Level.NO_WINDOW)
    assert select([old, new], Level.POSTPONE, T0).send == new


# --- CA7: vencido ---


def test_ca7_pending_whose_schedule_has_passed_is_expired_not_sent():
    late = alert(1, Level.POSTPONE)
    result = select([late], None, SCHEDULED + timedelta(minutes=1))
    assert result.send is None
    assert skipped(result) == {"a1": SkipReason.EXPIRED}


def test_ca7_schedule_exactly_now_is_expired_one_second_earlier_is_not():
    a = alert(1, Level.POSTPONE)
    assert select([a], None, SCHEDULED).send is None
    assert skipped(select([a], None, SCHEDULED)) == {"a1": SkipReason.EXPIRED}
    assert select([a], None, SCHEDULED - timedelta(seconds=1)).send == a


def test_ca7_same_level_before_the_schedule_is_not_expired():
    result = select([replace(alert(1, Level.OK))], Level.OK, SCHEDULED - timedelta(hours=1))
    assert skipped(result) == {"a1": SkipReason.UNCHANGED}


# --- CA16: agendamento remarcado ou concluído ---


def test_ca16_pending_of_a_schedule_that_is_no_longer_open_is_superseded_not_sent():
    old, new = alert(1, Level.NO_WINDOW), alert(2, Level.POSTPONE)

    result = select([old, new], None, T0 + timedelta(hours=1), schedule_open=False)

    assert result.send is None
    assert skipped(result) == {"a1": SkipReason.SUPERSEDED, "a2": SkipReason.SUPERSEDED}


def test_ca16_open_schedule_is_the_default_and_changes_nothing():
    only = alert(1, Level.NO_WINDOW)
    assert select([only], None, T0, schedule_open=True) == select([only], None, T0)
    assert select([only], None, T0).send == only
