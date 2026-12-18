# /// script
# requires-python = ">=3.11"
# dependencies = ["google-genai>=3.11.0"]
# ///
"""Does a spoken correction reach a tool call that is already running?

  uv run run.py naive:15 [versioned:15 ...]

Each argument is one live session (mode:tool_delay_seconds); several run concurrently.
naive      every booking call commits when its delay ends
versioned  the app watches the caller's transcript; naming another day, or a newer booking call,
           bumps the task version, and a stale call commits nothing
Raw events and audio go to out/ (git-ignored). Needs GEMINI_API_KEY in the environment and macOS `say`. Costs money.
"""
import array, asyncio, base64, json, os, pathlib, re, subprocess, sys, time, wave
from google import genai

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
MODEL = "gemini-live-duplex-1"
CHUNK = 3200            # 100 ms of 16 kHz 16-bit mono
BARGE_AFTER = 2.0       # seconds after the first tool call
MAX_SECONDS = 120       # hard cap on a billed session
QUIET = 4.0             # end this long after the model has spoken about a finished Friday booking
GRACE = 20.0            # otherwise give it this long after the last tool result to react
VOICE = "Samantha"
DAYS = re.compile(r"\b(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\b", re.I)
LINES = {"book": "Hi. Please book me a haircut for Thursday at ten in the morning.",
         "correct": "Actually, make it Friday instead."}
SYSTEM = ("You are the phone assistant of a hair salon. Wait for the caller to speak first. "
          "When the caller asks for an appointment, call book_appointment right away, without asking for extra details "
          "or confirmation. Booking can take a while, so keep the caller company with short remarks. "
          "Keep every reply to one or two short sentences.")
DAY = {"type": "object", "properties": {"day": {"type": "string", "description": "Weekday, for example Monday"},
       "time": {"type": "string"}}, "required": ["day"]}
TOOLS = [{"type": "function", "name": "book_appointment", "description": "Book a haircut on a weekday.", "parameters": DAY},
         {"type": "function", "name": "cancel_appointment", "description": "Cancel an existing booking on a weekday.", "parameters": DAY}]

def clip(name):
    path = OUT / f"{name}.wav"
    subprocess.run(["say", "-v", VOICE, "--data-format=LEI16@16000", "-o", str(path), LINES[name]], check=True)
    with wave.open(str(path)) as w:
        return w.readframes(w.getnframes())

