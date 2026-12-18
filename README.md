# What happens when you change your mind while a voice agent is working?

40 scripted calls to **Gemini Live Duplex 1**, a voice model that listens while it speaks. The caller asks for a haircut on
Thursday. Two seconds after the agent's booking tool starts, the caller says: "Actually, make it Friday instead."

Run on 18 December 2026.

## Results

| | No guard | Guard in the app |
|---|---|---|
| Only Friday booked at the end | 20 of 20 | 20 of 20 |
| Thursday really booked along the way | **20 of 20** | **0 of 20** |
| Agent said it was done too early, 5 s tool | 0 of 10 | 1 of 10 |
| Agent said it was done too early, 15 s tool | 4 of 10 | 7 of 10 |

- Without the guard, Thursday stayed booked for 2 to 12 seconds until the model cancelled it.
- In all 40 calls, the model requested Friday only after the Thursday call had returned.
- The longest early "all set" came 8.7 seconds before the booking existed.
- 4 of 10 against 7 of 10 is too few calls to say the guard makes early claims more likely.

**The guard:** the app watches the caller's live transcript. When the caller names another day, it bumps a task version. The
booking tool checks that version right before it writes, and books nothing if it is out of date.

## Hear one call

https://github.com/user-attachments/assets/35df31b5-4f2c-410e-a732-5e68fd862330

One call without the guard, next to what the booking system did (44 seconds, with sound). It is the call with the widest
early "all set" of the 40. If the player doesn't load, use the [video file](proof/call-233903-2.mp4) or the
[transcript](proof/call-233903-2.md).

The caller is a synthetic voice and the booking tool is a fake. The audio was rebuilt from the two recorded streams, each
placed at the second it was sent or played.

## Files

| File | What it is |
|---|---|
| `results.json` | Summary, plus timings, tool calls and transcript for each of the 40 calls |
| `run.py` | Runs the calls |
| `analyse.py`, `playback.py` | Turn the raw logs into `results.json` |
| `mix.py` | Rebuilds the audio of one call |

## Run it yourself

You need macOS (for the `say` voice), [uv](https://docs.astral.sh/uv/) and a Gemini API key with billing on. Every call is a
paid session. The 40 calls took 30 minutes of session time and cost at most $3.28 at list price.

```bash
export GEMINI_API_KEY=...
uv run run.py naive:15 versioned:15   # mode:tool delay in seconds, one session each
python3 analyse.py                    # overwrites results.json with your own runs
```

`naive` is "no guard" and `versioned` is "guard in the app".

## Limits

- One scenario, one synthetic English voice, one model, one evening.
- The booking tool never failed, and the model had a cancel tool. Without one, it could not have undone Thursday.
- The guard only matches weekday names. A real app needs a sturdier check.
- Not measured: how fast the agent stops talking, or whether a quick "yeah" interrupts it.
- "Said it was done" was found by text pattern and then read by hand. Times are when the words are heard, not when the
  transcript arrives, which is about a second earlier.
- Three trial calls made while building the script are not counted.

## Background

- [Gemini Live Duplex 1 guide](https://ai.google.dev/gemini-api/docs/live-api/duplex): running tools continue when the user
  barges in, and there is no server-side event to cancel them.

## License

[MIT](LICENSE)
