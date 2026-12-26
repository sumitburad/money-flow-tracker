"""Foreign investors' monthly net buying of Indian shares, picked up from news stories by itself.

Nothing is read from NSDL (its terms do not allow it). News outlets report the depositories' total
every week or so, and this module reads the total out of those stories with fixed rules, no AI.

A number in a story can easily be the wrong one, so a number counts only when its own few words say:
  - it is about shares ("equities", "shares", "stock market"), not debt, bonds or all markets together;
  - it is the net total, not a part of it ("through stock exchanges", "primary market"), and covers a
    month, not a week, a day or a year;
  - which way the money went, and in which month.
A total is called final only in a story published after the month ended and not worded "so far". Before
that it is "month so far", up to the last weekday before the story. "Over 1.56 lakh crore" is a rounded
figure: it is a cross-check, and is shown (as "about") only when no exact figure exists.

When stories disagree, nothing is overwritten: the figure already held stays and the page says so.
Only the number, the date, the outlet's name and the link are kept, never the story's text.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backend.market_news import default_feed_http, explain_feed_error, publisher_for, read_feed, strip_markup

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "data" / "macro" / "foreign_flows.json"
IST = timezone(timedelta(hours=5, minutes=30))
BIGGEST = 400000            # crore in one month; anything larger is a misreading
SAME = 0.02                 # two stories within 2% tell the same total (typing slips, late trades)
ROUGH = 0.2                 # a rounded figure ("over 30,000") may sit this far from the exact one
SETTLED_DAYS = 2            # the depositories' total for a month's last trading day comes a day later
KEEP_MONTHS = 24
SHOWN = 5                   # months the page draws (POINTS in backend/macro_trends.py)
SETTINGS = {"timeout_seconds": [8, 25]}

MONTHS = ("january february march april may june july august september october november december").split()
_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
AMOUNT = re.compile(
    r"(?P<about>\b(?:over|nearly|around|about|almost|more than|close to|roughly|at least)\s+)?(?:₹|\bRs\.?|\bINR)?\s*"
    r"(?P<n>\d[\d,]*(?:\.\d+)?)(?P<th>\s+thousand(?:\s+and)?(?:\s+(?P<rest>\d{1,3}))?)?\s*-?(?P<lakh>\s*lakh[\s-]+)?\s*(?:crores?|cr)\b", re.I)
FOREIGN = re.compile(r"\bFPIs?\b|\bFIIs?\b|\bforeign (?:portfolio |institutional )?(?:investors?|funds)\b", re.I)
SHARES = r"equit(?:y|ies)|shares|stocks?(?! exchange)"
OTHER = (r"debt|bonds?|capital markets?|indian markets|all segments|accessible route|retention route|general (?:limit|route|rout)"
         r"|\b(?-i:FAR|VRR)\b|primary market|stock exchanges?|exchanges|mutual fund|hybrid|IPOs?")
_AND = r"(?:\s+markets?)?\s*(?:and|&|plus|,|/)\s*(?:the\s+)?"
# "54,727 crore in equity and debt" is one number for both, so it is not the share total.
BOTH = re.compile(r"\b(?:%s)%s(?:debt|bonds?)\b|\b(?:debt|bonds?)%s(?:%s)\b" % (SHARES, _AND, _AND, SHARES), re.I)
KIND = re.compile(r"(?P<shares>%s)|(?P<other>%s)" % (SHARES, OTHER), re.I)
IN = (r"invest(?:ed|ing|s|ments?)?|infus\w+|pump\w*|pour\w*|inject\w*|bought|buy(?:ing|s|ers?)?|bring(?:ing|s)?|brought|purchas\w+|inflows?|put in|added")
OUT = (r"withdr\w+|pull(?:ed|ing|s)?\b(?:\s+out)?|offload\w*|sold|sell(?:ing|s|ers?)?|sell-?off|outflows?|took out|dump\w*|"
       r"outgo|exit\w*")
WAY = re.compile(r"\b(?:(?P<inn>%s)|(?P<out>%s))\b" % (IN, OUT), re.I)
# Words that make a number something other than a month's net total.
NOT_A_MONTH = re.compile(
    r"\b(?:last week|this week|(?:in|of) a (?:single )?week|week's|single[- ](?:week|session|day)|(?:for|during) the week|between|"
    r"in (?:a|one) (?:day|session)|today|yesterday|exchange data|provisional\w*|on \d{1,2}(?:st|nd|rd|th)? %s|on %s \d{1,2}|"
    r"on (?:mon|tues|wednes|thurs|fri)day|(?:mon|tues|wednes|thurs|fri)day's|this year|so far (?:this|in the) year|"
    r"calendar year|financial year|fiscal|fy ?\d+|cy ?\d+|cumulative|since|domestic institution\w*|DIIs?|sectors?)\b" % (_MONTH, _MONTH), re.I)
WHEN = re.compile(r"\b(?P<name>%s)\b(?!\s+\d{4}\b(?<!\d))|\b(?P<last>last month)\b|\b(?P<this>this month|the month so far)\b"
                  % _MONTH, re.I)
SO_FAR = re.compile(r"\bso far\b|\btill (?:now|date)\b|\bfirst (?:\w+ )?(?:week|half|trading|few)\b|\bup to\b|\bso-far\b", re.I)


def _amount(match):
    """(crore, exact). '43 thousand 419 crore' -> 43419; 'over 1.56 lakh crore' -> 156000, not exact."""
    number = match.group("n").replace(",", "")
    value = float(number)
    if match.group("th"):
        value = value * 1000 + int(match.group("rest") or 0)
    if match.group("lakh"):
        value *= 100000
    exact = not (match.group("about") or match.group("lakh") or ("." in number and value < 1000)
                 or (match.group("th") and not match.group("rest")))
    return round(value), exact


def _sentences(text):
    text = re.sub(r"\s+", " ", html.unescape(strip_markup(text))).replace("’", "'")
    text = re.sub(r"(\d),\s+(\d{2,3})(?=\s*(?:crore|cr|lakh)\b)", r"\1,\2", text)       # "30, 374 crore"
    text = re.sub(r"\b(Rs|Cr|No|Mr|Ms|Dr)\.\s", r"\1 ", text)
    return [s for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z₹\"'])", text) if s]


def _month_of(match, seen_day):
    """(year, month) a story means: a bare month name is its most recent one."""
    if match.group("this"):
        return seen_day.year, seen_day.month
    if match.group("last"):
        before = seen_day.replace(day=1) - timedelta(days=1)
        return before.year, before.month
    month = MONTHS.index(match.group("name").lower()) + 1
    return (seen_day.year if month <= seen_day.month else seen_day.year - 1), month


def _only_month(sentence):
    """The month named in a sentence that names just one ("... and sold bonds in December so far")."""
    named = list(WHEN.finditer(sentence))
    return named[0] if len({m.group(0).lower() for m in named}) == 1 else None


def _joint_totals(sentences):
    """Numbers a story gives for shares and debt together. None of them may stand for shares alone,
    even where the same story's headline says "stock markets"."""
    joint = set()
    for sentence in sentences:
        amounts = list(AMOUNT.finditer(sentence))
        for index, match in enumerate(amounts):
            own = sentence[match.end():amounts[index + 1].start() if index + 1 < len(amounts) else len(sentence)]
            if BOTH.search(own) or re.search(r"\bcapital markets?\b", own, re.I):
                joint.add(_amount(match)[0])
    return joint


