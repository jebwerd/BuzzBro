import re
from datetime import datetime, timedelta

import pytest
from conftest import CALLER, CHICAGO
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from haircut_agent import server
from haircut_agent.scripted import ScriptedClient, say, use
from haircut_agent.server import Settings, create_app

SETTINGS = Settings("https://shop.example", "test-token", calendar_token="feed-token")
sign = RequestValidator("test-token").compute_signature


@pytest.fixture
def connect(config, bookings):
    def make(*script):
        return TestClient(create_app(config, bookings, ScriptedClient(*script), SETTINGS))

    return make


def open_call(http):
    headers = {"X-Twilio-Signature": sign("wss://shop.example/call", {})}
    return http.websocket_connect("/call", headers=headers)


def hear(call):
    """Collect speech until the agent finishes its turn."""
    words = ""
    while not (event := call.receive_json())["last"]:
        words += event["token"]
    return words


def next_open_day(config):
    day = datetime.now(CHICAGO) + timedelta(days=2)
    while day.weekday() not in config.hours:
        day += timedelta(days=1)
    return f"{day:%Y-%m-%d}"


def test_voice_webhook_connects_the_call(connect):
    form = {"From": CALLER, "CallSid": "CA123"}
    signature = {"X-Twilio-Signature": sign("https://shop.example/voice", form)}
    response = connect().post("/voice", data=form, headers=signature)
    assert response.status_code == 200
    assert 'url="wss://shop.example/call"' in response.text
    assert "AI booking assistant" in response.text


def test_requests_not_signed_by_twilio_are_refused(connect):
    http = connect()
    assert http.post("/voice", data={"From": CALLER}).status_code == 403
    with pytest.raises(WebSocketDisconnect), http.websocket_connect("/call"):
        pass


def test_a_whole_call(connect, config, bookings):
    start = f"{next_open_day(config)}T12:00"
    http = connect(
        say("What name should I use?"),
        use("book", service="haircut", start=start, name="Jo"),
        say("You're booked, Jo."),
    )
    with open_call(http) as call:
        call.send_json({"type": "setup", "from": CALLER})
        call.send_json({"type": "prompt", "voicePrompt": "Haircut at noon?", "last": True})
        assert hear(call) == "What name should I use?"
        call.send_json({"type": "prompt", "voicePrompt": "Jo", "last": True})
        assert hear(call) == "You're booked, Jo."
    (booking,) = bookings.upcoming(datetime.now(CHICAGO))
    assert (booking.name, booking.phone) == ("Jo", CALLER)


def test_failure_gets_an_apology_and_the_call_goes_on(connect):
    http = connect(None, say("Hi again."))  # None makes the first turn crash
    with open_call(http) as call:
        call.send_json({"type": "setup", "from": CALLER})
        call.send_json({"type": "prompt", "voicePrompt": "Hello?", "last": True})
        assert hear(call) == server.APOLOGY
        call.send_json({"type": "prompt", "voicePrompt": "Hello?", "last": True})
        assert hear(call) == "Hi again."


def test_silent_calls_are_ended(connect, monkeypatch):
    monkeypatch.setattr(server, "IDLE_SECONDS", 0.05)
    with open_call(connect()) as call:
        assert call.receive_json() == {"type": "end"}


def test_calendar_feed_needs_the_token(connect):
    http = connect()
    assert http.get("/calendar/wrong.ics").status_code == 404
    response = http.get("/calendar/feed-token.ics")
    assert response.status_code == 200
    assert re.match(rb"BEGIN:VCALENDAR", response.content)


def test_settings_name_whats_missing(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "TWILIO_AUTH_TOKEN", "PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="TWILIO_AUTH_TOKEN"):
        Settings.from_env()
