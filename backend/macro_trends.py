"""The "Big trends" section: the Fed's rate, the rupee and foreign investors' flows.

Each trend has its last few real points, a published forecast where one exists (always kept apart
from the real points, with who made it and when), and what such a trend has TENDED to mean for each
kind of asset. The points and forecasts come from official history files and config/macro_trends.yaml.
The direction of each trend and the tendencies are set by fixed rules, never by an AI.

An AI then explains them in plain words. It gets the directions and the tendencies in words, is
told to use nothing else, and its answer is used only when it has no figures, no advice, no
prediction, and speaks of each asset as a tendency. Otherwise the rule-written text is shown and
labelled so.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

from backend.exec_summary import _check_text, _words, ask_ai

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "macro_trends.yaml"
HISTORY = ROOT / "data" / "history" / "v1" / "fred"
POINTS = 5
TREND_IDS = ("fed_rate", "rupee", "foreign_flows")
EFFECTS = ("helps", "weighs", "none")
DIRECTIONS = {"fed_rate": ("rising", "falling", "steady"),
              "rupee": ("stronger", "weaker", "steady"),
              "foreign_flows": ("inflow", "outflow", "steady")}
RUPEE_FLAT_PCT = 1.0        # a smaller change over the points shown is called steady
FED_STEADY_DAYS = 200       # no change for this long is called steady
MAX_ACTUAL_AGE_DAYS = {"fed_rate": 12, "rupee": 21, "foreign_flows": 50}
NOTICE = ("Forecasts are other people's views, shown with their name and date. The notes on assets "
          "describe how each kind of asset has tended to behave in the past. They are for learning, "
          "are not a prediction and are not investment advice.")
LIMITS = {"headline": 25, "story": 110}            # words
TREND_WORDS, ASSET_WORDS, WATCH_ITEMS, WATCH_WORDS = 50, 38, 3, 25
FIELDS = {"headline", "story", "trends", "assets", "watch"}
HEDGE = re.compile(r"\b(tend(?:s|ed)?|often|usually|typically|historically|generally|can|may|"
                   r"in the past|has (?:sometimes|mostly)|have (?:sometimes|mostly))\b", re.I)
# Advice words are already refused by the shared check; these are the softer ways of saying it.
PUSH = re.compile(r"\b(opportunit\w*|attractive|cheap|undervalued|overvalued|bargain|time to|consider|"
                  r"avoid|hold on|book profits?|accumulate|exit|enter|stay invested|safe bet|you)\b", re.I)


def load_config(path=None):
    return yaml.safe_load(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))


def _iso(value, where):
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(where + " must be a date")
    return value


def _number(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(where + " must be a number")
    return value


def read_series(sid, folder=None):
    """[(date, value)] from an official history file, oldest first."""
    rows = []
    with open(Path(folder or HISTORY) / (sid + ".csv"), encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            value = float(row["value"])
            if math.isfinite(value):
                rows.append((date.fromisoformat(row["observation_date"]), value))
    if not rows:
        raise ValueError(sid + " has no observations")
    return sorted(rows)


def _month(day):
    return day.strftime("%b %Y")


def fed_points(rows):
    """The last few settings of the Fed's target range, read from the daily effective rate.

    The Fed sets a range a quarter point wide and the effective rate trades inside it, so the
    range is the quarter-point band around that rate. A new setting starts when the band changes
    and stays changed for three days, so one odd day is not taken for a decision."""
    bands = [(day, math.floor(round(value, 2) * 4 + 1e-9) / 4) for day, value in rows]
    changes = [bands[0]]
    for index, (day, low) in enumerate(bands):
        held = [b[1] for b in bands[index:index + 3]]
        if low != changes[-1][1] and held == [low] * 3:
            changes.append((day, low))
    return [{"date": day.isoformat(), "label": _month(day), "value": round(low + 0.125, 3),
             "low": low, "high": low + 0.25} for day, low in changes[-POINTS:]]


def rupee_points(rows):
    """The last reading of each of the previous full months, then the newest reading."""
    last_of = {}
    for day, value in rows:
        last_of[(day.year, day.month)] = (day, value)
    chosen = [last_of[key] for key in sorted(last_of)][-POINTS:]
    points = [{"date": day.isoformat(), "label": _month(day), "value": round(value, 2)}
              for day, value in chosen]
    points[-1]["label"] = "%d %s" % (chosen[-1][0].day, chosen[-1][0].strftime("%b %Y"))
    return points


def flow_points(months):
    points = []
    for entry in months[-POINTS:]:
        year, month = (int(part) for part in str(entry["month"]).split("-"))
        first = date(year, month, 1)
        end = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        to = entry.get("to")
        point = {"date": (_iso(to, "month end") if to else end).isoformat(), "label": _month(first),
                 "value": _number(entry["value"], "monthly flow"),
                 "reported_by": str(entry["reported_by"]), "url": str(entry["url"])}
        if to and to < end:
            point["part_month"] = True
        points.append(point)
    return points


def direction_of(trend, points, as_of):
    first, last = points[0]["value"], points[-1]["value"]
    if trend == "fed_rate":
        if (as_of - date.fromisoformat(points[-1]["date"])).days > FED_STEADY_DAYS:
            return "steady"
        before = points[-2]["value"]
        return "rising" if last > before else "falling" if last < before else "steady"
    if trend == "rupee":
        change = (last / first - 1) * 100
        return "steady" if abs(change) < RUPEE_FLAT_PCT else "weaker" if change > 0 else "stronger"
    return "inflow" if last > 0 else "outflow" if last < 0 else "steady"


def _forecast(block, trend, today, last):
    """The published forecast, without points that are already in the past, and where it points."""
    points = []
    for p in block["points"]:
        when = _iso(p["date"], "forecast date")
        value, low, high = (_number(p[k], "forecast") for k in ("value", "low", "high"))
        if not low <= value <= high:
            raise ValueError("forecast outside its own range")
        if when >= today:
            points.append({"date": when.isoformat(), "label": str(p["label"]),
                           "value": value, "low": low, "high": high})
    if not points:
        return {"available": False, "reason": "The last forecast we hold (%s) covers dates that have passed. "
                                              "A newer one has not been added yet." % block["source"]}
    furthest, nearest = points[-1]["value"], points[0]["value"]
    margin = 0.1 if trend == "fed_rate" else last * RUPEE_FLAT_PCT / 100
    word = lambda v: "higher" if v > last + margin else "lower" if v < last - margin else "about the same"  # noqa: E731
    return {"available": True, "kind": block["kind"], "who": block["who"], "detail": block["detail"],
            "published": _iso(block["published"], "published").isoformat(),
            "newer_due": today > _iso(block["check_by"], "check_by"),
            "source": block["source"], "url": block["url"], "points": points,
            "next": word(nearest), "later": word(furthest)}


def _when(point):
    day = date.fromisoformat(point["date"])
    return "the end of " + (str(day.year) if day.month == 12 and point["label"].endswith(str(day.year))
                            else _month(day))


def _reading(trend, direction, points, forecast):
    """One plain, rule-written paragraph per trend (figures allowed: they come from the data)."""
    first, last = points[0], points[-1]
    if trend == "fed_rate":
        text = "The US central bank's main rate is %.2f%% to %.2f%%. " % (last["low"], last["high"])
        text += {"rising": "Its last move was up, in %s." % last["label"],
                 "falling": "Its last move was down, in %s." % last["label"],
                 "steady": "It has not moved since %s." % last["label"]}[direction]
        if forecast["available"]:
            p = forecast["points"]
            text += " Its policymakers' middle projection is %.1f%% for %s" % (
                p[0]["value"], _when(p[0]))
            text += " and %.1f%% for %s." % (p[-1]["value"], _when(p[-1])) if len(p) > 1 else "."
        return text
    if trend == "rupee":
        text = "One dollar costs ₹%.2f, against ₹%.2f at the end of %s. " % (
            last["value"], first["value"], first["label"])
        text += {"stronger": "The rupee has become stronger, so a dollar costs fewer rupees.",
                 "weaker": "The rupee has become weaker, so a dollar costs more rupees.",
                 "steady": "The rupee has barely moved over this stretch."}[direction]
        if forecast["available"]:
            p = forecast["points"][-1]
            text += " Forecasters' middle view is ₹%.1f for %s, with answers from ₹%.1f to ₹%.1f." % (
                p["value"], _when(p), p["low"], p["high"])
        return text
    word = lambda p: ("bought ₹%s crore more Indian shares than they sold" if p["value"] >= 0 else  # noqa: E731
                      "sold ₹%s crore more Indian shares than they bought") % rupees(abs(p["value"]))
    part = " (up to %d %s)" % (date.fromisoformat(last["date"]).day, last["label"]) if last.get("part_month") else ""
    text = "Foreign investors %s in %s%s." % (word(last), last["label"], part)
    if len(points) > 1:
        text += " In %s they %s." % (points[-2]["label"], word(points[-2]))
    return text


def rupees(number):
    """12345678 -> 1,23,45,678 (Indian grouping)."""
    text = str(int(round(number)))
    head, tail = text[:-3], text[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*groups, tail])


TITLES = {"fed_rate": ("US Federal Reserve rate", "percent",
                       "The price of money in the world's largest economy. Money everywhere reacts to it."),
          "rupee": ("Rupees for one US dollar", "inr_per_usd",
                    "A line going up means a weaker rupee: each dollar costs more."),
          "foreign_flows": ("Foreign investors in Indian shares", "inr_crore",
                            "Bars above the line are net buying in a month. Bars below are net selling.")}


def build_trends(cfg, today, folder=None):
    """(trends, problems). A trend that cannot be built is left out and named in ``problems``."""
    trends, problems = [], []
    official = {"fed_rate": ("DFF", fed_points, "US Federal Reserve daily effective rate, via FRED"),
                "rupee": ("DEXINUS", rupee_points, "US Federal Reserve H.10 reference rate, via FRED")}
    for trend in TREND_IDS:
        try:
            block = cfg[trend]
            if trend in official:
                sid, make, source = official[trend]
                rows = read_series(sid, folder)
                points, as_of = make(rows), rows[-1][0]
                actual = {"source": source, "url": "https://fred.stlouisfed.org/series/" + sid, "kind": "official"}
                forecast = _forecast(block["forecast"], trend, today, points[-1]["value"])
            else:
                points = flow_points(block["months"])
                as_of = date.fromisoformat(points[-1]["date"])
                actual = {"source": block["source"], "url": points[-1]["url"], "kind": "reported",
                          "detail": block["detail"],
                          "newer_due": today > _iso(block["check_by"], "check_by")}
                forecast = {"available": False, "reason": block["no_forecast"]}
            if len(points) < 2 or as_of > today:
                raise ValueError("too few points or a date in the future")
            title, unit, why = TITLES[trend]
            direction = direction_of(trend, points, as_of)
            trends.append({"id": trend, "title": title, "unit": unit, "why": why, "points": points,
                           "as_of": as_of.isoformat(), "direction": direction,
                           "stale": (today - as_of).days > MAX_ACTUAL_AGE_DAYS[trend],
                           "actual": actual, "forecast": forecast,
                           "reading": _reading(trend, direction, points, forecast)})
        except Exception as exc:
            problems.append("%s: %s" % (trend, type(exc).__name__))
    return trends, problems


def build_assets(cfg, trends):
    now = {t["id"]: t["direction"] for t in trends}
    assets = []
    for entry in cfg["assets"]:
        effects = {t: entry[t].get(direction, "none") for t, direction in now.items()}
        if any(e not in EFFECTS for e in effects.values()):
            raise ValueError("unknown effect")
        assets.append({"id": entry["id"], "name": entry["name"], "effects": effects,
                       "because": entry["because"]})
    return assets


# ------------------------------------------------------------- what the AI sees, and its checks

EFFECT_WORDS = {"helps": "has tended to support it", "weighs": "has tended to hold it back",
                "none": "no clear link"}
STATE_WORDS = {
    "rising": "the last move was up", "falling": "the last move was down", "steady": "little changed",
    "stronger": "the rupee has become stronger against the dollar",
    "weaker": "the rupee has become weaker against the dollar",
    "inflow": "foreign investors were net buyers of Indian shares in the latest month",
    "outflow": "foreign investors were net sellers of Indian shares in the latest month"}


def _path_words(trend):
    """How the shown points moved, in words, so the AI can tell the story without figures."""
    values = [p["value"] for p in trend["points"]]
    if trend["id"] == "foreign_flows":
        words = ["net buying" if v > 0 else "net selling" for v in values]
        big = max(range(len(values)), key=lambda i: abs(values[i]))
        words[big] += " (the largest of these months)"
    else:
        words = ["start"] + ["up" if b > a else "down" if b < a else "unchanged"
                             for a, b in zip(values, values[1:])]
    return [{"when": p["label"], "what": w} for p, w in zip(trend["points"], words)]


def _forecast_words(trend):
    forecast = trend["forecast"]
    if not forecast["available"]:
        return "no published consensus forecast"
    what = "the rate" if trend["id"] == "fed_rate" else "the number of rupees for one dollar"
    text = "%s see %s %s than now at the first date and %s at the last date shown" % (
        forecast["who"], what, forecast["next"], forecast["later"])
    text = text.replace("about the same than now", "about the same as now")
    if trend["id"] == "rupee":
        text += " (higher means a weaker rupee)"
    return text


def digest(trends, assets):
    return {"trends": [{"id": t["id"], "name": t["title"], "state": STATE_WORDS[t["direction"]],
                        "path": _path_words(t), "forecast": _forecast_words(t)} for t in trends],
            "assets": [{"id": a["id"], "name": a["name"],
                        "tendencies": {t: EFFECT_WORDS[e] for t, e in a["effects"].items()},
                        "background": a["because"]} for a in assets]}


def prompt(facts):
    system = (
        "You explain three big money trends to ordinary Indian investors on a public learning page. "
        "Write warm, clear, lively English with short sentences and no jargon; explain any term you "
        "need. Use ONLY the JSON facts. Say what has happened, what it means and how the published "
        "forecasts see it, naming who made them (they are other people's views and can be wrong). "
        "For each asset, explain how such an asset HAS TENDED to respond and why, using its "
        "tendencies and background; always use a word such as tends, often or usually, and mention "
        "it when two trends pull in opposite directions. Rules: write no digits, percentages or "
        "years in figures; no advice, no targets, no predictions of your own; never say buy, sell, "
        "should, must, will, you, avoid, consider, attractive or opportunity (say 'net buying' or "
        "'net selling' for flows); name no company, fund or stock. Return ONE JSON object with "
        "exactly these keys: headline (max 22 words), story (max 95 words: how the three trends fit "
        "together), trends (object with the keys of the trends given, each max 42 words: what it "
        "means), assets (object with the ids of the assets given, each max 32 words), watch (array "
        "of at most 3 strings, max 22 words each: what could change the picture).")
    return [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=True)}]


def check_answer(answer, facts):
    """Accept the AI's explanation only when it has exactly the expected shape and is clean."""
    if not isinstance(answer, dict) or set(answer) != FIELDS:
        raise ValueError("missing or extra field")

    def clean(text, label, limit):
        text = _check_text(text, ["S&P 500", "Nifty 50"], label)
        if re.search(r"\bwill\b", text, re.I):
            raise ValueError(label + " makes a prediction")
        found = PUSH.search(text)
        if found:
            raise ValueError("%s sounds like advice (%s)" % (label, found.group(0).lower()))
        if _words(text) > limit:
            raise ValueError(label + " is too long")
        return text

    result = {key: clean(answer[key], key, limit) for key, limit in LIMITS.items()}
    for key, limit in (("trends", TREND_WORDS), ("assets", ASSET_WORDS)):
        ids = [row["id"] for row in facts[key]]
        if not isinstance(answer[key], dict) or set(answer[key]) != set(ids):
            raise ValueError(key + " must cover each one given")
        result[key] = {i: clean(answer[key][i], i, limit) for i in ids}
    for i, text in result["assets"].items():
        if not HEDGE.search(text):
            raise ValueError(i + " is not worded as a tendency")
    watch = answer["watch"]
    if not isinstance(watch, list) or len(watch) > WATCH_ITEMS:
        raise ValueError("watch must be a short list")
    result["watch"] = [clean(w, "watch", WATCH_WORDS) for w in watch]
    return result


