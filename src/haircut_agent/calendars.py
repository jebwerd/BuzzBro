"""Reads the owner's calendar, and publishes bookings as one."""

from __future__ import annotations

import time as clock
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from .bookings import Booking
from .scheduling import Period

CACHE_SECONDS = 60


class CalendarUnavailable(Exception):
    """The owner's calendar couldn't be read, so availability is unknown."""


class OwnerCalendar:
    """Busy times from a private .ics link. With no link, nothing is busy."""

    def __init__(self, url: str | None, tz: ZoneInfo):
        self.url = url
        self.tz = tz
        self._calendar: icalendar.Calendar | None = None
        self._fetched = 0.0

    def busy(self, first: date, last: date) -> list[Period]:
        if not self.url:
            return []
        periods = []
        for event in recurring_ical_events.of(self._load()).between(first, last):
            # "Transparent" is how calendars mark events that show you as free.
            if event.get("TRANSP") == "TRANSPARENT" or event.get("STATUS") == "CANCELLED":
                continue
            periods.append((self._local(event.start), self._local(event.end)))
        return periods

    def _load(self) -> icalendar.Calendar:
        if self._calendar is None or clock.monotonic() - self._fetched > CACHE_SECONDS:
            try:
                response = httpx.get(self.url, timeout=5, follow_redirects=True)
                response.raise_for_status()
                self._calendar = icalendar.Calendar.from_ical(response.content)
            except (httpx.HTTPError, ValueError) as error:
                # Leave the link out of the message: anyone who has it can read the calendar.
                self._calendar = None
                raise CalendarUnavailable(type(error).__name__) from None
            self._fetched = clock.monotonic()
        return self._calendar

    def _local(self, value: date | datetime) -> datetime:
        if not isinstance(value, datetime):  # all-day event
            return datetime.combine(value, time.min, self.tz)
        if value.tzinfo is None:
            return value.replace(tzinfo=self.tz)
        return value.astimezone(self.tz)


def bookings_feed(bookings: list[Booking], shop_name: str, now: datetime) -> bytes:
    """An .ics feed the owner can subscribe to from their phone's calendar."""
    calendar = icalendar.Calendar()
    calendar.add("prodid", "-//haircut-agent//EN")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", f"{shop_name} bookings")
    for booking in bookings:
        event = icalendar.Event()
        event.add("uid", f"booking-{booking.id}@haircut-agent")
        event.add("dtstamp", now)
        event.add("dtstart", booking.start)
        event.add("dtend", booking.end)
        event.add("summary", f"{booking.service}: {booking.name}")
        event.add("description", booking.phone)
        calendar.add_component(event)
    calendar.add_missing_timezones()
    return calendar.to_ical()