def read_sentence(sentence, seen_day, about_shares):
    """[((year, month), signed crore, exact, so_far)] for every monthly share total in one sentence."""
    found, amounts = [], list(AMOUNT.finditer(sentence))
    for index, match in enumerate(amounts):
        before = sentence[amounts[index - 1].end() if index else 0:match.start()]
        after = sentence[match.end():amounts[index + 1].start() if index + 1 < len(amounts) else len(sentence)]
        # The words right after a number belong to it up to the next verb of money moving.
        turn = WAY.search(after)
        own = after[:turn.start()] if turn and index + 1 < len(amounts) else after
        kinds_after = list(KIND.finditer(own))
        kinds_before = list(KIND.finditer(before)) or list(KIND.finditer(sentence[:match.start()]))
        kind = kinds_after[0] if kinds_after else kinds_before[-1] if kinds_before else None
        if kind.group("other") if kind else not about_shares:
            continue
        # "Out of the total outflows, X was withdrawn through ..." names a part wherever it stands.
        if NOT_A_MONTH.search(before) or NOT_A_MONTH.search(own) or re.search(r"\bof the total\b", before, re.I):
            continue
        ways = list(WAY.finditer(sentence[:match.start()])) or list(WAY.finditer(after))[:1]
        if not ways:
            continue
        # A month named after the number wins; a list ("X in March, Y in February") pairs that way.
        when = (WHEN.search(own) or next(iter(reversed(list(WHEN.finditer(sentence[:match.start()])))), None)
                or _only_month(sentence))
        if not when:
            continue
        value, exact = _amount(match)
        if not 0 < value <= BIGGEST:
            continue
        month = _month_of(when, seen_day)
        so_far = bool(SO_FAR.search(before + own) or SO_FAR.search(sentence[when.start():when.end() + 9])
                      or SO_FAR.search(sentence[max(0, when.start() - 11):when.start()]))
        found.append((month, value if ways[-1].group("inn") else -value, exact, so_far))
    return found


