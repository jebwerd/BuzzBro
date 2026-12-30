from datetime import date, datetime, timedelta

import pytest
from conftest import CHICAGO, NOW, at

from haircut_agent import scheduling


@pytest.mark.parametrize(
    ("start", "problem"),
    [
        (at(21, 13), None),
        (at(21, 18, 15), None),  # finishes exactly at closing
        (at(21, 18, 30), "outside"),
        (at(21, 23, 30), "outside"),  # would finish the next day
        (at(19, 9, 30), "too soon"),
        (at(18, 12), "past"),
        (at(24, 12), "closed"),  # Sunday
        (at(21, 13, 10), "quarter hour"),
        (at(21, 15), "taken"),
        (at(21, 14, 15), "taken"),  # ends at 3:00, leaving no gap
        (at(21, 14), None),
        (NOW + timedelta(days=60), "ahead"),
    ],
)
def test_slot_problem(config, start, problem):
    busy = [(at(21, 15), at(21, 15, 45))]
    result = scheduling.slot_problem(start, config.services["skin fade"], config, busy, NOW)
    assert result is None if problem is None else problem in result


def test_open_windows_go_around_busy_times(config):
    busy = [(at(21, 15), at(21, 15, 45))]
    day = date(2027, 1, 21)
    windows = scheduling.open_windows(day, day, config.services["skin fade"], config, busy, NOW)
    assert windows == [(at(21, 10), at(21, 14)), (at(21, 16), at(21, 18, 15))]


def test_opening_time_holds_across_daylight_saving(config):
    now = datetime(2027, 3, 10, 9, tzinfo=CHICAGO)
    first, last = date(2027, 3, 12), date(2027, 3, 16)  # clocks change on Mar 14
    windows = scheduling.open_windows(first, last, config.services["haircut"], config, [], now)
    friday, tuesday = windows[0][0], windows[-1][0]
    assert (friday.hour, tuesday.hour) == (10, 10)
    assert friday.utcoffset() != tuesday.utcoffset()


def test_say_time():
    assert scheduling.say_time(at(21, 9, 5)) == "Thursday, January 21 at 9:05 AM"
