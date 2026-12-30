from datetime import date, timedelta

import httpx
import icalendar
import pytest
from conftest import CHICAGO, NOW, at

from haircut_agent.bookings import Booking
from haircut_agent.calendars import CalendarUnavailable, OwnerCalendar, bookings_feed
from haircut_agent.tools import ToolError

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:lunch
DTSTAMP:20270101T000000Z
DTSTART;TZID=America/Chicago:20270105T120000
DTEND;TZID=America/Chicago:20270105T130000
RRULE:FREQ=WEEKLY;BYDAY=TU,WE,TH
SUMMARY:Lunch
END:VEVENT
BEGIN:VEVENT
UID:birthday
DTSTAMP:20270101T000000Z
DTSTART;VALUE=DATE:20270121
DTEND;VALUE=DATE:20270122
TRANSP:TRANSPARENT
SUMMARY:Birthday
END:VEVENT
BEGIN:VEVENT
UID:vacation
DTSTAMP:20270101T000000Z
DTSTART;VALUE=DATE:20270122
DTEND;VALUE=DATE:20270123
SUMMARY:Vacation
END:VEVENT
END:VCALENDAR
"""
URL = "https://calendar.example/secret-link.ics"


def respond(monkeypatch, status, content=b""):
    def get(url, **options):
        return httpx.Response(status, content=content, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)


def test_reads_recurring_and_all_day_events(monkeypatch):
    respond(monkeypatch, 200, ICS)
    busy = OwnerCalendar(URL, CHICAGO).busy(date(2027, 1, 21), date(2027, 1, 23))
    # The birthday is marked free, so it doesn't block anything.
    assert sorted(busy) == [(at(21, 12), at(21, 13)), (at(22, 0), at(23, 0))]


def test_owner_events_block_bookings(monkeypatch, make_toolbox):
    respond(monkeypatch, 200, ICS)
    toolbox = make_toolbox(calendar=OwnerCalendar(URL, CHICAGO))
    with pytest.raises(ToolError, match="taken"):
        toolbox.run("book", {"service": "haircut", "start": "2027-01-21T12:30", "name": "Jo"})


def test_nothing_is_booked_when_the_calendar_is_down(monkeypatch, make_toolbox, bookings):
    respond(monkeypatch, 500)
    calendar = OwnerCalendar(URL, CHICAGO)
    with pytest.raises(CalendarUnavailable) as error:
        calendar.busy(date(2027, 1, 21), date(2027, 1, 22))
    assert "secret-link" not in str(error.value)
    with pytest.raises(ToolError, match="take a message"):
        make_toolbox(calendar=calendar).run(
            "book", {"service": "haircut", "start": "2027-01-21T14:00", "name": "Jo"}
        )
    assert bookings.upcoming(NOW) == []


def test_feed_round_trips():
    start = at(21, 14)
    end = start + timedelta(minutes=30)
    booking = Booking(7, "Jo", "+15555550100", "haircut", start, end)
    calendar = icalendar.Calendar.from_ical(bookings_feed([booking], "Example Cuts", NOW))
    event = calendar.walk("VEVENT")[0]
    assert (event.start, event.end) == (start, end)
    assert event["SUMMARY"] == "haircut: Jo"