def read_story(story):
    """What one story says: {(year, month): {"value", "exact", "final"}}. When its own numbers for a
    month differ, the headline's is taken if it is exact, otherwise that month is left out."""
    seen_day = story["seen"].astimezone(IST).date()
    title, body = story["title"], story.get("body") or ""
    if not FOREIGN.search(title + " " + body[:600]):
        return {}
    about_shares = bool(re.search(SHARES, title + " " + body[:400], re.I)) and not re.search(OTHER, title, re.I)
    says, joint = {}, _joint_totals(_sentences(title) + _sentences(body))
    for where, text in (("title", title), ("body", body)):
        for sentence in _sentences(text):
            for month, value, exact, so_far in read_sentence(sentence, seen_day, about_shares and where == "body"):
                if abs(value) not in joint:
                    says.setdefault(month, []).append((where, value, exact, so_far))
    result = {}
    for month, rows in says.items():
        exact = [r for r in rows if r[2]]
        rows_used = exact or rows
        values = {r[1] for r in rows_used}
        if not _alike(values):
            values = {r[1] for r in rows_used if r[0] == "title" and r[2]}
            if len(values) != 1:
                continue
        ended = month != (seen_day.year, seen_day.month)
        if ended and (any(r[3] for r in rows_used) or seen_day < _settled(*month)):
            continue                       # an old "so far", or too early to hold the month's last day
        result[month] = {"value": rows_used[-1][1] if len(values) > 1 else next(iter(values)),
                         "exact": bool(exact), "final": ended}
    return result


