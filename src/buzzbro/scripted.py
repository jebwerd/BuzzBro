"""A stand-in for Claude that follows a script, for the offline demo and the tests."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any


def say(text: str) -> SimpleNamespace:
    block = SimpleNamespace(type="text", text=text)
    return SimpleNamespace(content=[block], stop_reason="end_turn")


def use(name: str, /, **arguments: Any) -> SimpleNamespace:
    block = SimpleNamespace(type="tool_use", id=f"call_{name}", name=name, input=arguments)
    return SimpleNamespace(content=[block], stop_reason="tool_use")


class ScriptedClient:
    """Mimics `client.messages.stream(...)`, giving one scripted message per request."""

    def __init__(self, *script: SimpleNamespace):
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.messages = self

    def stream(self, **request: Any) -> _Stream:
        self.requests.append({**request, "messages": list(request["messages"])})
        return _Stream(self.script.pop(0))


class _Stream:
    def __init__(self, message: SimpleNamespace):
        self.message = message

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *error: Any) -> None:
        return None

    @property
    async def text_stream(self):
        for block in self.message.content:
            if block.type == "text":
                for word in re.findall(r"\S+\s*", block.text):
                    yield word

    async def get_final_message(self) -> SimpleNamespace:
        return self.message
