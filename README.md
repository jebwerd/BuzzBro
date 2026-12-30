# Haircut Agent

An AI phone agent that books haircuts. Clients call a normal phone number, say what they want, and the agent checks the calendar, books a time, and moves or cancels appointments.

It uses [Twilio](https://www.twilio.com/docs/voice/conversationrelay) for the phone call and [Claude](https://platform.claude.com/docs) for the conversation.

```
Caller: Hey, can I get a skin fade Thursday around three?
Agent:  Three is taken on Thursday, but I have two o'clock or four o'clock. Which is better?
Caller: Four works.
```

## Try it

You need Python 3.11 or newer. The demo needs no accounts or keys.

```
pip install -e .
haircut-agent demo
```

In the demo, Claude's lines are scripted. The availability checks and the booking are real.

To talk to the real agent by typing, set `ANTHROPIC_API_KEY` and run:

```
haircut-agent init
haircut-agent try
```

`init` creates `config.yaml`, where you set services, prices and opening hours.

## How it works

```mermaid
flowchart LR
    Client([Client's phone]) <-->|voice| Twilio
    Twilio <-->|text over WebSocket| Server[server.py]
    Server <--> Agent[agent.py]
    Agent <-->|conversation| Claude
    Agent -->|tool calls| Tools[tools.py]
    Tools --> DB[(Bookings)]
    Tools --> Calendar[Owner's calendar]
```

Twilio turns the caller's speech into text and reads the replies aloud. Claude decides what to say and which tool to call. Plain Python code decides what is allowed.

| File | What it does |
| --- | --- |
| `server.py` | Receives calls from Twilio |
| `agent.py` | Runs the conversation and streams replies |
| `tools.py` | The six things Claude can do, with checks on each |
| `scheduling.py` | Works out open times |
| `bookings.py` | Stores bookings and messages in SQLite |
| `calendars.py` | Reads the owner's calendar and publishes the bookings feed |

## Design choices

- **The code has the final say, not the AI.** Every booking is checked again against opening hours, the calendar and existing bookings before it is saved.
- **Two callers can't get the same slot.** The check and the save happen in one database transaction.
- **Callers only reach their own bookings.** The phone number comes from Twilio, never from the conversation. Caller ID can be faked, so this suits haircuts but not anything sensitive.
- **Callers can interrupt.** The agent stops, remembers what the caller actually heard, and drops any booking it was about to make.
- **If the calendar can't be read, nothing is booked.** The agent offers to take a message instead.
- **Only Twilio can use the server.** Requests without a valid Twilio signature are refused.

## Take real calls

You need a Twilio account with a voice number, a Claude API key, and a public `https://` address for your computer or server. A tunnel such as ngrok works for testing. Twilio and Claude both charge for usage.

1. Run `haircut-agent init` and edit `config.yaml`.
2. Copy `.env.example` to `.env` and fill it in.
3. In the Twilio Console, accept the AI/ML features addendum in the Voice settings. Conversation Relay needs it.
4. Start the server:

   ```
   set -a; source .env; set +a
   haircut-agent serve
   ```

5. In your Twilio number's voice settings, set the webhook for incoming calls to `https://<your address>/voice`, using POST.
6. Call the number.

**Your calendar.** Set `CALENDAR_ICS_URL` to a private `.ics` link and your own events will block bookings. In Google Calendar, this is the "Secret address in iCal format". To see bookings on your phone, set `CALENDAR_TOKEN` and subscribe to `https://<your address>/calendar/<token>.ics`. Anyone with that link can see client names and numbers, so keep it private.

`haircut-agent bookings` lists upcoming appointments and messages.

## Tests

```
pip install -e ".[dev]"
pytest
```

The tests cover booking rules, simultaneous callers, hidden caller ID, interruptions, calendar outages and full simulated calls. They use a scripted stand-in for Claude, so they are free to run.

## Limits

- Tested with simulated calls. It has not taken live phone calls yet.
- One barber, one calendar.
- No text confirmations or reminders yet.
- Calendar apps refresh subscribed feeds on their own schedule, so new bookings can take a while to show up there.
