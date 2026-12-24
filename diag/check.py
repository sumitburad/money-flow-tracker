"""Live dry run of backend/flow_news.py. Prints figures, dates and links only, never story text."""
import tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from backend import flow_news as fn, macro_trends as mt
from backend.feed_contract import validate_macro_trends
cfg = mt.load_config(); block = cfg["foreign_flows"]; now = datetime.now(timezone.utc)
tmp = Path(tempfile.mkdtemp())
t = time.time(); months, notes, health = fn.update(block, now, store=tmp / "a.json")
print("LIVE", round(time.time() - t, 1), "s", health)
for m in months: print("  ", m)
print("NOTES", notes)
stories, _ = fn.fetch(block["news"])
for s in stories:
    r = fn.read_story(s)
    if r: print("READ", s["outlet"], s["seen"].date(), {"%d-%02d" % k: (v["value"], v["final"], v["exact"]) for k, v in r.items()})
b, h = mt.build_macro_trends(now, env={}, flows=(months, notes)); validate_macro_trends(b); print("BLOCK", h["status"], h["problems"])
f = next(x for x in b["trends"] if x["id"] == "foreign_flows"); print(f["points"], f["reading"], f["actual"])
# the whole of the past two years, replayed day by day from an empty start
base = block["news"]["feeds"][0]; old = {}
for page in range(1, 13):
    got, rep = fn.fetch({"feeds": [{**base, "url": base["url"] + "&paged=%d" % page}]})
    for s in got: old[s["url"]] = s
    print("PAGE", page, rep[0]); time.sleep(1.5)
rows = sorted(old.values(), key=lambda s: s["seen"]); held = {}; print("OLDEST", rows[0]["seen"].date(), len(rows))
for day in sorted({s["seen"] for s in rows}):
    new, notes = fn.decide([s for s in rows if day - timedelta(days=40) <= s["seen"] <= day], held)
    for k, e in new.items():
        if e != held.get(k): print("REPLAY", day.date(), k, e["value"], e.get("to", "FULL"), "about" if e.get("rounded") else "", e["stories"])
    if notes: print("REPLAY", day.date(), notes)
    held = new
