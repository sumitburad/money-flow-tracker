"""The big trends: real points, forecasts kept apart, fixed tendencies and a checked AI text."""
import copy
import json
from datetime import date, datetime, timezone

import pytest
import requests

from backend import macro_trends as mt
from backend.feed_contract import validate_macro_trends

NOW = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 24)
KEY = {"OPENROUTER_API_KEY": "sk-or-test-secret-5678"}


def write(folder, sid, rows):
    text = "observation_date,value,available_from_estimate\n"
    (folder / (sid + ".csv")).write_text(text + "".join("%s,%s,%s\n" % (d, v, d) for d, v in rows))


@pytest.fixture
def folder(tmp_path):
    days = ["2026-%02d-%02d" % (m, d) for m in range(6, 13) for d in range(1, 23)]
    write(tmp_path, "DFF", [(d, 3.64 if d < "2026-09-17" else 3.88 if d < "2026-12-10" else 4.14) for d in days])
    month_end = {6: 94.0, 7: 95.0, 8: 95.2, 9: 95.8, 10: 94.9, 11: 92.3, 12: 92.31}
    write(tmp_path, "DEXINUS", [(d, month_end[int(d[5:7])]) for d in days])
    return tmp_path


class Reply:
    status_code, headers, content = 200, {}, b"{}"

    def __init__(self, answer):
        self.body = {"model": "maker/model-a:free", "choices": [{"message": {"content": json.dumps(answer)}}]}

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


class Http:
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def get(self, *a, **k):
        raise requests.ConnectionError("no model list in tests")

    def post(self, url, headers=None, json=None, timeout=None):
        self.sent.append(json)
        return Reply(self.answers.pop(0))


GOOD = {"headline": "US rates are up, the rupee is firmer and foreign money is back.",
        "story": "Foreign investors returned to Indian shares while the rupee gained ground.",
        "trends": {"fed_rate": "Dollars tend to cost more to borrow.", "rupee": "Imports tend to get cheaper.",
                   "foreign_flows": "Such inflows tend to support large companies."},
        "assets": {a: "It has tended to react to these trends in different ways."
                   for a in ("indian_shares", "us_shares", "bonds", "gold", "us_dollar", "crypto")},
        "watch": ["The next meeting of the US central bank."]}


def build(folder, **kwargs):
    return mt.build_macro_trends(NOW, folder=folder, **{"env": {}, "sleep": lambda s: None, **kwargs})


def by_id(block):
    return {t["id"]: t for t in block["trends"]}


def test_the_three_trends_have_real_points_and_a_direction(folder):
    block, health = build(folder)
    validate_macro_trends(block)
    trends = by_id(block)
    assert health["status"] == "ok" and list(trends) == ["fed_rate", "rupee", "foreign_flows"]
    assert [(p["low"], p["high"]) for p in trends["fed_rate"]["points"]] == [(3.5, 3.75), (3.75, 4.0), (4.0, 4.25)]
    assert trends["fed_rate"]["direction"] == "rising" and trends["rupee"]["direction"] == "stronger"
    assert [p["value"] for p in trends["rupee"]["points"]] == [95.2, 95.8, 94.9, 92.3, 92.31]
    flows = trends["foreign_flows"]
    assert flows["direction"] == "inflow" and flows["points"][-1]["part_month"] and len(flows["points"]) == 5


def test_one_odd_day_is_not_taken_for_a_fed_decision():
    rows = [(date(2026, 1, d), 3.64) for d in range(1, 11)] + [(date(2026, 1, 11), 3.90)] + [
        (date(2026, 1, d), 3.64) for d in range(12, 20)] + [(date(2026, 1, 20), 4.1)]
    assert len(mt.fed_points(rows)) == 1


def test_a_rate_that_has_not_moved_for_long_is_called_steady():
    points = [{"date": "2025-10-30", "value": 3.875}, {"date": "2025-12-11", "value": 3.625}]
    assert mt.direction_of("fed_rate", points, date(2026, 1, 5)) == "falling"
    assert mt.direction_of("fed_rate", points, date(2026, 8, 5)) == "steady"


def test_forecasts_stay_apart_name_their_maker_and_drop_dates_that_have_passed(folder):
    cfg = mt.load_config()
    forecast = mt._forecast(cfg["rupee"]["forecast"], date(2027, 2, 20))
    assert [p["label"] for p in forecast["points"]] == ["End Mar", "End Jun", "End Sep"]
    assert forecast["newer_due"] and forecast["who"] and forecast["published"] == "2026-12-04"
    gone = mt._forecast(cfg["rupee"]["forecast"], date(2028, 1, 1))
    assert gone["available"] is False and "passed" in gone["reason"]
    flows = by_id(build(folder)[0])["foreign_flows"]["forecast"]
    assert flows["available"] is False and "No published consensus" in flows["reason"]


def test_the_near_future_is_worded_as_an_if_and_a_tendency(folder):
    trends = by_id(build(folder)[0])
    assert trends["fed_rate"]["if_right"].startswith("US rates would be higher by the end of 2027. In the past that has "
                                                     "tended to support the dollar and to hold back Indian shares")
    assert trends["rupee"]["if_right"].startswith("the rupee would be weaker by the end of Sep 2027.")
    assert trends["foreign_flows"]["if_right"] is None
    assert not any(mt.PUSH.search(t["if_right"] or "") for t in trends.values())


