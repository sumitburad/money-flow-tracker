"""Foreign investors' monthly totals read out of news stories: only the right number may get through.

Every sentence here was written for these tests, in the style such stories use."""
import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from backend import flow_news as fn
from backend import macro_trends as mt
from backend.feed_contract import validate_macro_trends

CFG = mt.load_config()["foreign_flows"]


def story(day, title, body="", url=None, outlet="Akashvani News"):
    seen = datetime.fromisoformat(day + "T10:00:00+00:00")
    return {"title": title, "body": body, "seen": seen, "outlet": outlet, "url": url or "https://newsonair.gov.in/%s-%d" % (day, len(title))}


def read(day, title, body=""):
    return {"%d-%02d" % m: (r["value"], "final" if r["final"] else "so far", "exact" if r["exact"] else "about")
            for m, r in fn.read_story(story(day, title, body)).items()}


@pytest.mark.parametrize("words, value, exact", [
    ("₹30,684 crore", 30684, True), ("Rs. 1,56,489 crore", 156489, True), ("Rs 708 cr", 708, True),
    ("43 thousand 419 crore rupees", 43419, True), ("Rs 22 thousand and 530 crore", 22530, True),
    ("₹1.56-lakh crore", 156000, False), ("over 30,000 crore", 30000, False), ("nearly ₹5 thousand crore", 5000, False)])
def test_amounts_are_read_the_way_indian_outlets_write_them(words, value, exact):
    assert fn._amount(fn.AMOUNT.search("FPIs bought " + words)) == (value, exact)


def test_a_full_month_counts_only_in_a_story_from_after_its_last_trading_day():
    title = "FPIs withdraw ₹35,861 crore from Indian equities in September"
    assert read("2026-10-04", title) == {"2026-09": (-35861, "final", "exact")}
    assert read("2026-10-01", title) == {}          # the 30th's trades are not in yet
    assert read("2026-09-20", title) == {"2026-09": (-35861, "so far", "exact")}   # whatever the headline omits
    assert read("2026-10-04", title + " so far") == {}


def test_a_month_so_far_is_dated_to_the_last_weekday_before_the_story():
    months, _ = fn.decide([story("2026-12-20", "FPIs invest ₹30,684 crore in Indian equities in December")], {})
    assert months["2026-12"]["value"] == 30684 and months["2026-12"]["to"] == "2026-12-18"


def test_debt_combined_weekly_and_yearly_numbers_are_refused():
    assert read("2026-12-13", "FPIs invest ₹9,100 crore in Indian debt market in December") == {}
    assert read("2026-12-13", "FPIs pour ₹31,000 crore into Indian capital markets in December") == {}
    assert read("2026-12-13", "FPIs infuse ₹3,300 crore into Indian equities last week") == {}
    assert read("2026-12-13", "FPIs infuse ₹3,300 crore into Indian equities in a week in December") == {}
    assert read("2026-12-13", "Foreign investors sold shares worth ₹2,41,000 crore this year till December") == {}
    assert read("2026-12-13", "Domestic institutional investors bought ₹50,000 crore of shares in December") == {}
    assert read("2026-12-13", "Exports of shares-backed products rose to ₹4,000 crore in December") == {}


def test_one_day_and_exchange_figures_are_refused():
    assert read("2026-12-17", "Shares rise", "FIIs bought equities worth ₹1,984 crore on December 16, exchange data show.") == {}
    assert read("2026-12-17", "Shares rise", "FPIs bought equities worth ₹1,984.41 crore on 16 December.") == {}


def test_a_number_for_shares_and_debt_together_is_never_taken_for_shares():
    assert read("2026-08-04", "FPIs invest ₹54,727 crore in equity & debt in July") == {}
    body = "FPIs put about 44,344 crore rupees in equity and debt so far this month."
    assert read("2026-07-19", "FPIs infuse ₹44,344 crore in stock markets this month so far", body) == {}
    body = "FPIs invested ₹32,364 crore in equity and ₹22,363 crore in debt in July."
    assert read("2026-08-04", "FPIs invest ₹54,727 crore in equity & debt in July", body) == {"2026-07": (32364, "final", "exact")}