def _month_end(year, month):
    return (date(year, month, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _settled(year, month):
    day = _month_end(year, month)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day + timedelta(days=SETTLED_DAYS)


def _alike(values, share=SAME):
    values = list(values)
    if not values:
        return False
    return max(values) - min(values) <= max(share * max(abs(v) for v in values), 1)


def _last_weekday_before(day):
    day -= timedelta(days=1)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def _entry(month, value, story, *, to=None, rounded=False, stories=1):
    seen = story["seen"].astimezone(IST).date()
    entry = {"month": "%d-%02d" % month, "value": value, "outlet": story["outlet"], "reported_on": seen.isoformat(),
             "url": story["url"], "stories": stories, "picked_up": "by itself"}
    if to:
        entry["to"] = to.isoformat()
    if rounded:
        entry["rounded"] = True
    return entry


def _final(entry):
    return bool(entry) and not entry.get("to")


def decide(stories, held):
    """Merge what the stories say into the months already held. Returns (months, notes).

    ``held`` and the result are {"2026-11": entry}. A note is a plain sentence for the page."""
    says, months, notes = {}, dict(held), []
    for story in sorted(stories, key=lambda s: s["seen"]):
        for month, reading in read_story(story).items():
            says.setdefault(month, []).append((story, reading))
    for month in sorted(says):
        key, rows = "%d-%02d" % month, says[month]
        name = date(month[0], month[1], 1).strftime("%b %Y")
        have = months.get(key)
        final = [(s, r) for s, r in rows if r["final"]]
        exact = [(s, r) for s, r in final if r["exact"]]
        rough = [r["value"] for _, r in final if not r["exact"]]
        if exact:
            # The total most stories give wins; between equals, the newest.
            def backers(value):
                return {s["url"] for s, r in exact if r["value"] == value}
            story, reading = max(enumerate(exact), key=lambda n: (len(backers(n[1][1]["value"])), n[0]))[1]
            same = {s["url"] for s, r in exact if _alike((r["value"], reading["value"]))}
            disagree = {s["url"] for s, r in exact} - same
            clash = (len(disagree) >= len(same) or any(not _alike((v, reading["value"]), ROUGH) for v in rough)
                     or (_final(have) and not have.get("rounded")
                         and len({s["outlet"] for s, r in exact if s["url"] in same}) < 2
                         and not _alike((have["value"], reading["value"]))))
            if clash:
                notes.append((key, "News stories do not agree on the total for %s, so %s." % (
                    name, "the figure already here stays" if have else "none is shown")))
            elif not (_final(have) and not have.get("rounded") and _alike((have["value"], reading["value"]))):
                months[key] = _entry(month, reading["value"], story, stories=len(same))
        elif rough and not _final(have):
            if _alike(rough, ROUGH):
                story = final[-1][0]
                months[key] = _entry(month, rough[-1], story, rounded=True, stories=len(final))
        elif not final and not _final(have):
            story, reading = next(((s, r) for s, r in reversed(rows) if r["exact"]), (None, None))
            if story:
                to = _last_weekday_before(story["seen"].astimezone(IST).date())
                rivals = [r["value"] for s, r in rows if r["exact"]
                          and _last_weekday_before(s["seen"].astimezone(IST).date()) == to]
                if not _alike(rivals):
                    notes.append((key, "News stories do not agree on the total for %s so far, so the newest was "
                                       "not used." % name))
                    continue
                if to.month == month[1] and (not have or to.isoformat() > have["to"]):
                    months[key] = _entry(month, reading["value"], story, to=to)
    months = dict(sorted(months.items())[-KEEP_MONTHS:])
    oldest_shown = min(list(months)[-SHOWN:], default="")
    return months, [text for key, text in notes if key >= oldest_shown]     # no notes on bars the page has dropped


def fetch(cfg, http=None):
    """(stories, report) from the listed feeds. One that fails is noted and the others still count."""
    http = http or default_feed_http()
    stories, report = {}, []
    for spec in cfg["feeds"]:
        row = {"id": spec["id"], "status": "ok", "stories": 0}
        try:
            for entry in read_feed(http, spec, SETTINGS, with_text=True):
                outlet = publisher_for(entry["link"], [{"domain": spec["domain"], "name": spec["name"]}])
                if outlet and entry["seen"] and FOREIGN.search(entry["title"] + " " + entry.get("body", "")[:600]):
                    stories[entry["link"]] = {"title": strip_markup(entry["title"]), "body": entry.get("body", ""),
                                              "seen": entry["seen"], "url": entry["link"], "outlet": outlet}
                    row["stories"] += 1
        except Exception as exc:
            row.update(status="failed", error=explain_feed_error(exc, SETTINGS, http))
        report.append(row)
    return list(stories.values()), report


def gaps(months, today):
    """Plain notes on months that are over but have no full total, so a reader is not misled."""
    notes = []
    for entry in months:
        year, month = (int(x) for x in entry["month"].split("-"))
        if entry.get("to") and today > _month_end(year, month) + timedelta(days=9):
            to = date.fromisoformat(entry["to"])
            notes.append("%s is counted only up to %d %s, because no story with its full total has been found." % (
                date(year, month, 1).strftime("%b %Y"), to.day, to.strftime("%b")))
    have = [int(e["month"][:4]) * 12 + int(e["month"][5:]) - 1 for e in months]
    for missing in sorted(set(range(have[0], have[-1])) - set(have)) if have else []:
        notes.append("No total has been found for %s, so it is left out." % (
            date(missing // 12, missing % 12 + 1, 1).strftime("%b %Y")))
    return notes


def load_store(path=None):
    try:
        rows = json.loads(Path(path or STORE).read_text(encoding="utf-8"))["months"]
        return {str(r["month"]): r for r in rows if isinstance(r["value"], (int, float))}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def starting_months(cfg_months):
    """The months typed into config/macro_trends.yaml, in the shape kept here."""
    held = {}
    for m in cfg_months:
        entry = {"month": str(m["month"]), "value": m["value"], "outlet": m["outlet"],
                 "reported_on": m["reported_on"].isoformat(), "url": m["url"], "stories": 1, "picked_up": "by hand"}
        if m.get("to"):
            entry["to"] = m["to"].isoformat()
        held[entry["month"]] = entry
    return held


def held_months(cfg, store=None):
    """{"2026-11": entry}, oldest first: what is already known before any feed is read."""
    kept = load_store(store)
    held = starting_months(cfg["months"])
    for key, entry in kept.items():        # a stored month wins, unless a typed one is final and it is not
        if not (_final(held.get(key)) and not _final(entry)):
            held[key] = entry
    return dict(sorted(held.items()))


def update(cfg, now, *, http=None, store=None):
    """(months oldest first, notes, health). Reads the feeds, checks, and writes the store if it changed."""
    path = Path(store or STORE)
    held = held_months(cfg, path)
    stories, report = fetch(cfg["news"], http)
    stories = [s for s in stories if s["seen"] <= now + timedelta(hours=1)]
    months, notes = decide(stories, held)
    if months != load_store(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"about": "Net buying of Indian shares by foreign portfolio investors, crore rupees, "
                                             "as reported by the outlets named. See backend/flow_news.py.",
                                    "months": list(months.values())}, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    health = {"feeds": report, "stories": len(stories), "notes": notes,
              "latest": max(months) if months else None}
    return list(months.values()), notes, health
