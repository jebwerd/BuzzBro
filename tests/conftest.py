from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from buzzbro.bookings import Bookings
from buzzbro.calendars import OwnerCalendar
from buzzbro.cli import EXAMPLE
from buzzbro.config import load_config
from buzzbro.tools import Toolbox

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