def test_the_share_total_is_told_apart_from_debt_and_from_its_own_parts():
    body = ("Foreign portfolio investors bought equities worth ₹16,743 crore and withdrew ₹5,150 crore from the debt "
            "market in December so far. Of the total inflows, ₹11,000 crore of equities came through stock exchanges.")
    assert read("2026-12-13", "FPIs stay net buyers in December", body) == {"2026-12": (16743, "so far", "exact")}


def test_past_months_listed_in_one_sentence_each_keep_their_own_number_and_direction():
    body = ("FPIs had pulled out ₹34,843 crore in October and ₹35,861 crore in September from equities, "
            "after investing ₹29,631 crore in August.")
    assert read("2026-12-06", "FPIs return to Indian equities", body) == {
        "2026-10": (-34843, "final", "exact"), "2026-09": (-35861, "final", "exact"), "2026-08": (29631, "final", "exact")}


def test_a_month_name_means_the_latest_such_month():
    body = "FPIs sold Indian equities worth ₹22,611 crore in December."
    assert list(read("2026-01-11", "FPIs keep selling shares", body)) == ["2025-12"]


def test_one_story_that_contradicts_itself_gives_nothing():
    body = "FPIs invested ₹20,000 crore in equities in November. FPIs invested ₹31,000 crore in equities in November."
    assert read("2026-12-06", "Foreign investors return", body) == {}


HELD = {"2026-11": {"month": "2026-11", "value": 156489, "outlet": "A", "reported_on": "2026-12-24", "url": "https://a.in/x"}}
NOV = "FPIs invest ₹%s crore in Indian equities in November"


def test_a_held_figure_is_not_replaced_by_one_story_that_disagrees():
    months, notes = fn.decide([story("2026-12-06", NOV % "98,000")], HELD)
    assert months["2026-11"] == HELD["2026-11"] and "do not agree on the total for Nov 2026" in notes[0]
    assert "stays" in notes[0]


def test_only_two_outlets_that_agree_can_correct_a_held_figure():
    twice = [story("2026-12-06", NOV % "98,000"), story("2026-12-13", NOV % "98,010")]
    assert fn.decide(twice, HELD)[0] == HELD                             # one outlet repeating itself is not enough
    twice[1]["outlet"] = "B"
    months, notes = fn.decide(twice, HELD)
    assert months["2026-11"]["value"] == 98010 and months["2026-11"]["stories"] == 2 and not notes


def test_new_stories_that_disagree_show_nothing_and_say_so():
    months, notes = fn.decide([story("2026-12-06", NOV % "98,000"), story("2026-12-13", NOV % "1,56,489")], {})
    assert months == {} and "none is shown" in notes[0]


def test_a_rounded_total_checks_an_exact_one_and_stands_in_only_when_there_is_none():
    rough = story("2026-12-02", "FPIs bring over ₹1.56 lakh crore into Indian equities in November")
    assert fn.decide([rough], HELD) == (HELD, [])
    months, _ = fn.decide([rough], {})
    assert months["2026-11"]["rounded"] and months["2026-11"]["value"] == 156000
    months, _ = fn.decide([story("2026-12-06", NOV % "1,56,489")], months)
    assert months["2026-11"]["value"] == 156489 and "rounded" not in months["2026-11"]
    months, notes = fn.decide([rough, story("2026-12-06", NOV % "56,489")], {})
    assert months == {} and notes


def test_the_month_so_far_moves_on_and_then_gives_way_to_the_full_month():
    first = story("2026-12-13", "FPIs infuse ₹16,743 crore into Indian equities in December so far")
    second = story("2026-12-20", "FPIs invest ₹30,684 crore in Indian equities in December")
    months, _ = fn.decide([first, second], {})
    assert months["2026-12"]["to"] == "2026-12-18"
    assert fn.decide([first], months)[0] == months                      # an older story does not turn it back
    months, _ = fn.decide([story("2027-01-03", "FPIs invest ₹41,200 crore in Indian equities in December")], months)
    assert months["2026-12"]["value"] == 41200 and "to" not in months["2026-12"]
    rival = story("2026-12-20", "FPIs invest ₹12,000 crore in Indian shares in December", outlet="B")
    months, notes = fn.decide([second, rival], fn.decide([first], {})[0])
    assert months["2026-12"]["value"] == 16743 and "so far" in notes[0]


