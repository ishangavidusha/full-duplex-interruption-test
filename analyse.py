"""Facts per session from out/*.json (no API calls)."""
import json, pathlib, re, statistics as st
from playback import heard_at
# Statements that something is done (not "getting it booked")
DONE = re.compile(r"all set(?! up)|(?:haircut|appointment|booking)(?: is|'s)(?: now)? (?:all )?(?:set|booked|confirmed) for|booked for (?:Fri|Thurs)day|set for (?:Fri|Thurs)day", re.I)

def claims(d):
    """(time the sentence started, text) for every model statement that a booking is done."""
    words, src = [], {}
    for x in d["log"]:
        e = x.get("event") or {}
        if e.get("event_type") == "output.transcript.start": src[e["transcript_id"]] = e.get("source", "model")
        if (e.get("event_type") == "output.transcript.delta" and e.get("transcription_type") != "interim"
                and src.get(e["transcript_id"], "model") == "model" and e.get("text")):
            words.append((x["t"], e["text"]))
    found, start, text = [], None, ""
    for i, (t, w) in enumerate(words):
        start = t if start is None else start; text += w
        if re.search(r"[.!?]$", w.strip()) and not re.search(r"a\.?m\.$", w.strip(), re.I) or i == len(words) - 1:
            if DONE.search(text) and "making sure" not in text: found.append([start, text.strip()])
            start, text = None, ""
    return found
ROOT = pathlib.Path(__file__).resolve().parent
rows = []
for f in sorted((ROOT / "out").glob("*.json")):
    d = json.loads(f.read_text())
    starts = [x for x in d["tools"] if x["kind"] == "tool_start"]
    results = [x for x in d["tools"] if x["kind"] == "tool_result"]
    bumps = [x["t"] for x in d["tools"] if x["kind"] == "tool_version_bump"]
    fri = [x["t"] for x in starts if x["name"] == "book_appointment" and x["day"] == "Friday"]
    thu = [x["t"] for x in results if x["name"] == "book_appointment" and x["result"] == {"status": "booked", "day": "Thursday"}]
    undone = [x["t"] for x in results if x["result"] == {"status": "cancelled", "day": "Thursday"}]
    first = results[0]["t"] if results else None
    fri_done = [x["t"] for x in results if x["result"] == {"status": "booked", "day": "Friday"}]
    heard = heard_at(d)
    said = [[heard(t), text] for t, text in claims(d)]      # second the listener hears it, not transcript arrival
    # 0.25 s tolerance: audio and tool events are not aligned more finely than that
    early = [c for c in said if not fri_done or c[0] < fri_done[0] - 0.25]
    u = d["usage"] or {}
    end = [x for x in d["log"] if x["kind"] == "end"]
    rows.append(dict(label=d["label"], mode=d["mode"], delay=d["delay"], seconds=d["seconds"], end=end[0]["reason"] if end else None,
        barge_in=d["barge_in_at"], heard=bumps[0] if bumps else None, calls=[[x["t"], x["name"].split("_")[0], x["day"]] for x in starts],
        first_call=starts[0]["t"] if starts else None, first_result=first, friday_call=fri[0] if fri else None,
        friday_before_first_result=bool(fri and first and fri[0] < first),
        react_after_result=round(fri[0] - first, 2) if fri and first else None,
        thursday_booked=bool(thu), thursday_live_seconds=round(undone[0] - thu[0], 2) if thu and undone else None,
        final=d["final_bookings"], correct=d["correct"], error=d["error"],
        tokens=[u.get("total_input_tokens", 0), u.get("total_output_tokens", 0) + u.get("total_thought_tokens", 0)],
        friday_booked_at=fri_done[0] if fri_done else None, done_claims=said, early_claims=early,
        correction_to_friday_call=round(fri[0] - (d["barge_in_at"] + 2.41), 2) if fri and d["barge_in_at"] else None,
        transcript=d["transcript"]))
summary = []
for mode in ("naive", "versioned"):
    for delay in (5, 15):
        g = [r for r in rows if r["mode"] == mode and r["delay"] == delay]
        react = [r["react_after_result"] for r in g if r["react_after_result"] is not None]
        live = [r["thursday_live_seconds"] for r in g if r["thursday_live_seconds"] is not None]
        mm = lambda v: dict(median=round(st.median(v), 1), min=min(v), max=max(v), n=len(v)) if v else None
        summary.append(dict(mode=mode, delay=delay, n=len(g), only_friday_at_end=sum(r["correct"] for r in g),
            thursday_really_booked=sum(r["thursday_booked"] for r in g),
            friday_called_while_thursday_running=sum(r["friday_before_first_result"] for r in g),
            no_friday_call=sum(r["friday_call"] is None for r in g), react_after_result_s=mm(react), thursday_live_s=mm(live),
            first_call_s=mm([r["first_call"] for r in g if r["first_call"]]),
            correction_to_friday_call_s=mm([r["correction_to_friday_call"] for r in g if r["correction_to_friday_call"]]),
            claimed_done_too_early=sum(bool(r["early_claims"]) for r in g), hit_cap=sum(r["end"] == "limit" for r in g)))
sec = sum(r["seconds"] for r in rows)
cost = sec * .09 / 60 + sum(r["tokens"][0] for r in rows) * 1.5e-6 + sum(r["tokens"][1] for r in rows) * 7.5e-6
out = dict(model="gemini-live-duplex-1", date="2026-12-18", sessions=len(rows), total_seconds=round(sec), cost_upper_bound_usd=round(cost, 2), summary=summary, runs=rows)
(pathlib.Path(__file__).parent / "results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
print(len(rows), "sessions", round(sec), "s  <= $", round(cost, 2))
for s in summary: print(json.dumps(s))
