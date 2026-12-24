from backend import flow_news as fn, macro_trends as mt
b = mt.load_config()["foreign_flows"]["news"]["feeds"]; seen = {}
import time
for page in range(7, 12):
    for s in fn.fetch({"feeds": [{**b[0], "url": b[0]["url"] + "&paged=%d" % page}]})[0]: seen[s["url"]] = s
    time.sleep(1)
for s in fn.fetch({"feeds": b[1:]})[0]: seen[s["url"]] = s
for s in sorted(seen.values(), key=lambda s: s["seen"]):
    d = str(s["seen"].date())
    if d[:7] in ("2024-06", "2024-07", "2024-08", "2024-09", "2026-12"):
        print("S", d, s["title"], {"%d-%02d" % k: v["value"] for k, v in fn.read_story(s).items()})
        for x in fn._sentences(s["body"]):
            if fn.AMOUNT.search(x): print("   ~", x[:420])
