import asyncio

from haircut_agent.agent import DIDNT_CATCH, MAX_STEPS, Agent
from haircut_agent.scripted import ScriptedClient, say, use

BOOK = {"service": "haircut", "start": "2027-01-21T14:00", "name": "Jo"}


def talk(agent, said, stop_after=None):
    """Run one turn and return what was spoken, optionally interrupting partway."""
    spoken, stop = [], asyncio.Event()

    async def speak(token):
        spoken.append(token)
        if len(spoken) == stop_after:
            stop.set()

    asyncio.run(agent.respond(said, speak, stop))
    return "".join(spoken)


def test_runs_tools_then_speaks(make_toolbox):
    client = ScriptedClient(use("book", **BOOK), say("You're booked."))
    agent = Agent(client, make_toolbox(), "Hello")
    assert talk(agent, "Yes please") == "You're booked."
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "call_book"
    assert '"booked": true' in result["content"]


def test_tool_errors_go_back_to_claude(make_toolbox):
    client = ScriptedClient(use("book", **{**BOOK, "service": "perm"}), say("We don't do perms."))
    talk(Agent(client, make_toolbox(), "Hello"), "Book a perm")
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


def test_interruption_stops_speech_and_is_remembered(make_toolbox):
    client = ScriptedClient(say("I have two or four o'clock on Thursday."), say("Sure."))
    agent = Agent(client, make_toolbox(), "Hello")
    assert talk(agent, "Thursday?", stop_after=3) == "I have two "
    agent.interrupted("I have two")
    talk(agent, "Actually, Friday")
    history = client.requests[1]["messages"]
    assert history[-2]["content"] == "I have two "
    assert 'only heard: "I have two"' in history[-1]["content"]


def test_interruption_prevents_a_pending_booking(make_toolbox, bookings):
    step = use("book", **BOOK)
    step.content = say("Booking that now.").content + step.content
    agent = Agent(ScriptedClient(step), make_toolbox(), "Hello")
    talk(agent, "Yes", stop_after=3)
    assert bookings.upcoming(agent.toolbox.now()) == []


def test_never_leaves_the_caller_in_silence(make_toolbox):
    assert talk(Agent(ScriptedClient(say("")), make_toolbox(), "Hello"), "Hi") == DIDNT_CATCH
    looping = ScriptedClient(*[use("list_my_bookings")] * MAX_STEPS)
    assert talk(Agent(looping, make_toolbox(), "Hello"), "Hi") == DIDNT_CATCH


def test_prompt_includes_shop_details(make_toolbox):
    system = Agent(None, make_toolbox(), "Hello").system
    assert "Tuesday 2027-01-19" in system
    assert "skin fade, 45 minutes, $40" in system
    assert "sat 09:00 to 15:00" in system
