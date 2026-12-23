"""What changed and what persisted: a small digest of the dated daily feeds.

Reads the dated copies in data/feed/v1/daily/ (one per run day, already published)
and writes a short summary the dashboard shows near the top:

  * the risk tone (month and week label) for each of the last sessions,
  * each group's week and month verdict for each of the last sessions,
  * what changed since the session before (tone, group verdicts, items that turned
    to inflow or outflow over the week),
  * which groups have held the same week verdict for several sessions in a row,
  * which items showed the same week signal in most of the last sessions.

Same rules as the feed: only words, categories and counts of sessions. No price,
volume, return, percentage, score or ranking is read into or written out of this
file, and nothing here is a signal to buy or sell. A weekend or holiday run repeats
the last market session; only the newest run for each market session is kept.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

SCHEMA = "recent-1"
DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")
KEEP_SESSIONS = 30          # sessions shown in the strips
PERSIST_SESSIONS = 10       # look-back for "persistent" items
PERSIST_AT_LEAST = 6        # same signal in at least this many of them
TONES = ("risk_on", "risk_off", "mixed", "not_enough_data")
VERDICTS = ("inflow_led", "outflow_led", "mixed", "not_enough_data", "not_applicable")
SIGNALS = ("inflow", "inflow_fading", "outflow", "outflow_fading", "unclear", "not_available")
NOTICE = ("Built from the dashboard's own dated daily snapshots. Words and counts only. "
          "It describes what already happened and is not a signal to buy or sell.")


def _word(value, allowed, default):
    return value if value in allowed else default


def _market_day(day: str) -> str | None:
    """The trading day a snapshot belongs to: a Saturday or Sunday counts as the Friday before.

    Crypto and currencies carry weekend dates, which used to make a weekend look like a session
    of its own and count the Friday twice.
    """
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return None
    return (d - timedelta(days=max(0, d.weekday() - 4))).isoformat()


def _session(feed: dict) -> dict | None:
    """The parts of one dated feed this digest needs, or None if it is too old."""
    regime, rotation = feed.get("regime"), feed.get("rotation")
    if not isinstance(regime, dict) or not isinstance(rotation, dict):
        return None
    day = regime.get("as_of")
    if not isinstance(day, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        return None
    day = _market_day(day)
    if day is None:
        return None
    buckets = {}
    for b in rotation.get("buckets") or []:
        if not isinstance(b, dict) or not isinstance(b.get("id"), str):
            continue
        windows = b.get("windows") or {}
        buckets[b["id"]] = {
            w: _word((windows.get(w) or {}).get("verdict"), VERDICTS, "not_enough_data")
            for w in ("week", "month")}
    signals = {}
    for item in feed.get("items") or []:
        fw = item.get("flow_windows") if isinstance(item, dict) else None
        if not isinstance(fw, dict) or fw.get("status") != "ok" or not isinstance(item.get("id"), str):
            continue
        signals[item["id"]] = {
            w: _word((fw.get(w) or {}).get("signal"), SIGNALS, "not_available")
            for w in ("week", "month")}
    return {
        "session": day,
        "run_day": str(feed.get("run_date_ist") or ""),
        "tone": {"month": _word(regime.get("label"), TONES, "not_enough_data"),
                 "week": _word(regime.get("short_term_label"), TONES, "not_enough_data")},
        "buckets": buckets,
        "_signals": signals,
        "_names": {i["id"]: str(i.get("item") or i["id"]) for i in feed.get("items") or []
                   if isinstance(i, dict) and isinstance(i.get("id"), str)},
        "_bucket_names": {b["id"]: str(b.get("name") or b["id"])
                          for b in rotation.get("buckets") or []
                          if isinstance(b, dict) and isinstance(b.get("id"), str)},
    }


def load_sessions(daily_dir: Path) -> list[dict]:
    """One entry per market session, oldest first; the newest run of a session wins."""
    by_session: dict[str, dict] = {}
    for path in sorted(Path(daily_dir).glob("*.json")):
        if not DAY_FILE.match(path.name):
            continue
        try:
            feed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(feed, dict):
            continue
        row = _session(feed)
        if row is not None:
            by_session[row["session"]] = row   # files are read in date order
    return [by_session[k] for k in sorted(by_session)]


def _changes(prev: dict, last: dict, names: dict, bucket_names: dict) -> dict:
    tone = [{"window": w, "from": prev["tone"][w], "to": last["tone"][w]}
            for w in ("month", "week") if prev["tone"][w] != last["tone"][w]]
    groups = []
    for bid, now in last["buckets"].items():
        before = prev["buckets"].get(bid)
        if not before:
            continue
        for w in ("week", "month"):
            if before[w] != now[w] and now[w] != "not_applicable":
                groups.append({"id": bid, "name": bucket_names.get(bid, bid), "window": w,
                               "from": before[w], "to": now[w]})
    turned_in, turned_out = [], []
    for iid, now in last["_signals"].items():
        before = (prev["_signals"].get(iid) or {}).get("week")
        if before is None or before == now["week"]:
            continue
        entry = {"id": iid, "name": names.get(iid, iid), "from": before, "to": now["week"]}
        if now["week"] == "inflow":
            turned_in.append(entry)
        elif now["week"] == "outflow":
            turned_out.append(entry)
    key = lambda e: e["name"].lower()  # noqa: E731
    return {"since": prev["session"], "tone": tone, "groups": groups,
            "week_turned_inflow": sorted(turned_in, key=key),
            "week_turned_outflow": sorted(turned_out, key=key)}


def _streaks(sessions: list[dict], bucket_names: dict) -> list[dict]:
    last = sessions[-1]
    out = []
    for bid, now in last["buckets"].items():
        verdict = now["week"]
        if verdict in ("not_applicable", "not_enough_data"):
            continue
        run = 0
        for s in reversed(sessions):
            if (s["buckets"].get(bid) or {}).get("week") != verdict:
                break
            run += 1
        out.append({"id": bid, "name": bucket_names.get(bid, bid), "verdict": verdict,
                    "sessions": run})
    return sorted(out, key=lambda e: (-e["sessions"], e["name"]))


def _persistent(sessions: list[dict], names: dict) -> dict:
    window = sessions[-PERSIST_SESSIONS:]
    result = {"look_back_sessions": len(window), "at_least": PERSIST_AT_LEAST,
              "inflow": [], "outflow": []}
    if len(window) < PERSIST_SESSIONS:
        return result
    for iid in sessions[-1]["_signals"]:
        seen = [(s["_signals"].get(iid) or {}).get("week") for s in window]
        for kind in ("inflow", "outflow"):
            count = sum(1 for x in seen if x == kind)
            if count >= PERSIST_AT_LEAST:
                result[kind].append({"id": iid, "name": names.get(iid, iid), "sessions": count})
    for kind in ("inflow", "outflow"):
        result[kind].sort(key=lambda e: (-e["sessions"], e["name"].lower()))
    return result


def build(daily_dir: Path, keep: int = KEEP_SESSIONS) -> dict | None:
    """The digest, or None when fewer than two sessions are available."""
    sessions = load_sessions(daily_dir)
    if len(sessions) < 2:
        return None
    last, prev = sessions[-1], sessions[-2]
    names, bucket_names = dict(last["_names"]), dict(last["_bucket_names"])
    shown = sessions[-keep:]
    order = list(last["buckets"])
    return {
        "schema": SCHEMA,
        "latest_session": last["session"],
        "notice": NOTICE,
        "buckets": [{"id": b, "name": bucket_names.get(b, b)} for b in order],
        "sessions": [{"session": s["session"], "run_day": s["run_day"], "tone": s["tone"],
                      "buckets": {b: s["buckets"][b] for b in order if b in s["buckets"]}}
                     for s in shown],
        "changes": _changes(prev, last, names, bucket_names),
        "streaks": _streaks(sessions, bucket_names),
        "persistent": _persistent(sessions, names),
    }


def write(daily_dir: Path, targets: list[Path]) -> bool:
    """Write the digest to every target. Returns False (and writes nothing) if too little data."""
    digest = build(daily_dir)
    if digest is None:
        return False
    text = json.dumps(digest, indent=1, ensure_ascii=False, sort_keys=False) + "\n"
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return True
