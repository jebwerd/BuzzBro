from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from haircut_agent.bookings import Bookings
from haircut_agent.calendars import OwnerCalendar
from haircut_agent.cli import EXAMPLE
from haircut_agent.config import load_config
from haircut_agent.tools import Toolbox

CHICAGO = ZoneInfo("America/Chicago")
CALLER = "+15555550100"
NOW = datetime(2027, 1, 19, 9, 0, tzinfo=CHICAGO)  # a Tuesday


def at(day, hour, minute=0):
    return datetime(2027, 1, day, hour, minute, tzinfo=CHICAGO)


@pytest.fixture
def config():
    return load_config(EXAMPLE)


@pytest.fixture
def bookings(tmp_path):
    return Bookings(tmp_path / "bookings.db", CHICAGO)


@pytest.fixture
def make_toolbox(config, bookings):
    def make(caller=CALLER, calendar=None):
        calendar = calendar or OwnerCalendar(None, CHICAGO)
        return Toolbox(config, bookings, calendar, caller, now=lambda: NOW)

    return make
