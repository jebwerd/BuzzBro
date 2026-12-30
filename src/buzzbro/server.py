"""The web server Twilio talks to.

1. A client calls the number. Twilio sends POST /voice.
2. We answer with instructions to open a WebSocket to /call.
3. Twilio sends the caller's words as text, and speaks the text we send back.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Connect, VoiceResponse

from .agent import DEFAULT_MODEL, Agent
from .bookings import Bookings
from .calendars import OwnerCalendar, bookings_feed
from .config import Config
from .tools import Toolbox

log = logging.getLogger("buzzbro")

IDLE_SECONDS = 120  # hang up if nobody speaks for this long
APOLOGY = "Sorry, I'm having trouble right now. Please try again in a moment."


@dataclass(frozen=True)
class Settings:
    public_url: str
    twilio_auth_token: str
    calendar_ics_url: str | None = None
    calendar_token: str | None = None
    model: str = DEFAULT_MODEL

    @classmethod
    def from_env(cls) -> Settings:
        names = ("ANTHROPIC_API_KEY", "TWILIO_AUTH_TOKEN", "PUBLIC_URL")
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise ValueError(f"set {', '.join(missing)} (see .env.example)")
        public_url = os.environ["PUBLIC_URL"].rstrip("/")
        if not public_url.startswith("https://"):
            raise ValueError("PUBLIC_URL must start with https://")
        return cls(
            public_url=public_url,
            twilio_auth_token=os.environ["TWILIO_AUTH_TOKEN"],
            calendar_ics_url=os.environ.get("CALENDAR_ICS_URL") or None,
            calendar_token=os.environ.get("CALENDAR_TOKEN") or None,
            model=os.environ.get("BUZZBRO_MODEL") or DEFAULT_MODEL,
        )


def greeting(config: Config) -> str:
    return (
        f"Thanks for calling {config.shop_name}. "
        "I'm BuzzBro, the AI booking assistant. How can I help?"
    )


def create_app(config: Config, bookings: Bookings, client: Any, settings: Settings) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    validator = RequestValidator(settings.twilio_auth_token)
    calendar = OwnerCalendar(settings.calendar_ics_url, config.tz)
    # Twilio signs the exact URL it was given, so this one must keep the wss:// scheme.
    call_url = settings.public_url.replace("https://", "wss://", 1) + "/call"

    @app.post("/voice")
    async def voice(request: Request) -> Response:
        form = await request.form()
        signature = request.headers.get("X-Twilio-Signature", "")
        if not validator.validate(f"{settings.public_url}/voice", form, signature):
            raise HTTPException(403)
        connect = Connect()
        connect.conversation_relay(url=call_url, welcome_greeting=greeting(config))
        answer = VoiceResponse()
        answer.append(connect)
        return Response(str(answer), media_type="application/xml")

    @app.websocket("/call")
    async def call(socket: WebSocket) -> None:
        signature = socket.headers.get("X-Twilio-Signature", "")
        if not validator.validate(call_url, {}, signature):
            await socket.close(1008)
            return
        await socket.accept()
        await handle_call(socket)

    async def handle_call(socket: WebSocket) -> None:
        agent: Agent | None = None
        turn: asyncio.Task | None = None
        stop = asyncio.Event()

        async def speak(token: str) -> None:
            await socket.send_json({"type": "text", "token": token, "last": False})

        async def take_turn(said: str, stop: asyncio.Event) -> None:
            try:
                await agent.respond(said, speak, stop)
            except WebSocketDisconnect:
                return
            except Exception:
                log.exception("turn failed")
                await speak(APOLOGY)
            await socket.send_json({"type": "text", "token": "", "last": True})

        async def finish_turn() -> None:
            stop.set()
            if turn:
                await asyncio.gather(turn, return_exceptions=True)

        try:
            while True:
                event = await asyncio.wait_for(socket.receive_json(), IDLE_SECONDS)
                kind = event.get("type")
                if kind == "setup":
                    toolbox = Toolbox(config, bookings, calendar, caller=event.get("from"))
                    agent = Agent(client, toolbox, greeting(config), settings.model)
                elif agent is None:
                    continue
                elif kind == "interrupt":
                    stop.set()
                    agent.interrupted(event.get("utteranceUntilInterrupt", ""))
                elif kind == "prompt" and event.get("last") and event.get("voicePrompt"):
                    await finish_turn()
                    stop = asyncio.Event()
                    turn = asyncio.create_task(take_turn(event["voicePrompt"], stop))
                elif kind == "error":
                    log.warning("Twilio error: %s", event.get("description"))
        except TimeoutError:
            await finish_turn()
            await socket.send_json({"type": "end"})
        except WebSocketDisconnect:
            await finish_turn()

    @app.get("/calendar/{token}.ics")
    def feed(token: str) -> Response:
        expected = settings.calendar_token
        if not expected or not secrets.compare_digest(token.encode(), expected.encode()):
            raise HTTPException(404)
        now = datetime.now(config.tz)
        body = bookings_feed(bookings.upcoming(now), config.shop_name, now)
        return Response(body, media_type="text/calendar")

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    return app
