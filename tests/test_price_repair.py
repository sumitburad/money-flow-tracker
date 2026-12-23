"""Missing days are rebuilt from hourly bars, and a payout the source has not recorded is corrected."""
import sys
import types
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from backend import run_daily as engine
from backend.flow_windows import bar_is_complete, load_config
from backend.price_repair import (add_unrecorded_payouts, can_fill, fill_missing_days,
                                  load_payouts, missing_weekdays)

INDIA = {"id": "niftybees", "symbol": "NIFTYBEES.NS", "asset_type": "equity", "region": "IN"}
DAYS = pd.bdate_range(end="2026-12-22", periods=80)
D18, D21, D22 = date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)


def daily(drop=()):
    i = np.arange(80)
    close = 100 * 1.001 ** i * (1 + 0.002 * (-1.0) ** i)
    frame = pd.DataFrame({"Close": close, "Adj Close": close, "Volume": 1000.0 + 5 * i,
                          "Dividends": 0.0}, index=DAYS)
    return frame[[d.date() not in drop for d in frame.index]]


def hourly(share=0.8, wobble=0.0):
    """Four bars a day in exchange time; together they carry ``share`` of the daily volume."""
    full, rows = daily(), {}
    for n, (day, row) in enumerate(full.tail(20).iterrows()):
        part = share * (1 + wobble * (-1) ** n)
        for hour in range(4):
            stamp = pd.Timestamp(day).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=10 + hour)
            rows[stamp] = {"Close": row["Close"] * (1 if hour == 3 else 0.99),
                           "Volume": row["Volume"] * part / 4}
    return pd.DataFrame.from_dict(rows, orient="index")


def test_the_missing_days_come_back_with_the_right_close_and_a_scaled_volume():
    fixed, filled = fill_missing_days(daily({D18, D21, D22}), hourly(), date(2026, 12, 23))
    assert filled == [D18, D21, D22]
    pd.testing.assert_frame_equal(fixed[["Close", "Adj Close", "Volume"]],
                                  daily()[["Close", "Adj Close", "Volume"]], check_freq=False)


def test_an_empty_row_is_filled_and_other_days_are_never_touched():
    frame = daily()
    frame.loc["2026-12-22", ["Close", "Adj Close", "Volume"]] = np.nan
    wrong = hourly() * 1.5                       # hourly bars that disagree everywhere
    fixed, filled = fill_missing_days(frame, wrong, date(2026, 12, 23))
    assert filled == [D22] and len(fixed) == 80
    pd.testing.assert_frame_equal(fixed.iloc[:-1], frame.iloc[:-1], check_freq=False)


def test_volume_stays_empty_when_hourly_and_daily_do_not_agree():
    fixed, filled = fill_missing_days(daily({D22}), hourly(wobble=0.6), date(2026, 12, 23))
    assert filled == [D22] and np.isnan(fixed["Volume"].iloc[-1]) and fixed["Close"].iloc[-1] > 0


def test_a_holiday_is_not_invented_and_no_gap_changes_nothing():
    bars = hourly()
    bars = bars[[d.date() != D22 for d in bars.index]]
    fixed, filled = fill_missing_days(daily({D22}), bars, date(2026, 12, 23))
    assert filled == [] and len(fixed) == 79
    same, none = fill_missing_days(daily(), hourly(), date(2026, 12, 23))
    assert none == [] and same.equals(daily())


@pytest.mark.parametrize("hour, expected", [(9, []), (19, [D22])])
def test_the_same_day_counts_only_once_its_session_is_over(hour, expected):
    # 19:00 UTC is 00:30 in India: the hour at which the day used to go missing.
    now = datetime(2026, 12, 22, hour, 0, tzinfo=timezone.utc)
    done = lambda d: bar_is_complete(d, INDIA, now, load_config())  # noqa: E731
    assert missing_weekdays(daily({D22}), now.date(), done) == expected


def test_a_filled_day_before_a_recorded_payout_is_put_on_the_same_scale():
    frame = daily()
    paid, eve = 2.0, frame["Close"].loc["2026-12-21"]
    frame["Adj Close"] = frame["Adj Close"].where(frame.index >= "2026-12-22",
                                                  frame["Adj Close"] * (1 - paid / eve))
    frame.loc["2026-12-22", "Dividends"] = paid
    holed = frame.drop(pd.Timestamp("2026-12-21"))
    fixed, _ = fill_missing_days(holed, hourly(), date(2026, 12, 23))
    assert fixed["Adj Close"].loc["2026-12-21"] == pytest.approx(frame["Adj Close"].loc["2026-12-21"])


def test_round_the_clock_markets_are_left_alone():
    assert can_fill(INDIA) and can_fill({"symbol": "^GSPC"}) and can_fill({"symbol": "UUP"})
    assert not any(can_fill({"symbol": s}) for s in ("GC=F", "INR=X", "BTC-USD", "DX-Y.NYB", ""))


def paying_fund(recorded=False):
    frame = daily()
    frame.loc[frame.index >= "2026-12-21", ["Close", "Adj Close"]] -= 0.7
    if recorded:
        frame.loc["2026-12-21", "Dividends"] = 0.7
    return frame


LISTED = [{"symbol": "UUP", "ex_date": D21, "amount": 0.7}]


def test_a_listed_payout_is_corrected_only_until_the_source_records_it():
    raw = paying_fund()
    fixed = add_unrecorded_payouts(raw, "UUP", LISTED)
    move = fixed["Adj Close"].pct_change().loc["2026-12-21"]
    assert move == pytest.approx(daily()["Close"].pct_change().loc["2026-12-21"], abs=1e-4)
    assert fixed["Close"].equals(raw["Close"])
    for frame, symbol in ((paying_fund(recorded=True), "UUP"), (raw, "UDN"),
                          (raw[raw.index < "2026-12-21"], "UUP"), (raw.drop(columns="Dividends"), "UUP")):
        assert add_unrecorded_payouts(frame, symbol, LISTED).equals(frame)
    assert add_unrecorded_payouts(raw, "UUP", [dict(LISTED[0], amount=90)]).equals(raw)


def test_the_checked_in_payout_list_is_readable():
    assert {"UUP"} <= {p["symbol"] for p in load_payouts()}


def fake_source(frame, bars=None, fail=False):
    def history(**_):
        if fail:
            raise RuntimeError("source down")
        return bars
    return types.SimpleNamespace(download=lambda *a, **k: frame,
                                 Ticker=lambda s: types.SimpleNamespace(history=history))


def test_the_download_is_repaired_and_a_failed_repair_never_stops_it(monkeypatch):
    monkeypatch.setattr(engine, "now_utc", lambda: datetime(2026, 12, 23, 4, 50, tzinfo=timezone.utc))
    monkeypatch.setattr(engine, "REBUILT_DAYS", {})
    monkeypatch.setitem(sys.modules, "yfinance", fake_source(daily({D18, D21, D22}), hourly()))
    frame, day, _ = engine.fetch_yfinance(INDIA)
    assert day == "2026-12-22" and len(frame) == 80
    assert engine.REBUILT_DAYS == {"niftybees": ["2026-12-18", "2026-12-21", "2026-12-22"]}
    monkeypatch.setitem(sys.modules, "yfinance", fake_source(daily({D18, D21, D22}), fail=True))
    assert engine.fetch_yfinance(INDIA)[1] == "2026-12-17"
