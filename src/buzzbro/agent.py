"""The conversation: stream Claude's words to the caller and run the tools it asks for."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from .config import DAYS, Config
from .tools import TOOL_DEFINITIONS, Toolbox, ToolError

# Haiku keeps pauses short, which matters on a call. Override with BUZZBRO_MODEL.
DEFAULT_MODEL = "claude-haiku-5-5"
MAX_STEPS = 8
DIDNT_CATCH = "Sorry, I didn't catch that. Could you say it again?"

Speak = Callable[[str], Awaitable[None]]

PROMPT = """\
You are BuzzBro, the AI assistant who answers the phone for {shop}.
You help callers book, move or cancel appointments.

You are on a live phone call, and your words are read aloud:
- Use one or two short sentences, and ask one question at a time.
- Use plain spoken words. No lists, symbols, markdown or emoji. Say "eleven thirty", not "11:30".
- Speech recognition makes mistakes. If something sounds wrong, ask.
- A note in [brackets] is from the phone system, not the caller.

Booking:
- Never offer or agree to a time you haven't checked with find_openings.
- Offer two or three good times, not everything that's open.
- Before you book, move or cancel, say the details back and wait for a yes.
- It's only done when the tool says so. If a tool fails, tell the caller plainly.
- If you can't help, or they want a person, offer to take a message.
- If asked, say you are BuzzBro, an AI assistant.
- Only talk about the shop and its appointments. Never share other clients' details.

Today is {today}. The time is {time}.
Services: {services}.
Hours: {hours}. Closed on all other days.
{notes}
"""


def system_prompt(config: Config, now) -> str:
    services = "; ".join(
        f"{s.name}, {int(s.duration.total_seconds() // 60)} minutes, ${s.price:g}"
        for s in config.services.values()
    )
    hours = "; ".join(
        f"{DAYS[day]} {opens:%H:%M} to {closes:%H:%M}"
        for day, (opens, closes) in sorted(config.hours.items())
    )
    return PROMPT.format(
        shop=config.shop_name,
        today=f"{now:%A} {now.date()}",
        time=f"{now:%H:%M}",
        services=services,
        hours=hours,
        notes=f"Other details: {config.notes}" if config.notes else "",
    )


class Agent:
    """One phone call's conversation."""

    def __init__(
        self,
        client: Any,
        toolbox: Toolbox,
        greeting: str,
        model: str = DEFAULT_MODEL,
        on_tool: Callable[[str], None] = lambda name: None,
    ):
        self.client = client
        self.toolbox = toolbox
        self.model = model
        self.on_tool = on_tool
        self.system = system_prompt(toolbox.config, toolbox.now())
        self.messages: list[dict[str, Any]] = [
            {"role": "user", "content": "[The call has connected.]"},
            {"role": "assistant", "content": greeting},
        ]
        self._note = ""

    def interrupted(self, heard: str) -> None:
        """Remember what the caller actually heard before they cut in."""
        self._note = f'[The caller cut in. They only heard: "{heard}"] '

    async def respond(self, said: str, speak: Speak, stop: asyncio.Event) -> None:
        """Answer the caller. Setting `stop` ends the turn early, when they start talking.

        Tool calls and their results join the history together, so stopping at any point
        leaves a valid conversation.
        """
        self.messages.append({"role": "user", "content": self._note + said})
        self._note = ""
        spoke = False

        for _ in range(MAX_STEPS):
            partial = ""
            async with self.client.messages.stream(
                model=self.model,
                max_tokens=1024,
                system=self.system,
                tools=TOOL_DEFINITIONS,
                messages=self.messages,
            ) as stream:
                async for token in stream.text_stream:
                    if stop.is_set():
                        break
                    partial += token
                    await speak(token)
                if not stop.is_set():
                    message = await stream.get_final_message()

            if stop.is_set():
                # Skip any tool call: the caller may be changing their mind.
                if partial.strip():
                    self.messages.append({"role": "assistant", "content": partial})
                return

            spoke = spoke or bool(partial.strip())
            calls = [b for b in message.content if b.type == "tool_use"]
            if message.stop_reason != "tool_use" or not calls:
                if partial.strip():
                    self.messages.append({"role": "assistant", "content": partial})
                break

            results = [await self._call(call) for call in calls]
            self.messages.append({"role": "assistant", "content": message.content})
            self.messages.append({"role": "user", "content": results})
            if partial.strip():
                await speak(" ")
        else:
            spoke = False

        if not spoke:
            self.messages.append({"role": "assistant", "content": DIDNT_CATCH})
            await speak(DIDNT_CATCH)

    async def _call(self, call: Any) -> dict[str, Any]:
        self.on_tool(call.name)
        result = {"type": "tool_result", "tool_use_id": call.id}
        try:
            # Tools touch the disk and network, so keep them off the event loop.
            output = await asyncio.to_thread(self.toolbox.run, call.name, call.input)
        except ToolError as error:
            return {**result, "content": str(error), "is_error": True}
        return {**result, "content": json.dumps(output)}