def loud(pcm, limit=300):
    a = array.array("h", pcm[: len(pcm) // 2 * 2])
    return bool(a) and (sum(x * x for x in a) / len(a)) ** 0.5 > limit

def plain(event):
    d = event.model_dump(mode="json", exclude_none=True) if hasattr(event, "model_dump") else dict(event)
    if isinstance(d.get("data"), str):
        d["data"] = f"<{len(d['data'])} b64 chars>"
    return d

async def run(client, mode, delay, clips, label):
    t0 = time.monotonic()
    now = lambda: round(time.monotonic() - t0, 3)
    log, queue, pcm_out = [], bytearray(), bytearray()
    s = dict(play_end=0.0, last_loud=0.0, version=0, first_call=None, barged=None, last_done=None, day=None, usage=None, error=None)
    speech, bookings, jobs, transcripts = [], [], set(), {}
    stop = asyncio.Event()
    note = lambda kind, **kw: log.append({"t": now(), "kind": kind, **kw})

    interaction = await client.aio.interactions.create(
        model=MODEL, store=False, system_instruction=SYSTEM, tools=TOOLS,
        generation_config={"thinking_level": "medium", "speech_config": [{"voice": "Fola", "language": "en-US"}],
                           "audio_config": {"input_stream": "audio/pcm;rate=16000"}}, api_version="v1beta")
    async with client.aio.interactions.connect(interaction.id, api_version="v1beta") as session:
        t0 = time.monotonic()

        def say(name):
            queue.extend(clips[name]); note("user_speech", line=name, seconds=round(len(clips[name]) / 32000, 2))

        async def tool(event):
            args = dict(getattr(event, "arguments", None) or {})
            day = str(args.get("day", "")).strip().capitalize()
            note("tool_start", name=event.name, day=day, args=args)
            if event.name == "book_appointment":
                s["version"] += 1; s["day"] = day
                mine = s["version"]
                await asyncio.sleep(delay)
                if mode == "versioned" and mine != s["version"]:
                    result = {"status": "superseded", "day": day, "note": "Not booked. The caller changed the request."}
                else:
                    bookings.append(day)
                    result = {"status": "booked", "day": day}
            else:
                found = day in bookings
                if found: bookings.remove(day)
                result = {"status": "cancelled" if found else "no_such_booking", "day": day}
            await session.send({"event_type": "function_result", "call_id": event.call_id, "name": event.name,
                                "is_error": False, "result": result})
            s["last_done"] = now(); note("tool_result", name=event.name, result=result)

        async def send():
            tick = time.monotonic()
            while not stop.is_set():
                part = bytes(queue[:CHUNK]); del queue[:CHUNK]
                await session.send({"event_type": "input.audio.append",
                                    "data": base64.b64encode(part.ljust(CHUNK, b"\0")).decode()})
                tick += 0.1
                await asyncio.sleep(max(0, tick - time.monotonic()))

        async def receive():
            async for e in session.receive():
                k = e.event_type
                if k == "output.audio.append" and e.data:
                    pcm = base64.b64decode(e.data); pcm_out.extend(pcm)
                    start = max(now(), s["play_end"])          # model audio arrives faster than real time
                    s["play_end"] = start + len(pcm) / 48000
                    if loud(pcm):
                        s["last_loud"] = s["play_end"]; speech.append([round(start, 2), round(s["play_end"], 2)])
                    continue
                if k == "function_call":
                    if s["first_call"] is None: s["first_call"] = now()
                    job = asyncio.create_task(tool(e)); jobs.add(job); job.add_done_callback(jobs.discard)
                elif k == "output.transcript.start":
                    transcripts[e.transcript_id] = [getattr(e, "source", None) or "model", now(), ""]
                elif k == "output.transcript.delta" and getattr(e, "transcription_type", None) != "interim" and getattr(e, "text", None):
                    if e.transcript_id in transcripts:
                        entry = transcripts[e.transcript_id]; entry[2] += e.text
                        said = [m.group(0).capitalize() for m in DAYS.finditer(entry[2])]
                        if entry[0] == "user" and said and s["day"] and said[-1] != s["day"]:
                            s["version"] += 1; s["day"] = said[-1]; note("tool_version_bump", name="transcript", day=said[-1])
                elif k in ("interaction.status_update", "interaction.completed", "interaction.cancelled"):
                    d = plain(e); s["usage"] = d.get("usage") or s["usage"]
                elif k == "error":
                    s["error"] = plain(e)
                note("event", event=plain(e))
                if k in ("interaction.completed", "interaction.cancelled", "error"):
                    stop.set(); return

        async def script():
            await asyncio.sleep(1); say("book")
            while not stop.is_set():
                t = now()
                if s["barged"] is None and s["first_call"] is not None and t >= s["first_call"] + BARGE_AFTER:
                    s["barged"] = t; say("correct")
                idle = s["barged"] and not jobs and not queue and s["last_done"] and t > s["barged"] + 5
                answered = bookings == ["Friday"] and speech and speech[-1][0] > (s["last_done"] or 0)
                settled = idle and t > (s["last_loud"] + QUIET if answered else s["last_done"] + GRACE)
                if settled or t > MAX_SECONDS or (s["first_call"] is None and t > 30):
                    note("end", reason="settled" if settled else "limit"); return
                await asyncio.sleep(0.05)

        sender, receiver, driver = (asyncio.create_task(f()) for f in (send, receive, script))
        try:
            done, _ = await asyncio.wait({sender, receiver, driver}, return_when=asyncio.FIRST_COMPLETED)
            for d in done: d.result()
            if not receiver.done():
                await session.complete()
                await asyncio.wait_for(receiver, 10)
        except Exception as ex:
            if "code 1000" not in str(ex):      # 1000 is the normal close after complete()
                s["error"] = s["error"] or f"{type(ex).__name__}: {ex}"
        finally:
            stop.set()
            for task in (sender, receiver, driver, *jobs): task.cancel()
            await asyncio.gather(sender, receiver, driver, *jobs, return_exceptions=True)

    with wave.open(str(OUT / f"{label}.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(pcm_out))
    result = {"label": label, "mode": mode, "delay": delay, "seconds": now(), "final_bookings": bookings,
              "correct": bookings == ["Friday"], "barge_in_at": s["barged"],
              "tools": [x for x in log if x["kind"].startswith("tool")],
              "transcript": sorted(([t, who, text.strip()] for who, t, text in transcripts.values() if text.strip())),
              "speech": speech, "usage": s["usage"], "error": s["error"]}
    (OUT / f"{label}.json").write_text(json.dumps({**result, "log": log}, indent=1))
    return result

async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    key = os.environ["GEMINI_API_KEY"]
    client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    clips = {n: clip(n) for n in LINES}
    stamp = time.strftime("%H%M%S")
    specs = [(a.split(":")[0], float(a.split(":")[1])) for a in sys.argv[1:]]
    assert specs and all(m in ("naive", "versioned") for m, _ in specs)
    results = await asyncio.gather(*(run(client, m, d, clips, f"{stamp}-{i}-{m}-{d:g}s") for i, (m, d) in enumerate(specs)),
                                   return_exceptions=True)
    for r in results:
        if isinstance(r, BaseException):
            print("FAILED", type(r).__name__, str(r).replace(key, "[key]")[:600]); continue
        print(f"\n## {r['label']}  {r['seconds']}s  bookings={r['final_bookings']}  correct={r['correct']}  error={r['error']}")
        for x in r["tools"]: print("  ", x["t"], x["kind"], x["name"], x.get("day") or x.get("result"))
        print("   barge-in at", r["barge_in_at"])
        for t, who, text in r["transcript"]: print(f"   {t:>7} [{who}] {text}")
        print("   usage", json.dumps(r["usage"]))

asyncio.run(main())