def test_the_page_says_when_a_figure_is_old(folder):
    late, _ = mt.build_macro_trends(datetime(2027, 3, 25, tzinfo=timezone.utc), folder=folder, env={})
    trends = by_id(late)
    assert all(t["stale"] for t in trends.values()) and trends["foreign_flows"]["actual"]["newer_due"]


def test_a_missing_history_file_drops_only_that_trend(folder):
    (folder / "DEXINUS.csv").unlink()
    block, health = build(folder)
    validate_macro_trends(block)
    assert list(by_id(block)) == ["fed_rate", "foreign_flows"]
    assert health["status"] == "partial" and health["problems"] == ["rupee: FileNotFoundError"]


def test_broken_settings_never_stop_a_refresh(folder):
    block, health = build(folder, cfg={"assets": []})
    assert block is None and health["status"] == "not_available"


def test_the_real_settings_file_is_complete():
    cfg = mt.load_config()
    for asset in cfg["assets"]:
        for trend, words in mt.DIRECTIONS.items():
            for word in words:
                assert word == "steady" or asset[trend][word] in mt.EFFECTS
        assert mt.HEDGE.search(asset["because"]) and not mt.PUSH.search(asset["because"].replace("cheap", ""))


def test_the_rule_written_text_passes_the_same_checks_as_the_ai(folder):
    block, _ = build(folder)
    text = block["explanation"]
    for sentence in [text["headline"], text["story"], *text["trends"].values(), *text["watch"]]:
        mt._check_text(sentence, [], "text")
        assert not mt.PUSH.search(sentence) and "will" not in sentence.split(), sentence


def test_a_clean_ai_answer_is_used_and_names_its_model(folder):
    http = Http(GOOD)
    block, health = build(folder, http=http, env=KEY)
    validate_macro_trends(block)
    assert block["explanation"]["method"] == "ai_validated" and health["method"] == "ai_validated"
    assert block["explanation"]["model"] and block["explanation"]["headline"] == GOOD["headline"]
    sent = json.loads(http.sent[0]["messages"][1]["content"])
    figures = [p["when"] for t in sent["trends"] for p in t["path"]]
    text = json.dumps(sent["trends"])
    for when in figures:
        text = text.replace(when, "")
    assert not any(value in text for value in ("92.3", "4.14", "156489", "95.8"))     # it gets words, not figures


@pytest.mark.parametrize("field, text, why", [
    ("headline", "US rates rose to 4 percent.", "number"),
    ("headline", "Now is the time to buy Indian shares.", "advice"),
    ("story", "The rupee will strengthen from here.", "prediction"),
    ("story", "This is an attractive moment for gold.", "advice"),
    ("story", "You may want more gold.", "advice"),
    ("watch", ["a"] * 4, "short list"),
    ("story", "The Fed kept rates steady after earlier moves.", "contradicts the figures"),
    ("story", "The Fed raised rates in autumn and has now kept rates unchanged.", "contradicts the figures"),
    ("story", "The Fed cut its main rate.", "contradicts the figures"),
    ("story", "The rupee weakened over these months.", "contradicts the figures"),
    ("headline", "Foreign investors were net sellers lately.", "contradicts the figures"),
    ("headline", "The Fed plans higher borrowing costs.", "forecast as a plan"),
    ("story", "Gold looks cheap.", "advice"),
    ("story", "Foreign investors were net buyers of Indian shares in SCD.", "word in capitals (SCD)"),
    ("story", "word " * 111, "too long"),
])
def test_figures_advice_and_predictions_are_refused(folder, field, text, why):
    block, health = build(folder, http=Http({**GOOD, field: text}, {**GOOD, field: text}), env=KEY)
    assert block["explanation"]["method"] == "rules_only" and why in health["reasons"][0]
    validate_macro_trends(block)


@pytest.mark.parametrize("text", [
    "The Fed raised rates while the rupee gained ground and foreign investors were net buyers of Indian shares.",
    "Its policymakers expect a higher rate next year, then a lower rate in the years after that.",
    "Forecasters expect a weaker rupee by the end of September next year.",
    "Risky assets often do better when money is cheap.",
    "The RBI and the US Fed watch GDP, and IT exporters or NRIs feel a firmer rupee. A tug-of-war follows.",
    "Crypto has often done well in times of cheap money.",
    "Shares have often been held back by higher US rates, which make deposits more attractive.",
    "The Fed cut rates late last year, then raised rates twice this autumn and winter.",
    "Foreign investors were net sellers in autumn, then foreign money returned in force.",
    "A sudden turn to net selling could weaken the rupee."])
def test_true_sentences_are_not_mistaken_for_contradictions(folder, text):
    block, health = build(folder, http=Http({**GOOD, "story": text}), env=KEY)
    assert health["method"] == "ai_validated", health["reasons"]


