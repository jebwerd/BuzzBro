"""Availability rules. No AI in here, so all of it can be tested exactly."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from .config import Config, Service

STEP = timedelta(minutes=15)
Period = tuple[datetime, datetime]


def overlaps(start: datetime, end: datetime, busy: list[Period], gap: timedelta) -> bool:
    return any(b_start < end + gap and start < b_end + gap for b_start, b_end in busy)


def slot_problem(
    start: datetime, service: Service, config: Config, busy: list[Period], now: datetime
) -> str | None:
    """Why a time can't be booked, or None if it can."""
    if start < now + config.min_notice:
        return "that time is too soon or already past"
    if start > now + config.book_ahead:
        return f"bookings only open {config.book_ahead.days} days ahead"
    if start.minute % 15 or start.second or start.microsecond:
        return "appointments start on the quarter hour"
    if start.weekday() not in config.hours:
        return "the shop is closed that day"
    opens, closes = config.hours[start.weekday()]
    end = start + service.duration
    if end.date() != start.date() or start.time() < opens or end.time() > closes:
        return "that is outside opening hours"
    if overlaps(start, end, busy, config.buffer):
        return "that time is taken"
    return None


def open_windows(
    first: date, last: date, service: Service, config: Config, busy: list[Period], now: datetime
) -> list[Period]:
    """Ranges of possible start times, such as 10:00 to 11:15, in date order.

    Ranges are shorter to say out loud than a list of slots, and they still let Claude answer
    "do you have anything at three?".
    """
    windows: list[Period] = []
    day = first
    while day <= last:
        if day.weekday() in config.hours:
            opens, closes = config.hours[day.weekday()]
            start = datetime.combine(day, opens, config.tz)
            closing = datetime.combine(day, closes, config.tz)
            previous_open = False
            while start + service.duration <= closing:
                is_open = slot_problem(start, service, config, busy, now) is None
                if is_open and previous_open:
                    windows[-1] = (windows[-1][0], start)
                elif is_open:
                    windows.append((start, start))
                previous_open = is_open
                start += STEP
        day += timedelta(days=1)
    return windows


def say_time(moment: datetime) -> str:
    """A date and time that reads well aloud, such as 'Thursday, January 21 at 11:30 AM'."""
    clock = f"{moment:%I:%M %p}".lstrip("0")
    return f"{moment:%A, %B} {moment.day} at {clock}"
