"""What Claude can do during a call, and the checks that run before anything is saved."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from . import scheduling
from .bookings import Booking, BookingError, Bookings
from .calendars import CalendarUnavailable, OwnerCalendar
from .config import Config, Service

# Twilio sends these in place of a number when caller ID is hidden.
HIDDEN_NUMBERS = {"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"}


class ToolError(Exception):
    """A problem Claude should hear about and explain to the caller."""


def _tool(name: str, description: str, required: list[str], /, **properties: Any) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


_START = {"type": "string", "description": "Start time, YYYY-MM-DDTHH:MM in the shop's time zone."}
_BOOKING_ID = {"type": "integer", "description": "The id from list_my_bookings."}

TOOL_DEFINITIONS = [
    _tool(
        "find_openings",
        "Find when a service can start. Returns ranges of start times on the quarter hour. Call "
        "this before offering or agreeing to any time. Searches up to 14 days at once.",
        ["service", "first_date", "last_date"],
        service={"type": "string"},
        first_date={"type": "string", "description": "YYYY-MM-DD"},
        last_date={"type": "string", "description": "YYYY-MM-DD"},
    ),
    _tool(
        "book",
        "Book an appointment. First read the service, day and time back to the caller and get a "
        "yes. The caller's phone number is attached automatically.",
        ["service", "start", "name"],
        service={"type": "string"},
        start=_START,
        name={"type": "string", "description": "The caller's name."},
        callback_number={
            "type": "string",
            "description": "Only when a tool says caller ID is hidden: the number they give.",
        },
    ),
    _tool(
        "list_my_bookings",
        "List upcoming bookings made from the number that is calling.",
        [],
    ),
    _tool(
        "reschedule",
        "Move one of the caller's bookings, after they say yes to the new time.",
        ["booking_id", "start"],
        booking_id=_BOOKING_ID,
        start=_START,
    ),
    _tool(
        "cancel",
        "Cancel one of the caller's bookings, after they say yes to cancelling it.",
        ["booking_id"],
        booking_id=_BOOKING_ID,
    ),
    _tool(
        "take_message",
        "Save a message for the owner. Use it when you can't help or the caller wants a person.",
        ["name", "message"],
        name={"type": "string"},
        message={"type": "string"},
        callback_number={
            "type": "string",
            "description": "Only when a tool says caller ID is hidden: the number they give.",
        },
    ),
]


class Toolbox:
    """The tools for one call.

    The caller's number comes from the phone network, not from Claude, so nobody can talk the
    agent into opening someone else's booking.
    """

    def __init__(
        self,
        config: Config,
        bookings: Bookings,
        calendar: OwnerCalendar,
        caller: str | None,
        now: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self.bookings = bookings
        self.calendar = calendar
        self.caller = caller if _is_phone(caller) and caller not in HIDDEN_NUMBERS else None
        self.now = now or (lambda: datetime.now(config.tz))
        self._handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "find_openings": self.find_openings,
            "book": self.book,
            "list_my_bookings": self.list_my_bookings,
            "reschedule": self.reschedule,
            "cancel": self.cancel,
            "take_message": self.take_message,
        }

    def run(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            raise ToolError(f"unknown tool: {name}")
        try:
            inspect.signature(handler).bind(**arguments)
        except TypeError as error:
            raise ToolError(f"bad arguments for {name}: {error}") from None
        try:
            return handler(**arguments)
        except BookingError as error:
            raise ToolError(str(error)) from error
        except CalendarUnavailable as error:
            raise ToolError(
                "the calendar can't be checked right now, so nothing can be booked; "
                "offer to take a message"
            ) from error

    def find_openings(self, service: str, first_date: str, last_date: str) -> dict[str, Any]:
        chosen = self._service(service)
        first, last = max(_date(first_date), self.now().date()), _date(last_date)
        if last < first:
            raise ToolError("those dates are in the past or out of order")
        if last - first > timedelta(days=14):
            raise ToolError("search at most 14 days at once")
        windows = scheduling.open_windows(
            first, last, chosen, self.config, self._busy(first, last), self.now()
        )
        return {
            "openings": [
                {
                    "day": f"{start:%A} {start.date()}",
                    "earliest_start": f"{start:%H:%M}",
                    "latest_start": f"{end:%H:%M}",
                }
                for start, end in windows
            ]
        }

    def book(
        self, service: str, start: str, name: str, callback_number: str | None = None
    ) -> dict[str, Any]:
        chosen = self._service(service)
        phone = self._phone(callback_number)
        name = _required_text(name, "name")
        begins = self._start(start)
        self._require_open(begins, chosen)
        booking_id = self.bookings.add(
            name,
            phone,
            chosen.name,
            begins,
            begins + chosen.duration,
            gap=self.config.buffer,
            now=self.now(),
            limit=self.config.max_upcoming,
        )
        return {"booked": True, "booking_id": booking_id, "when": scheduling.say_time(begins)}

    def list_my_bookings(self) -> dict[str, Any]:
        return {
            "bookings": [
                {"id": b.id, "service": b.service, "when": scheduling.say_time(b.start)}
                for b in self._my_bookings()
            ]
        }

    def reschedule(self, booking_id: int, start: str) -> dict[str, Any]:
        booking = self._my_booking(booking_id)
        length = booking.end - booking.start
        begins = self._start(start)
        self._require_open(begins, Service(booking.service, length, 0), ignore=booking.id)
        self.bookings.move(booking.id, begins, begins + length, gap=self.config.buffer)
        return {"rescheduled": True, "when": scheduling.say_time(begins)}

    def cancel(self, booking_id: int) -> dict[str, Any]:
        booking = self._my_booking(booking_id)
        self.bookings.cancel(booking.id)
        return {"cancelled": True, "was": scheduling.say_time(booking.start)}

    def take_message(
        self, name: str, message: str, callback_number: str | None = None
    ) -> dict[str, Any]:
        phone = self._phone(callback_number)
        body = _required_text(message, "message", limit=1000)
        self.bookings.add_message(_required_text(name, "name"), phone, body, self.now())
        return {"saved": True}

    # Helpers

    def _service(self, name: str) -> Service:
        service = self.config.services.get(str(name).strip().lower())
        if service is None:
            raise ToolError(f"unknown service; choose from {', '.join(self.config.services)}")
        return service

    def _phone(self, callback_number: str | None) -> str:
        if self.caller:
            return self.caller
        digits = re.sub(r"[^\d+]", "", callback_number or "")
        if len(digits) == 10 and digits.isdigit():
            digits = f"+1{digits}"
        if not _is_phone(digits):
            raise ToolError(
                "caller ID is hidden; ask for a callback number with area code and pass it as "
                "callback_number"
            )
        return digits

    def _my_bookings(self) -> list[Booking]:
        if self.caller is None:
            raise ToolError("caller ID is hidden, so bookings can't be looked up; take a message")
        return self.bookings.upcoming(self.now(), self.caller)

    def _my_booking(self, booking_id: int) -> Booking:
        for booking in self._my_bookings():
            if booking.id == booking_id:
                return booking
        raise ToolError("this caller has no booking with that id")

    def _start(self, value: str) -> datetime:
        try:
            start = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            raise ToolError(f"{value!r} is not a YYYY-MM-DDTHH:MM time") from None
        if start.tzinfo is None:
            return start.replace(tzinfo=self.config.tz)
        return start.astimezone(self.config.tz)

    def _require_open(self, start: datetime, service: Service, ignore: int | None = None) -> None:
        # Check again here. Claude saying a time is open isn't enough.
        busy = self._busy(start.date(), start.date(), ignore)
        problem = scheduling.slot_problem(start, service, self.config, busy, self.now())
        if problem:
            raise ToolError(f"can't book {scheduling.say_time(start)}: {problem}")

    def _busy(self, first: date, last: date, ignore: int | None = None) -> list[scheduling.Period]:
        booked = [(b.start, b.end) for b in self.bookings.upcoming(self.now()) if b.id != ignore]
        # A day on each side covers events that cross midnight.
        day = timedelta(days=1)
        return booked + self.calendar.busy(first - day, last + 2 * day)


def _is_phone(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"\+\d{7,15}", value))


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ToolError(f"{value!r} is not a YYYY-MM-DD date") from None


def _required_text(value: str, field: str, limit: int = 80) -> str:
    text = " ".join(str(value).split())[:limit]
    if not text:
        raise ToolError(f"{field} is missing; ask the caller")
    return text
