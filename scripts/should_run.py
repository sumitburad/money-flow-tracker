"""Decide whether a scheduled refresh is needed. Uses only the Python standard library.

The page needs two refreshes a day, each after a market close:

    after 04:00 IST  the US close of the night before is in  (22:30 UTC)
    after 16:00 IST  the India close of the day is in        (10:30 UTC)

GitHub starts scheduled runs late, often by 3 to 8 hours, so one well-timed slot is not enough.
The workflow therefore has several staggered slots, and every one asks the same question here:
has a good snapshot been collected since the latest close? If yes, it stops within seconds.
A click on "Run workflow" always runs.

Usage (inside the workflow):
    python3 scripts/should_run.py --event "$EVENT" --schedule "$SCHEDULE"
It prints a plain-language reason and writes ``run=true|false`` and
``slot=primary|backup|manual`` to $GITHUB_OUTPUT when that file exists.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))
# cron text (UTC) -> the close it is meant to follow. Keep in step with .github/workflows/daily.yml.
SLOTS = {"37 17 * * *": "US", "37 19 * * *": "US", "7 21 * * *": "US",
         "43 22 * * *": "US", "37 0 * * *": "US", "7 2 * * *": "US",
         "37 6 * * *": "India", "43 10 * * *": "India",
         "37 13 * * *": "India", "7 16 * * *": "India"}
# When each close is in the data (UTC). Same times as session_complete_after_utc in
# config/flow_windows.yaml.
CLOSES = (("India", 10, 30), ("US", 22, 30))


def latest_close(now_utc):
    """(market, moment) of the newest close whose data is already available."""
    found = []
    for back in (0, 1):
        day = now_utc - timedelta(days=back)
        for market, hour, minute in CLOSES:
            moment = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if moment <= now_utc:
                found.append((moment, market))
    moment, market = max(found)
    return market, moment


def read_status(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_stamp(text):
    try:
        stamp = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else None


def decide(event, schedule, status, now_utc):
    """Return (run: bool, slot: str, reason: str)."""
    if event != "schedule":
        return True, "manual", "You started this run yourself, so it always runs."
    now_utc = now_utc.astimezone(timezone.utc)
    market, close = latest_close(now_utc)
    last = parse_stamp((status or {}).get("as_of_ist"))
    good = bool(last and status.get("status") in ("ok", "degraded"))
    if schedule not in SLOTS:
        return True, "primary", "Unrecognised schedule %r: running to be safe." % schedule
    if not good or last < close:
        return (True, "primary",
                "No good refresh since the latest %s close (%s IST), so this run is needed."
                % (market, close.astimezone(IST).strftime("%d %b %H:%M")))
    if not status.get("needs_retry"):
        return (False, "backup",
                "The refresh after the latest %s close already worked (%s IST). Nothing to do."
                % (market, last.astimezone(IST).strftime("%d %b %H:%M")))
    if status.get("run_slot") == "backup":
        return (False, "backup",
                "A repeat already ran once since the latest %s close. Not repeating." % market)
    return (True, "backup",
            "The refresh after the latest %s close worked but a data source needed a retry. "
            "Trying again." % market)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default="workflow_dispatch")
    parser.add_argument("--schedule", default="")
    parser.add_argument("--status", default=str(ROOT / "docs" / "status.json"))
    parser.add_argument("--now", default=None, help="ISO time, for testing only")
    args = parser.parse_args(argv)
    now = parse_stamp(args.now) if args.now else datetime.now(timezone.utc)
    run, slot, reason = decide(args.event, args.schedule.strip(),
                               read_status(args.status), now)
    print(("RUN: " if run else "SKIP: ") + reason)
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("run=%s\nslot=%s\n" % ("true" if run else "false", slot))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("**%s** %s\n\n" % ("Running." if run else "Skipped.", reason))
    return 0


if __name__ == "__main__":
    sys.exit(main())