MEANINGS = {
    "rising": "Borrowing in dollars is getting dearer. Money tends to look for safety in the US, and riskier markets often feel it.",
    "falling": "Borrowing in dollars is getting cheaper. That often sends money looking for growth in markets such as India.",
    "stronger": "A dollar buys fewer rupees. Imports such as oil tend to get cheaper, while exporters often earn less in rupees.",
    "weaker": "A dollar buys more rupees. Imports such as oil tend to get dearer, while exporters often earn more in rupees.",
    "inflow": "More foreign money came into Indian shares than left. That tends to support large companies and the rupee.",
    "outflow": "More foreign money left Indian shares than came in. That tends to press on large companies and the rupee."}
STEADY_MEANINGS = {
    "fed_rate": "The price of borrowing dollars is not changing, which markets often find easier to plan around.",
    "rupee": "A steady rupee tends to make costs and earnings easier to plan, for companies and for foreign investors.",
    "foreign_flows": "Foreign buying and selling were about even, so they were probably not what moved the market."}


def rules_text(trends, assets):
    """The plain text used when no AI answer passes. Same facts, fixed sentences."""
    by_id = {t["id"]: t for t in trends}
    short = {"rising": "US rates are rising", "falling": "US rates are falling",
             "steady": "is steady", "stronger": "the rupee has firmed", "weaker": "the rupee has slipped",
             "inflow": "foreign money is coming into Indian shares",
             "outflow": "foreign money is leaving Indian shares"}
    parts = [short[t["direction"]] if t["direction"] != "steady" else
             {"fed_rate": "US rates are steady", "rupee": "the rupee is steady",
              "foreign_flows": "foreign flows are flat"}[t["id"]] for t in trends]
    headline = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    headline = headline[0].upper() + headline[1:] + "."
    story = "These three trends feed each other. Higher US rates tend to draw money to the dollar, " \
            "which often weakens the rupee and slows foreign buying in India. When foreign money comes in, " \
            "it has to be changed into rupees, which tends to support the rupee."
    pulls = [t["id"] for t in trends if t["direction"] in ("rising", "weaker", "outflow")]
    if pulls and len(pulls) < len(trends):
        story += " Just now they do not all point the same way."
    watch = []
    if "fed_rate" in by_id:
        watch.append("The Fed's next rate decision and its new projections.")
    if "foreign_flows" in by_id:
        watch.append("Whether foreign net buying or selling keeps the same direction next month.")
    if "rupee" in by_id:
        watch.append("Oil prices, because dearer oil tends to weaken the rupee.")
    return {"headline": headline, "story": story, "trends": {t["id"]: MEANINGS.get(t["direction"]) or STEADY_MEANINGS[t["id"]] for t in trends},
            "assets": {a["id"]: a["because"] for a in assets},
            "watch": watch}


