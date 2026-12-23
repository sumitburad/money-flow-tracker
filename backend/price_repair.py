"""Repairs the two known holes in Yahoo's daily prices before anything is read from them.

1. Missing days. For some hours after midnight in a market's own time zone, Yahoo leaves the last
   day (for some Indian funds the last three) out of its daily table, although its hourly table has
   them. The day is rebuilt from the hourly bars: the last hourly close, and the hourly volume
   scaled by how this item's daily and hourly volume usually compare. Where the two do not agree
   well enough, the volume stays empty and the page shows no volume clue instead of a guess.
2. Payouts. "Adj Close" corrects the price drop on a payout day, but Yahoo can record the payout
   days late. config/payouts.yaml lists such payouts until it does.

Works on prices in memory only; no price or volume is written out.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

LOG = logging.getLogger(__name__)
PAYOUTS_PATH = Path(__file__).resolve().parent.parent / "config" / "payouts.yaml"
LOOK_BACK_DAYS = 9          # only recent holes matter, and only these can be rebuilt well
MIN_COMPARED_DAYS = 8       # days with both kinds of volume needed before scaling
AGREE_WITHIN = 0.25         # a scaled day "agrees" when it is this close to the daily figure
AGREE_SHARE = 0.75          # share of compared days that must agree


def can_fill(asset) -> bool:
    """Shares, bond funds, metal funds and fear gauges. Futures, currencies and crypto trade round
    the clock, so an hourly day and a daily bar do not cover the same hours."""
    symbol = str(asset.get("symbol") or "")
    return bool(symbol) and not (symbol.endswith(("=F", "=X", "-USD")) or symbol == "DX-Y.NYB")


def missing_weekdays(frame, today: date, is_complete=None) -> list[date]:
    """Recent weekdays without a close (a holiday looks the same). ``today`` counts only when
    ``is_complete(day)`` says its session is over."""
    have = {d.date() for d in frame.index[frame["Close"].notna()]}
    days = (today - timedelta(days=back) for back in range(LOOK_BACK_DAYS, -1, -1))
    return [d for d in days if d.weekday() < 5 and d not in have
            and (d < today or (is_complete is not None and is_complete(d)))]


def _volume_scale(frame, hourly_volume, skip):
    """How many daily units one hourly unit stands for, or None when the two do not agree."""
    if "Volume" not in frame:
        return None
    daily = {d.date(): v for d, v in frame["Volume"].items()}
    ratios = pd.Series([daily[d] / v for d, v in hourly_volume.items()
                        if d not in skip and v > 0 and pd.notna(daily.get(d)) and daily[d] > 0],
                       dtype=float)
    if len(ratios) < MIN_COMPARED_DAYS:
        return None
    scale = float(ratios.median())
    agree = ((scale / ratios - 1).abs() <= AGREE_WITHIN).mean()
    return scale if agree >= AGREE_SHARE else None


def fill_missing_days(frame, hourly, today: date, is_complete=None):
    """``frame`` with recent missing days rebuilt from ``hourly`` (exchange time). Never changes a
    day that already has a close."""
    wanted = missing_weekdays(frame, today, is_complete)
    if not wanted or hourly is None or len(hourly) == 0:
        return frame, []
    bars = hourly.dropna(subset=["Close"]).sort_index()
    if not len(bars):
        return frame, []
    grouped = bars.groupby(bars.index.date)
    closes, volumes = grouped["Close"].last(), grouped["Volume"].sum()
    # The first hourly day is cut off and the last may still be running: compare neither.
    scale = _volume_scale(frame, volumes, {min(closes.index), max(closes.index)})
    frame = frame.sort_index().copy()
    filled = []
    for day in wanted:
        if day not in closes.index or not closes[day] > 0:
            continue
        stamp = pd.Timestamp(day)
        if frame.index.tz is not None:
            stamp = stamp.tz_localize(frame.index.tz)
        frame.loc[stamp, "Close"] = float(closes[day])
        if "Volume" in frame:
            frame.loc[stamp, "Volume"] = (float(volumes[day]) * scale
                                          if scale and volumes[day] > 0 else float("nan"))
        filled.append(day)
    frame = frame.sort_index()
    if "Adj Close" in frame:
        for day in reversed(filled):
            at = [d.date() for d in frame.index].index(day)
            factor = 1.0
            if at + 1 < len(frame):
                after = frame.iloc[at + 1]
                if after["Close"] > 0 and after["Adj Close"] > 0:
                    factor = after["Adj Close"] / after["Close"]
                    paid = after.get("Dividends", 0)
                    if pd.notna(paid) and paid > 0:
                        factor *= 1 - paid / frame["Close"].iloc[at]
            frame.iloc[at, frame.columns.get_loc("Adj Close")] = frame["Close"].iloc[at] * factor
    return frame, filled


def load_payouts(path=None) -> list[dict]:
    data = yaml.safe_load(Path(path or PAYOUTS_PATH).read_text(encoding="utf-8")) or {}
    return [p for p in data.get("payouts") or []
            if isinstance(p, dict) and isinstance(p.get("ex_date"), date)
            and isinstance(p.get("amount"), (int, float)) and p["amount"] > 0]


def add_unrecorded_payouts(frame, symbol, payouts):
    """Correct "Adj Close" for a listed payout that the price source has not recorded."""
    if "Adj Close" not in frame or "Close" not in frame:
        return frame
    for payout in payouts:
        if payout.get("symbol") != symbol:
            continue
        ex_date = payout["ex_date"]
        days = pd.Series([d.date() for d in frame.index], index=frame.index)
        if "Dividends" not in frame:
            continue   # cannot tell whether the source already has it
        near = (days >= ex_date - timedelta(days=4)) & (days <= ex_date + timedelta(days=4))
        if (frame["Dividends"].where(near).fillna(0) > 0).any():
            continue   # recorded by now, so already corrected
        before = days < ex_date
        previous = frame["Close"].where(before).dropna()
        if previous.empty or not (days >= ex_date).any():
            continue
        factor = 1 - payout["amount"] / float(previous.iloc[-1])
        if not 0.5 < factor < 1:
            LOG.warning("Payout listed for %s does not look right; ignored", symbol)
            continue
        frame = frame.assign(**{"Adj Close": frame["Adj Close"].where(~before,
                                                                      frame["Adj Close"] * factor)})
    return frame
