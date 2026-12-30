"""Bookings and messages, stored in SQLite."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    service TEXT NOT NULL,
    starts INTEGER NOT NULL,  -- Unix time
    ends INTEGER NOT NULL,
    cancelled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    body TEXT NOT NULL,
    received INTEGER NOT NULL
);
"""


class BookingError(Exception):
    """The booking can't be made or changed."""


@dataclass(frozen=True)
class Booking:
    id: int
    name: str
    phone: str
    service: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Message:
    name: str
    phone: str
    body: str
    received: datetime


class Bookings:
    def __init__(self, path: Path, tz: ZoneInfo):
        self.path = path
        self.tz = tz
        with self._transaction() as db:
            for statement in SCHEMA.split(";"):
                db.execute(statement)

    def add(
        self,
        name: str,
        phone: str,
        service: str,
        start: datetime,
        end: datetime,
        *,
        gap: timedelta,
        now: datetime,
        limit: int,
    ) -> int:
        """Save a booking. Two calls can race for one slot, so check and save together."""
        with self._transaction() as db:
            self._require_free(db, start, end, gap)
            count = db.execute(
                "SELECT COUNT(*) FROM bookings WHERE phone = ? AND ends > ? AND NOT cancelled",
                (phone, _unix(now)),
            ).fetchone()[0]
            if count >= limit:
                raise BookingError("this number already has the most bookings allowed")
            cursor = db.execute(
                "INSERT INTO bookings (name, phone, service, starts, ends) VALUES (?, ?, ?, ?, ?)",
                (name, phone, service, _unix(start), _unix(end)),
            )
            return cursor.lastrowid

    def move(self, booking_id: int, start: datetime, end: datetime, *, gap: timedelta) -> None:
        with self._transaction() as db:
            self._require_free(db, start, end, gap, ignore=booking_id)
            db.execute(
                "UPDATE bookings SET starts = ?, ends = ? WHERE id = ? AND NOT cancelled",
                (_unix(start), _unix(end), booking_id),
            )

    def cancel(self, booking_id: int) -> None:
        with self._transaction() as db:
            db.execute("UPDATE bookings SET cancelled = 1 WHERE id = ?", (booking_id,))

    def upcoming(self, now: datetime, phone: str | None = None) -> list[Booking]:
        query = "SELECT id, name, phone, service, starts, ends FROM bookings"
        query += " WHERE ends > ? AND NOT cancelled"
        values: list = [_unix(now)]
        if phone is not None:
            query += " AND phone = ?"
            values.append(phone)
        with self._transaction() as db:
            rows = db.execute(query + " ORDER BY starts", values).fetchall()
        return [Booking(*row[:4], self._local(row[4]), self._local(row[5])) for row in rows]

    def add_message(self, name: str, phone: str, body: str, now: datetime) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO messages (name, phone, body, received) VALUES (?, ?, ?, ?)",
                (name, phone, body, _unix(now)),
            )

    def messages(self) -> list[Message]:
        with self._transaction() as db:
            rows = db.execute(
                "SELECT name, phone, body, received FROM messages ORDER BY received DESC LIMIT 20"
            ).fetchall()
        return [Message(*row[:3], self._local(row[3])) for row in rows]

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")  # take the write lock before reading
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _require_free(
        db: sqlite3.Connection,
        start: datetime,
        end: datetime,
        gap: timedelta,
        ignore: int = -1,
    ) -> None:
        clash = db.execute(
            "SELECT 1 FROM bookings WHERE starts < ? AND ends > ? AND id != ? AND NOT cancelled",
            (_unix(end + gap), _unix(start - gap), ignore),
        ).fetchone()
        if clash:
            raise BookingError("that time is taken")

    def _local(self, seconds: int) -> datetime:
        return datetime.fromtimestamp(seconds, self.tz)


def _unix(moment: datetime) -> int:
    return int(moment.timestamp())