def build_macro_trends(now, *, cfg=None, folder=None, http=requests, env=None, sleep=time.sleep, first=None):
    """(block for the feed or None, health). Never raises: this section is extra."""
    health = {"status": "not_available", "method": "rules_only", "providers_tried": [], "rejected_answers": 0,
              "reasons": [], "ai_configured": False, "empty_reply_retries": 0, "models_seen": [], "problems": []}
    try:
        cfg = cfg or load_config()
        today = now.astimezone(timezone(timedelta(hours=5, minutes=30))).date()
        trends, health["problems"] = build_trends(cfg, today, folder)
        if not trends:
            return None, health
        assets = build_assets(cfg, trends)
        facts = digest(trends, assets)
        text, method, provider, model = rules_text(trends, assets), "rules_only", None, None
        found = ask_ai(prompt(facts), lambda answer: check_answer(answer, facts),
                       env=os.environ if env is None else env, http=http, sleep=sleep, health=health, first=first)
        if found:
            text, provider, model, _asked = found
            method = "ai_validated"
        health.update(status="ok" if len(trends) == len(TREND_IDS) else "partial", method=method)
        health["reasons"], health["models_seen"] = health["reasons"][:6], health["models_seen"][:4]
        return {"schema": "macro-trends-1", "as_of": today.isoformat(), "generated_at_utc": now.isoformat(),
                "trends": trends, "assets": assets,
                "explanation": {**text, "method": method, "provider": provider, "model": model},
                "notice": NOTICE, "human_review_required": True}, health
    except Exception as exc:
        health["problems"].append(type(exc).__name__)
        return None, health
