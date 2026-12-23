"""A fund's payout day must not be read as money leaving the fund."""
import sys
import types
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend import run_daily as engine
from backend.flow_windows import compute_flow_windows, load_config

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
FUND = {"id": "dollar_etf", "symbol": "UUP", "asset_type": "currency", "region": "US"}


def dollar_fund(payout=0.7):
    """A fund that drifts up gently, on rising volume, and pays out on its last day."""
    index = pd.bdate_range(end="2026-12-21", periods=80)
    i = np.arange(80)
    true_value = 28 * 1.0008 ** i * (1 + 0.0004 * (-1.0) ** i)
    close = true_value.copy()
    close[-1] -= payout
    adjusted = true_value * (1 - payout / true_value[-2])   # Yahoo scales the days before a payout
    adjusted[-1] = close[-1]
    return pd.DataFrame({"Close": close, "Adj Close": adjusted, "Volume": 1e6 * 1.02 ** i}, index=index)


def test_the_payout_day_reads_as_outflow_only_without_the_fix():
    cfg = load_config()
    before = compute_flow_windows(dollar_fund(), FUND, NOW, cfg)
    after = compute_flow_windows(engine.payout_adjusted(dollar_fund()), FUND, NOW, cfg)
    assert before["week"]["signal"] == "outflow" and before["day"]["price"] == "down"
    assert after["week"]["signal"] == "inflow" and after["month"]["price"] == "up"


def test_the_download_uses_the_corrected_closes(monkeypatch):
    fake = types.SimpleNamespace(download=lambda *a, **k: dollar_fund())
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    frame, day, _ = engine.fetch_yfinance(FUND)
    assert day == "2026-12-21"
    assert frame["Close"].iloc[-1] > frame["Close"].iloc[-6]


def test_plain_closes_are_kept_when_there_is_nothing_to_correct_with():
    frame = dollar_fund()
    plain = frame.drop(columns="Adj Close")
    assert engine.payout_adjusted(plain)["Close"].equals(plain["Close"])
    holes = frame.copy()
    holes.iloc[10, holes.columns.get_loc("Adj Close")] = np.nan   # never mix the two scales
    assert engine.payout_adjusted(holes)["Close"].equals(frame["Close"])


def test_a_day_without_a_close_stays_empty():
    frame = dollar_fund()
    frame.iloc[5, :2] = np.nan
    fixed = engine.payout_adjusted(frame)["Close"]
    assert np.isnan(fixed.iloc[5]) and fixed.notna().sum() == 79
