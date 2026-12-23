"""Temporary check 3: a dry run of the repaired prices. Prints dates and category words only."""
import logging, time
from collections import Counter, defaultdict
import yaml
from backend import run_daily as e
from backend.flow_windows import compute_flow_windows, load_config, completed_closes
from backend.regime import build_regime, load_config as rc
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
cfg, now, t0 = load_config(), e.now_utc(), time.time()
closes, asof, rows = {}, defaultdict(list), {}
for a in yaml.safe_load(open("config/universe.yaml"))["assets"]:
    try:
        bars, day, _ = e.fetch_yfinance(a)
        w = compute_flow_windows(bars, a, now, cfg); rows[a["id"]] = w
        closes[a["id"]] = completed_closes(bars, a, now, cfg)
        asof[(a["region"], w.get("as_of") or w.get("reason"))].append(a["id"])
    except Exception as x: print(a["id"], "FAILED", type(x).__name__, str(x)[:100])
print("seconds", round(time.time() - t0), now)
for k, v in sorted(asof.items(), key=str): print("ASOF", k, len(v), v)
print("REBUILT", Counter(tuple(v) for v in e.REBUILT_DAYS.values()))
for i in ("dollar", "dollar_etf", "nifty50", "niftybank", "niftymid", "niftybees", "bankbees", "em", "sp500"):
    w = rows[i]; print("ROW", i, w.get("as_of"), {k: (w[k]["price"], w[k]["volume"], w[k]["signal"]) for k in ("day", "week", "month") if k in w})
nv = [i for i, w in rows.items() if w.get("status") == "ok" and w["week"]["volume"] == "not_available"]
print("NO WEEK VOLUME", nv)
r = build_regime(closes, rc(), cfg, now)
print("REGIME", r["as_of"], r["label"], r["short_term_label"], {c["id"]: {k: v["vote"] for k, v in c["windows"].items()} for c in r["checks"]})
