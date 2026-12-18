"""Transcript text arrives about 1 s before its audio plays. Map a transcript time to the second it is heard."""
import statistics as st

def model_words(log):
    who, out = {}, []
    for x in log:
        e = x.get("event") or {}
        if e.get("event_type") == "output.transcript.start": who[e["transcript_id"]] = e.get("source", "model")
        if (e.get("event_type") == "output.transcript.delta" and e.get("transcription_type") != "interim"
                and e.get("text") and who.get(e["transcript_id"], "model") == "model"):
            out.append((x["t"], e["text"]))
    return out

def heard_at(d):
    onsets, last = [], -9.0
    for a, b in d["speech"]:
        if a - last > 0.45: onsets.append(a)
        last = b
    times = [t for t, _ in model_words(d["log"])]
    first = {}                                   # first word after a pause -> the speech onset it belongs to
    for i, t in enumerate(times):
        if i == 0 or t - times[i - 1] > 1.0:
            near = [a for a in onsets if 0 <= a - t < 2.5]
            if near: first[t] = min(near)
    lag = st.median(a - t for t, a in first.items())
    return lambda t: round(first.get(t, t + lag), 2)
