import json

from backend import recent_trend


def feed(day, run_day, month="mixed", week="mixed", buckets=None, items=None):
    buckets = buckets or {"crypto": ("outflow_led", "outflow_led"), "metals": ("mixed", "mixed")}
    items = items or {"gold": ("unclear", "unclear")}
    return {
        "run_date_ist": run_day,
        "regime": {"as_of": day, "label": month, "short_term_label": week},
        "rotation": {"buckets": [
            {"id": b, "name": b.title(), "windows": {"week": {"verdict": w}, "month": {"verdict": m}}}
            for b, (w, m) in buckets.items()]},
        "items": [{"id": i, "item": i.title(), "flow_windows": {
            "status": "ok", "week": {"signal": w, "price": "up"}, "month": {"signal": m}}}
            for i, (w, m) in items.items()],
    }


def write(folder, name, payload):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(payload))


def test_needs_two_sessions(tmp_path):
    write(tmp_path, "2026-12-01.json", feed("2026-12-01", "2026-12-01"))
    assert recent_trend.build(tmp_path) is None
    assert recent_trend.write(tmp_path, [tmp_path / "out.json"]) is False
    assert not (tmp_path / "out.json").exists()


def test_weekend_runs_keep_one_entry_per_session(tmp_path):
    write(tmp_path, "2026-12-04.json", feed("2026-12-04", "2026-12-04", month="risk_off"))
    write(tmp_path, "2026-12-05.json", feed("2026-12-05", "2026-12-05", month="risk_off"))
    write(tmp_path, "2026-12-06.json", feed("2026-12-05", "2026-12-06", month="mixed"))
    write(tmp_path, "notes.json", {"ignored": True})
    write(tmp_path, "2026-11-15.json", {"schema_version": "1.0"})  # older feed without regime
    out = recent_trend.build(tmp_path)
    # Saturday's date comes from crypto and currencies; it is still Friday's session
    assert out is None
    write(tmp_path, "2026-12-03.json", feed("2026-12-03", "2026-12-03", month="risk_off"))
    out = recent_trend.build(tmp_path)
    assert [s["session"] for s in out["sessions"]] == ["2026-12-03", "2026-12-04"]
    assert out["sessions"][-1]["run_day"] == "2026-12-06"  # newest run of the session wins
    assert out["changes"]["since"] == "2026-12-03"
    assert out["changes"]["tone"] == [{"window": "month", "from": "risk_off", "to": "mixed"}]


def test_a_friday_signal_is_not_counted_twice_over_a_weekend(tmp_path):
    for n in range(1, 13):  # Tue 1 Dec to Sat 12 Dec 2026: 9 trading days
        day = "2026-12-%02d" % n
        write(tmp_path, day + ".json", feed(day, day, items={"gold": ("outflow", "unclear")}))
    out = recent_trend.build(tmp_path)
    assert len(out["sessions"]) == 9
    assert out["persistent"]["outflow"] == []  # needs 10 real sessions


def test_changes_streaks_and_words_only(tmp_path):
    trading_days = [2, 3, 4, 5, 6, 9, 10, 11, 12, 13]  # ten weekdays of November 2026
    for n, date_of_month in enumerate(trading_days, start=1):
        day = "2026-11-%02d" % date_of_month
        crypto = ("outflow_led" if n > 7 else "mixed", "mixed")
        gold = ("inflow" if n >= 4 else "unclear", "unclear")
        silver = ("outflow" if n == 10 else "unclear", "unclear")
        write(tmp_path, day + ".json", feed(day, day, buckets={"crypto": crypto, "metals": ("mixed", "mixed")},
                                            items={"gold": gold, "silver": silver}))
    out = recent_trend.build(tmp_path)
    ch = out["changes"]
    assert ch["since"] == "2026-11-12"
    assert ch["groups"] == []
    assert [x["id"] for x in ch["week_turned_outflow"]] == ["silver"]
    streak = {s["id"]: s for s in out["streaks"]}
    assert streak["crypto"] == {"id": "crypto", "name": "Crypto", "verdict": "outflow_led", "sessions": 3}
    assert streak["metals"]["sessions"] == 10
    assert [x["id"] for x in out["persistent"]["inflow"]] == ["gold"]
    assert out["persistent"]["inflow"][0]["sessions"] == 7
    text = json.dumps(out)
    assert "price" not in text and "score" not in text  # categories only, nothing numeric from markets


def test_unknown_words_are_not_passed_through(tmp_path):
    write(tmp_path, "2026-12-01.json", feed("2026-12-01", "2026-12-01"))
    write(tmp_path, "2026-12-02.json", feed("2026-12-02", "2026-12-02", month="<script>",
                                            buckets={"crypto": ("BUY NOW", "mixed")}))
    out = recent_trend.build(tmp_path)
    last = out["sessions"][-1]
    assert last["tone"]["month"] == "not_enough_data"
    assert last["buckets"]["crypto"]["week"] == "not_enough_data"
