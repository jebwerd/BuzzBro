"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from datetime import datetime
from importlib.resources import files
from pathlib import Path

import yaml

from .agent import DEFAULT_MODEL, Agent
from .bookings import Bookings
from .calendars import OwnerCalendar
from .config import Config, load_config
from .scheduling import say_time
from .scripted import ScriptedClient, say, use
from .server import Settings, create_app, greeting
from .tools import Toolbox

EXAMPLE = files("haircut_agent") / "data" / "config.example.yaml"


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="haircut-agent", description="An AI phone agent that books haircuts."
    )
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="play a sample call, no accounts needed")
    commands.add_parser("init", help="create config.yaml from the example")
    commands.add_parser("try", help="type to the agent as if you were a caller")
    commands.add_parser("bookings", help="show upcoming bookings and messages")
    serve = commands.add_parser("serve", help="answer real calls")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if args.command == "demo":
        asyncio.run(_demo())
        return 0
    if args.command == "init":
        if args.config.exists():
            return _fail(f"{args.config} already exists")
        args.config.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Created {args.config}. Edit it with your services and hours.")
        return 0

    if not args.config.exists():
        return _fail(f"{args.config} not found. Run `haircut-agent init` first.")
    try:
        config = load_config(args.config)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, yaml.YAMLError) as error:
        return _fail(f"problem in {args.config}: {error!r}")
    bookings = Bookings(args.config.resolve().parent / "bookings.db", config.tz)

    if args.command == "bookings":
        return _show(config, bookings)
    if args.command == "try":
        return _try(config, bookings)
    return _serve(config, bookings, args.port)


def _serve(config: Config, bookings: Bookings, port: int) -> int:
    import anthropic
    import uvicorn

    try:
        settings = Settings.from_env()
    except ValueError as error:
        return _fail(str(error))
    app = create_app(config, bookings, anthropic.AsyncAnthropic(), settings)
    print(f"Point your Twilio number's voice webhook at {settings.public_url}/voice")
    # The access log would record the private calendar link, so leave it off.
    uvicorn.run(app, port=port, access_log=False)
    return 0


def _try(config: Config, bookings: Bookings) -> int:
    import anthropic

    if not os.environ.get("ANTHROPIC_API_KEY"):
        return _fail("set ANTHROPIC_API_KEY first, or run `haircut-agent demo`")
    calendar = OwnerCalendar(os.environ.get("CALENDAR_ICS_URL"), config.tz)
    toolbox = Toolbox(config, bookings, calendar, caller="+15555550100")
    model = os.environ.get("HAIRCUT_AGENT_MODEL") or DEFAULT_MODEL

    async def chat() -> None:
        agent = Agent(
            anthropic.AsyncAnthropic(), toolbox, greeting(config), model, on_tool=_show_tool
        )
        print(
            f"You're the caller. Bookings are saved for real. Ctrl+D hangs up.\n"
            f"\nAgent:  {greeting(config)}"
        )
        while said := input("Caller: ").strip():
            print("Agent:  ", end="", flush=True)
            try:
                await agent.respond(said, _print_token, asyncio.Event())
            except anthropic.APIError as error:
                print(f"\nerror: {error}", file=sys.stderr)
            print()

    try:
        asyncio.run(chat())
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


def _show(config: Config, bookings: Bookings) -> int:
    upcoming, messages = bookings.upcoming(datetime.now(config.tz)), bookings.messages()
    print("Upcoming bookings" if upcoming else "No upcoming bookings")
    for b in upcoming:
        print(f"  {say_time(b.start)}: {b.service}, {b.name}, {b.phone}")
    if messages:
        print("\nLatest messages")
    for m in messages:
        print(f"  {say_time(m.received)}: {m.name}, {m.phone}: {m.body}")
    return 0


async def _demo() -> None:
    with tempfile.TemporaryDirectory() as folder:
        config = load_config(EXAMPLE)
        now = datetime(2027, 1, 19, 9, 0, tzinfo=config.tz)
        bookings = Bookings(Path(folder) / "bookings.db", config.tz)
        taken = datetime(2027, 1, 21, 15, 0, tzinfo=config.tz)
        fade = config.services["skin fade"]
        bookings.add(
            "Alex",
            "+15555550111",
            fade.name,
            taken,
            taken + fade.duration,
            gap=config.buffer,
            now=now,
            limit=1,
        )
        client = ScriptedClient(
            use(
                "find_openings",
                service="skin fade",
                first_date="2027-01-21",
                last_date="2027-01-21",
            ),
            say(
                "Three is taken on Thursday, but I have two o'clock or four o'clock. "
                "Which is better?"
            ),
            say(
                "Skin fade, this Thursday at four. What name should I put it under, and does "
                "that all sound right?"
            ),
            use("book", service="skin fade", start="2027-01-21T16:00", name="Jordan"),
            say("You're all set, Jordan. Thursday at four for a skin fade. See you then."),
        )
        toolbox = Toolbox(
            config, bookings, OwnerCalendar(None, config.tz), "+15555550100", now=lambda: now
        )
        agent = Agent(client, toolbox, greeting(config), on_tool=_show_tool)

        print(
            "Offline demo. Claude's lines are scripted; the availability checks and booking "
            "are real.\n"
        )
        print(f"Agent:  {greeting(config)}")
        for said in (
            "Hey, can I get a skin fade Thursday around three?",
            "Four works.",
            "Jordan, and yes.",
        ):
            print(f"Caller: {said}\nAgent:  ", end="")
            await agent.respond(said, _print_token, asyncio.Event())
            print()
        print("\nOn the calendar:")
        for b in bookings.upcoming(now):
            print(f"  {say_time(b.start)}: {b.service}, {b.name}, {b.phone}")


async def _print_token(token: str) -> None:
    print(token, end="", flush=True)


def _show_tool(name: str) -> None:
    print(f"[{name}] ", end="", flush=True)


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
