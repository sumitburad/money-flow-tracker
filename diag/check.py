"""Temporary check 2: do hourly bars agree with the daily bars closely enough to fill a missing day?
Prints dates, counts and yes/no answers only, never a price or volume."""
import time, warnings; warnings.filterwarnings("ignore")
import pandas as pd, yaml, yfinance as yf
from concurrent.futures import ThreadPoolExecutor
def flat(f):
    if isinstance(f.columns, pd.MultiIndex): f.columns = f.columns.get_level_values(0)
    return f
u = yaml.safe_load(open("config/universe.yaml")); assets = u.get("assets") or u.get("items") or u
print(pd.Timestamp.now("UTC"), len(assets))
cols = "id | tz | missing daily days hourly has | days compared | close within .3% | volume within 10% | within 25% | median vol ratio bucket"
print(cols)
for a in assets:
    s = a["symbol"]
    try:
        t = yf.Ticker(s)
        d = t.history(period="2mo", interval="1d", auto_adjust=False)
        h = t.history(period="1mo", interval="60m", auto_adjust=False).dropna(subset=["Close"])
        g = h.groupby(h.index.date); hc, hv = g["Close"].last(), g["Volume"].sum()
        d.index = [x.date() for x in d.index]; ok = d.dropna(subset=["Close"])
        first, last = min(hc.index), max(hc.index)
        miss = [x.isoformat() for x in hc.index if x not in ok.index]
        both = [x for x in hc.index if x in ok.index and x not in (first, last)]
        pc = sum(abs(hc[x] / ok.loc[x, "Close"] - 1) < .003 for x in both)
        vr = [hv[x] / ok.loc[x, "Volume"] for x in both if ok.loc[x, "Volume"] > 0 and hv[x] > 0]
        med = pd.Series(vr).median() if vr else float("nan")
        b = "none" if not vr else "<.75" if med < .75 else ".75-.9" if med < .9 else ".9-1.1" if med <= 1.1 else ">1.1"
        print(a["id"], "|", h.index.tz, "|", miss, "|", len(both), "|", pc, "|", sum(abs(v-1) < .1 for v in vr), "|", sum(abs(v-1) < .25 for v in vr), "|", b)
    except Exception as e:
        print(a["id"], "failed", type(e).__name__, str(e)[:100])