def test_the_last_ai_text_is_kept_only_while_it_still_fits(folder):
    old, _ = build(folder, http=Http(GOOD), env=KEY)
    assert old["explanation"]["written_at_utc"] == NOW.isoformat()
    later = datetime(2026, 12, 27, tzinfo=timezone.utc)

    def again(previous, when=later):
        return mt.build_macro_trends(when, folder=folder, env={}, previous=previous)
    block, health = again(old)
    validate_macro_trends(block)
    assert block["explanation"] == old["explanation"] and health["kept_earlier_ai_text"]
    turned, renewed, unclean = (copy.deepcopy(old) for _ in range(3))
    stray = copy.deepcopy(old)
    stray["explanation"]["story"] = "Foreign investors were net buyers in SCD."
    turned["trends"][1]["direction"] = "weaker"
    renewed["trends"][1]["forecast"]["published"] = "2026-10-01"
    unclean["explanation"]["story"] = "The Fed kept rates steady."
    for previous in (turned, renewed, unclean, stray, None, {}, {"explanation": 3}, build(folder)[0]):
        assert again(previous)[0]["explanation"]["method"] == "rules_only"
    assert again(old, datetime(2027, 1, 5, tzinfo=timezone.utc))[0]["explanation"]["method"] == "rules_only"


def test_the_next_ai_is_told_why_the_last_answer_was_refused(folder):
    http = Http({**GOOD, "story": "The Fed cut its main rate."}, GOOD)
    block, _ = build(folder, http=http, env={"GROQ_API_KEY": "gsk_test_secret_value_1234", **KEY})
    assert block["explanation"]["method"] == "ai_validated"
    assert len(http.sent[0]["messages"]) == 2 and "contradicts the figures" in http.sent[1]["messages"][2]["content"]


def test_an_asset_must_be_described_as_a_tendency_and_none_may_be_missing(folder):
    flat = copy.deepcopy(GOOD)
    flat["assets"]["gold"] = "Gold falls when rates rise."
    _, health = build(folder, http=Http(flat), env=KEY)
    assert "gold is not worded as a tendency" in health["reasons"][0]
    del flat["assets"]["gold"]
    _, health = build(folder, http=Http(flat), env=KEY)
    assert "assets must cover each one given" in health["reasons"][0]


def test_the_feed_check_refuses_a_block_that_mixes_forecast_and_fact(folder):
    block, _ = build(folder)
    for change, why in ((lambda b: b["trends"][1]["forecast"]["points"][0].update(date="2026-01-31"), "ahead of today"),
                        (lambda b: b["trends"][0]["points"][-1].update(date="2027-05-01"), "in the future"),
                        (lambda b: b["trends"][1]["forecast"].update(who=""), "who made it"),
                        (lambda b: b["trends"][2]["forecast"].update(reason=""), "why no forecast"),
                        (lambda b: b["trends"][0]["points"][0].update(value=float("nan")), "not a number"),
                        (lambda b: b["assets"][0]["effects"].update(rupee="buy"), "unknown effect"),
                        (lambda b: b["explanation"].update(provider="x"), "AI it used"),
                        (lambda b: b.update(human_review_required=False), "human review")):
        bad = copy.deepcopy(block)
        change(bad)
        with pytest.raises(ValueError, match=why):
            validate_macro_trends(bad)


def test_a_crash_in_the_ai_step_keeps_the_charts(folder):
    class Broken(Http):
        def post(self, *a, **k):
            raise RuntimeError("boom")
    block, health = build(folder, http=Broken(), env=KEY)
    validate_macro_trends(block)
    assert len(block["trends"]) == 3 and health["reasons"] == ["AI step failed: RuntimeError"]


def test_slow_ais_cannot_use_up_the_refresh(folder):
    from backend.exec_summary import ask_ai
    ticks = iter([0, 10, 200, 200, 200])
    http = Http({"bad": 1})
    health = {"providers_tried": [], "rejected_answers": 0, "reasons": [], "models_seen": [], "empty_reply_retries": 0}
    env = {"GROQ_API_KEY": "gsk_test_secret_value_1234", **KEY}

    def refuse(answer):
        raise ValueError("no")
    assert ask_ai([], refuse, env=env, http=http, sleep=None, health=health, seconds=150,
                  clock=lambda: next(ticks)) is None
    assert len(http.sent) == 1 and "time set aside" in health["reasons"][-1]


def test_the_ai_hears_the_forecasts_in_words(folder):
    cfg = mt.load_config()
    trends, _ = mt.build_trends(cfg, TODAY, folder)
    said = {t["id"]: mt._forecast_words(t, TODAY) for t in trends}
    assert said["fed_rate"] == ("the Fed's own policymakers expect a higher rate than now by the end of next year, "
                                "then a lower rate in the years after that")
    assert said["rupee"] == ("forecasters asked by the Reserve Bank of India expect a weaker rupee than now "
                             "by the end of September next year")
    assert said["foreign_flows"] == "nobody publishes a consensus forecast for this"


def test_indian_grouping():
    assert mt.rupees(156489) == "1,56,489" and mt.rupees(29631) == "29,631" and mt.rupees(12345678) == "1,23,45,678"
