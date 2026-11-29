from datetime import UTC, datetime, timedelta

import pytest

from agrovigilance.domain.alert_policy import LastAlert, should_alert
from agrovigilance.domain.spraying_window import Assessment, Level

NOW = datetime(2026, 11, 27, 12, tzinfo=UTC)


def assessment(level, hours_ahead=10):
    return Assessment(level, NOW + timedelta(hours=hours_ahead), ())


def last(level, hours_ago):
    return LastAlert(level, NOW - timedelta(hours=hours_ago))


def test_first_alert_waits_for_the_eve():
    assert not should_alert(assessment(Level.POSTPONE, hours_ahead=25), None, NOW)
    assert should_alert(assessment(Level.POSTPONE, hours_ahead=24), None, NOW)
    assert should_alert(assessment(Level.OK, hours_ahead=2), None, NOW)


def test_same_level_never_repeats():
    assert not should_alert(assessment(Level.POSTPONE), last(Level.POSTPONE, hours_ago=20), NOW)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (Level.OK, Level.ATTENTION),
        (Level.ATTENTION, Level.POSTPONE),
        (Level.POSTPONE, Level.NO_WINDOW),
    ],
)
def test_getting_worse_alerts_right_away(before, after):
    assert should_alert(assessment(after), last(before, hours_ago=0), NOW)


def test_getting_better_waits_the_minimum_interval():
    assert not should_alert(assessment(Level.OK), last(Level.ATTENTION, hours_ago=3.9), NOW)
    assert should_alert(assessment(Level.OK), last(Level.ATTENTION, hours_ago=4), NOW)
