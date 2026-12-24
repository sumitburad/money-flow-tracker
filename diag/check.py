"""What a whole refresh, with no AI keys and nothing published, wrote for the flow figures."""
import json, pathlib, subprocess
print(pathlib.Path("data/macro/foreign_flows.json").read_text()[:2500])
f = json.load(open("docs/feed/v1/latest.json")); t = [x for x in f["macro_trends"]["trends"] if x["id"] == "foreign_flows"][0]
print(f["macro_trends"]["generated_at_utc"], t["points"], t["actual"])
for p in pathlib.Path(".").glob("data/health/*.json"):
    d = json.loads(p.read_text())
    if isinstance(d, dict) and d.get("foreign_flows_news"): print(p, d["foreign_flows_news"])
print(subprocess.run("git status --short | cut -c1-80 | head -40", shell=True, capture_output=True, text=True).stdout)