FEED = """<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<title>t</title>%s</channel></rss>"""


def item(title, day, link="https://www.newsonair.gov.in/a-story"):
    stamp = datetime.fromisoformat(day + "T10:00:00+00:00").strftime("%a, %d %b %Y %H:%M:%S +0000")
    return ("<item><title>%s</title><link>%s</link><pubDate>%s</pubDate>"
            "<content:encoded>SECRETWORD body</content:encoded></item>") % (title, link, stamp)


class Http:
    def __init__(self, xml=None):
        self.xml = xml

    def get(self, url, **kwargs):
        if "newsonair" not in url or self.xml is None:
            raise requests.ConnectionError("down")
        answer = requests.Response()
        answer.status_code, answer._content = 200, self.xml.encode()
        return answer


NOW = datetime(2027, 1, 4, 3, 0, tzinfo=timezone.utc)


def test_a_new_month_reaches_the_page_and_the_store_without_the_story_text(tmp_path):
    xml = FEED % (item("FPIs invest ₹41,200 crore in Indian equities in December", "2027-01-03")
                  + item("FPIs invest ₹99,999 crore in Indian equities in December", "2027-01-03", "https://evil.example/x"))
    store = tmp_path / "flows.json"
    months, notes, health = fn.update(CFG, NOW, http=Http(xml), store=store)
    assert months[-1]["month"] == "2026-12" and months[-1]["value"] == 41200 and "to" not in months[-1]
    assert [f["status"] for f in health["feeds"]] == ["ok", "failed", "failed"] and not notes
    saved = store.read_text(encoding="utf-8")
    assert "SECRETWORD" not in saved and "evil" not in saved and json.loads(saved)["months"] == months
    trends, problems = mt.build_trends(mt.load_config(), NOW.date(), tmp_path, (months, notes))
    point = next(t for t in trends if t["id"] == "foreign_flows")["points"][-1]
    assert point["reported_by"] == "Akashvani News, 3 Jan 2027" and point["url"].startswith("https://www.newsonair.gov.in/")


def test_when_nothing_can_be_read_the_last_figures_stay_and_the_page_says_they_are_old(tmp_path):
    now = NOW + timedelta(days=10)
    months, notes, health = fn.update(CFG, now, http=Http(), store=tmp_path / "flows.json")
    assert [m["value"] for m in months] == [m["value"] for m in CFG["months"]]
    assert all(f["status"] == "failed" for f in health["feeds"])
    trends, _ = mt.build_trends(mt.load_config(), now.date(), tmp_path, (months, notes))
    actual = trends[-1]["actual"]
    assert actual["newer_due"] and "counted only up to 18 Dec" in actual["notes"][0]


def test_a_quarrel_over_a_month_the_page_no_longer_draws_is_not_mentioned():
    assert fn.SHOWN == mt.POINTS
    held = {k: {**HELD["2026-11"], "month": k} for k in ("2026-06", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12")}
    _, notes = fn.decide([story("2026-12-20", "FPIs sold ₹9,000 crore of Indian shares in June")], held)
    assert notes == []


def test_a_missing_month_is_named():
    assert "Oct 2026" in fn.gaps([{"month": "2026-09"}, {"month": "2026-11"}], NOW.date())[0]


def test_a_typed_full_month_beats_a_stored_part_and_a_damaged_store_is_ignored(tmp_path):
    store = tmp_path / "flows.json"
    store.write_text(json.dumps({"months": [{**HELD["2026-11"], "value": 5, "to": "2026-11-06"}]}))
    assert fn.held_months(CFG, store)["2026-11"]["value"] == 156489
    store.write_text("{broken")
    assert len(fn.held_months(CFG, store)) == 5
