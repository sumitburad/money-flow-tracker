"""Temporary check: which days does the price source leave empty, and is UUP's payout corrected?
Prints dates and yes/no answers only, never a price, volume or percentage."""
import pandas as pd, yfinance as yf
print("yfinance", yf.__version__, pd.Timestamp.now("UTC"))
def flat(f):
    if isinstance(f.columns, pd.MultiIndex): f.columns = f.columns.get_level_values(0)
    return f
for s in ["UUP","EEM","KBE","HYG","TLT","^GSPC","^NSEI","NIFTYBEES.NS","GOLDBEES.NS","PHARMABEES.NS","RELIANCE.NS"]:
    try:
        f = flat(yf.download(s, period="2y", interval="1d", auto_adjust=False, actions=True, progress=False, threads=False, timeout=15))
        c, a = f["Close"], f["Adj Close"]
        div = f["Dividends"] if "Dividends" in f else pd.Series(dtype=float)
        print(s, "| rows", len(f), "| adj empty where close is not:", int((a.isna() & c.notna()).sum()),
              "| adj<=0:", int((a <= 0).sum()),
              "| payout dates seen:", [d.date().isoformat() for d in div[div > 0].index[-3:]],
              "| last day adj differs from close:", next((d.date().isoformat() for d in reversed(f.index) if pd.notna(c[d]) and abs(a[d]/c[d]-1) > 1e-6), None))
        print("    last days:", [(d.date().isoformat(), "close" if pd.notna(c[d]) else "EMPTY") for d in f.index[-6:]])
        h = yf.Ticker(s).history(period="1mo", interval="1d", auto_adjust=False)
        print("    history():", [(d.date().isoformat(), "close" if pd.notna(v) else "EMPTY") for d, v in h["Close"].tail(6).items()])
        i = flat(yf.download(s, period="5d", interval="60m", auto_adjust=False, progress=False, threads=False, timeout=15))
        print("    hourly days:", sorted({d.date().isoformat() for d in i.dropna(subset=["Close"]).index}))
    except Exception as e:
        print(s, "failed", type(e).__name__, str(e)[:120])
