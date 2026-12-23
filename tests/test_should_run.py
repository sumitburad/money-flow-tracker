"""Which scheduled slots do the work: the first one after each market close."""
import importlib.util
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("should_run", ROOT / "scripts" / "should_run.py")
should_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(should_run)

decide = should_run.decide
US_SLOT, INDIA_SLOT = "7 2 * * *", "37 13 * * *"


def at(text):  # UTC time
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def status(utc_time, state="degraded", needs_retry=False, slot="primary"):
    ist = at(utc_time).astimezone(should_run.IST)
    return {"as_of_ist": ist.isoformat(), "status": state,
            "needs_retry": needs_retry, "run_slot": slot}


def test_manual_click_always_runs():
    run, slot, _ = decide("workflow_dispatch", "", status("2026-12-22T23:00:00"), at("2026-12-22T23:30:00"))
    assert run and slot == "manual"


def test_the_first_slot_after_the_us_close_runs_and_later_ones_stop():
    afternoon = status("2026-12-22T12:00:00")
    run, slot, reason = decide("schedule", US_SLOT, afternoon, at("2026-12-22T22:45:00"))
    assert run and slot == "primary" and "US close" in reason
    run, slot, reason = decide("schedule", US_SLOT, status("2026-12-22T22:45:00"), at("2026-12-23T02:07:00"))
    assert not run and slot == "backup" and "already worked" in reason


def test_a_slot_that_starts_before_the_close_does_not_waste_a_run():
    assert not decide("schedule", "37 17 * * *", status("2026-12-22T12:00:00"), at("2026-12-22T17:37:00"))[0]


def test_an_overnight_run_does_not_excuse_the_india_close():
    overnight = status("2026-12-22T23:00:00")
    assert not decide("schedule", INDIA_SLOT, overnight, at("2026-12-23T10:29:00"))[0]
    run, _, reason = decide("schedule", INDIA_SLOT, overnight, at("2026-12-23T10:43:00"))
    assert run and "India close" in reason


def test_missing_failed_or_unreadable_status_means_run():
    now = at("2026-12-23T02:07:00")
    assert decide("schedule", US_SLOT, None, now)[0]
    assert decide("schedule", US_SLOT, {"status": "ok"}, now)[0]
    assert decide("schedule", US_SLOT, status("2026-12-22T23:00:00", state="failed"), now)[0]


def test_a_source_that_needed_a_retry_is_tried_once_more_only():
    now = at("2026-12-23T02:07:00")
    run, slot, reason = decide("schedule", US_SLOT, status("2026-12-22T23:00:00", needs_retry=True), now)
    assert run and slot == "backup" and "retry" in reason
    assert not decide("schedule", US_SLOT,
                      status("2026-12-22T23:30:00", needs_retry=True, slot="backup"), now)[0]


def test_unknown_schedule_runs_to_be_safe():
    assert decide("schedule", "1 1 * * *", status("2026-12-22T23:00:00"), at("2026-12-23T02:07:00"))[0]


def test_cli_writes_github_outputs(tmp_path, monkeypatch, capsys):
    out, summary, path = tmp_path / "out.txt", tmp_path / "summary.md", tmp_path / "status.json"
    path.write_text(json.dumps(status("2026-12-22T23:00:00")))
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    should_run.main(["--event", "schedule", "--schedule", US_SLOT,
                     "--status", str(path), "--now", "2026-12-23T02:07:00+00:00"])
    assert out.read_text() == "run=false\nslot=backup\n"
    assert "Skipped." in summary.read_text()
    assert capsys.readouterr().out.startswith("SKIP:")


def test_schedules_match_the_workflow_file():
    text = (ROOT / ".github" / "workflows" / "daily.yml").read_text()
    assert sorted(re.findall(r'- cron: "([^"]+)"', text)) == sorted(should_run.SLOTS)


def test_close_times_match_the_flow_settings():
    cfg = yaml.safe_load((ROOT / "config" / "flow_windows.yaml").read_text())["session_complete_after_utc"]
    ours = {name: "%02d:%02d" % (h, m) for name, h, m in should_run.CLOSES}
    assert ours == {"US": cfg["US"], "India": cfg["IN"]}


def test_a_steady_github_delay_still_lands_between_the_us_close_and_the_india_open():
    # Delays seen in December 2026 ran from about 2.5 to 8 hours. India opens at 03:45 UTC.
    day = at("2026-12-22T00:00:00")
    close, opening = day + timedelta(hours=22.5), day + timedelta(hours=27.75)
    starts = []
    for cron, market in should_run.SLOTS.items():
        minute, hour = map(int, cron.split()[:2])
        if market == "US":
            starts.append(day + timedelta(days=1 if hour < 12 else 0, hours=hour, minutes=minute))
    for half_hours in range(0, 19):  # no delay up to 9 hours
        delay = timedelta(hours=half_hours / 2)
        assert any(close <= s + delay <= opening - timedelta(minutes=10) for s in starts), delay
