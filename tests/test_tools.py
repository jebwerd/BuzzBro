from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import CALLER, NOW, at

from haircut_agent.tools import TOOL_DEFINITIONS, ToolError

BOOK = {"service": "skin fade", "start": "2027-01-21T14:00", "name": "Jordan"}


def test_every_defined_tool_has_a_handler(make_toolbox):
    assert {t["name"] for t in TOOL_DEFINITIONS} == set(make_toolbox()._handlers)


def test_booking_uses_the_callers_number(make_toolbox, bookings):
    make_toolbox().run("book", {**BOOK, "callback_number": "+15555559999"})
    (booking,) = bookings.upcoming(NOW)
    assert (booking.name, booking.phone, booking.start) == ("Jordan", CALLER, at(21, 14))


def test_booked_time_disappears_from_openings(make_toolbox):
    search = {"service": "skin fade", "first_date": "2027-01-21", "last_date": "2027-01-21"}
    make_toolbox().run("book", BOOK)
    openings = make_toolbox().run("find_openings", search)["openings"]
    assert [(o["earliest_start"], o["latest_start"]) for o in openings] == [
        ("10:00", "13:00"),
        ("15:00", "18:15"),
    ]


def test_simultaneous_calls_cannot_take_the_same_slot(make_toolbox, bookings):
    def attempt(number):
        try:
            make_toolbox(caller=f"+1555555{number:04}").run("book", BOOK)
            return True
        except ToolError:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(8))) == 1
    assert len(bookings.upcoming(NOW)) == 1


def test_callers_only_reach_their_own_bookings(make_toolbox, bookings):
    booking_id = make_toolbox().run("book", BOOK)["booking_id"]
    stranger = make_toolbox(caller="+15555550199")
    assert stranger.run("list_my_bookings", {}) == {"bookings": []}
    with pytest.raises(ToolError, match="no booking"):
        stranger.run("cancel", {"booking_id": booking_id})
    with pytest.raises(ToolError, match="no booking"):
        stranger.run("reschedule", {"booking_id": booking_id, "start": "2027-01-21T16:00"})
    assert len(bookings.upcoming(NOW)) == 1


def test_reschedule_can_overlap_the_old_time(make_toolbox, bookings):
    toolbox = make_toolbox()
    booking_id = toolbox.run("book", BOOK)["booking_id"]
    toolbox.run("reschedule", {"booking_id": booking_id, "start": "2027-01-21T14:15"})
    assert [b.start for b in bookings.upcoming(NOW)] == [at(21, 14, 15)]


def test_cancel_frees_the_slot(make_toolbox):
    toolbox = make_toolbox()
    booking_id = toolbox.run("book", BOOK)["booking_id"]
    toolbox.run("cancel", {"booking_id": booking_id})
    assert toolbox.run("list_my_bookings", {}) == {"bookings": []}
    toolbox.run("book", BOOK)


@pytest.mark.parametrize("caller", [None, "", "anonymous", "+266696687"])
def test_hidden_caller_id(make_toolbox, bookings, caller):
    toolbox = make_toolbox(caller=caller)
    with pytest.raises(ToolError, match="caller ID is hidden"):
        toolbox.run("book", BOOK)
    with pytest.raises(ToolError, match="caller ID is hidden"):
        toolbox.run("list_my_bookings", {})
    toolbox.run("book", {**BOOK, "callback_number": "(555) 555-0142"})
    assert bookings.upcoming(NOW)[0].phone == "+15555550142"


def test_one_number_cannot_fill_the_calendar(make_toolbox):
    toolbox = make_toolbox()
    for hour in (10, 12, 14):
        toolbox.run("book", {**BOOK, "start": f"2027-01-21T{hour}:00"})
    with pytest.raises(ToolError, match="most bookings"):
        toolbox.run("book", {**BOOK, "start": "2027-01-21T16:00"})


def test_take_message(make_toolbox, bookings):
    make_toolbox().run("take_message", {"name": "Jo", "message": "Do you do  weddings?"})
    (message,) = bookings.messages()
    assert (message.phone, message.body) == (CALLER, "Do you do weddings?")


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("nope", {}),
        ("book", {"service": "skin fade"}),
        ("book", {**BOOK, "service": "perm"}),
        ("book", {**BOOK, "start": "Thursday"}),
        ("book", {**BOOK, "name": "  "}),
        ("cancel", {"booking_id": "1", "extra": True}),
        ("find_openings", {"service": "haircut", "first_date": "soon", "last_date": "later"}),
        (
            "find_openings",
            {"service": "haircut", "first_date": "2027-01-21", "last_date": "2027-03-21"},
        ),
    ],
)
def test_bad_requests_become_tool_errors(make_toolbox, name, arguments):
    with pytest.raises(ToolError):
        make_toolbox().run(name, arguments)
