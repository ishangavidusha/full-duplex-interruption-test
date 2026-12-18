"""Rebuild one recorded call as a single audio track plus a timed script (no API calls).

  python3 mix.py 233903-2

The caller clips are placed at the second they were sent, the model audio at the second it would play.
Writes out/proof/<call>.wav and <call>.json (captions + system events).
"""
import array, json, pathlib, subprocess, sys, wave
from playback import heard_at, model_words
ROOT = pathlib.Path(__file__).resolve().parent
RAW = ROOT / "out"; OUT = RAW / "proof"; OUT.mkdir(exist_ok=True)
RATE, PIECE = 24000, 960                      # model audio arrived in 40 ms pieces
src = next(RAW.glob(f"{sys.argv[1]}*.json")); d = json.loads(src.read_text())

def pcm(path, rate=None):
    if rate:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"], capture_output=True, check=True).stdout
    else:
        with wave.open(str(path)) as w: raw = w.readframes(w.getnframes())
    return array.array("h", raw)

loud = lambda a: (sum(x * x for x in a) / len(a)) ** 0.5 > 300
model = pcm(src.with_suffix(".wav"))
pieces = [model[i:i + PIECE] for i in range(0, len(model), PIECE)]
times = iter(d["speech"]); n_loud = sum(loud(p) for p in pieces)
assert n_loud == len(d["speech"]), (n_loud, len(d["speech"]))
mix = array.array("i", bytes(4 * int(RATE * (d["seconds"] + 2))))
cursor, drift = 0.0, 0.0
for p in pieces:
    if loud(p):
        t = next(times)[0]; drift = max(drift, abs(t - cursor))
        if abs(t - cursor) > 0.03: cursor = t       # follow the logged playback time; ignore rounding
    at = round(cursor * RATE)
    for i, x in enumerate(p): mix[at + i] += x
    cursor += len(p) / RATE
for x in d["log"]:
    if x["kind"] == "user_speech":
        at = round(x["t"] * RATE)
        for i, v in enumerate(pcm(RAW / f"{x['line']}.wav", RATE)): mix[at + i] += v
with wave.open(str(OUT / f"{sys.argv[1]}.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
    w.writeframes(array.array("h", [max(-32768, min(32767, x)) for x in mix]).tobytes())

heard = heard_at(d)
words = [[heard(t), w] for t, w in model_words(d["log"])]
caller = [[x["t"], x["line"]] for x in d["log"] if x["kind"] == "user_speech"]
events = [{k: x[k] for k in ("t", "kind", "name", "day", "result") if k in x} for x in d["log"] if x["kind"] in ("tool_start", "tool_result")]
(OUT / f"{sys.argv[1]}.json").write_text(json.dumps(dict(label=d["label"], mode=d["mode"], delay=d["delay"], words=words, caller=caller, events=events), indent=1))
print("ok", d["label"], len(words), "words", caller)
