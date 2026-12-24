"""Which news feeds carry the monthly foreign-flow total? Prints headlines about foreign flows only."""
import re, time
import feedparser, requests
from backend.market_news import load_config, FEED_HEADERS, strip_markup
ASK = re.compile(r"\b(FPIs?|FIIs?|foreign (?:portfolio )?(?:investors?|funds|money|outflows?|inflows?))\b", re.I)
feeds = [(s["id"], s["url"]) for s in load_config()["feeds"]["list"] if s.get("enabled", True) and not s["id"].startswith(("cnbc", "wsj", "marketw"))]
feeds += [(u.split("/")[2] + "/" + "/".join(u.split("/")[3:])[:40], u) for u in """https://www.newsonair.gov.in/feed/
https://www.newsonair.gov.in/category/business/feed/
https://www.newsonair.gov.in/?s=FPI&feed=rss2
https://theprint.in/category/economy/feed/
https://theprint.in/tag/fpi/feed/
https://www.newsorbiter.com/feed/
https://www.newsorbiter.com/tag/fpi/feed/
https://www.businessworld.in/rss
https://www.freepressjournal.in/stories.rss
https://www.thehindubusinessline.com/markets/feeder/default.rss
https://www.thehindubusinessline.com/markets/stock-markets/feeder/default.rss
https://www.thehindubusinessline.com/economy/feeder/default.rss
https://www.thehindu.com/business/markets/feeder/default.rss
https://www.thehindu.com/business/feeder/default.rss
https://economictimes.indiatimes.com/rssfeedsdefault.cms
https://economictimes.indiatimes.com/markets/stocks/news/rssfeeds/2146843.cms
https://www.livemint.com/rss/money
https://www.livemint.com/rss/news
https://www.moneycontrol.com/rss/marketreports.xml
https://www.financialexpress.com/market/feed/
https://www.ndtvprofit.com/stories.rss
https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml
https://www.news18.com/commonfeeds/v1/eng/rss/business.xml
https://www.devdiscourse.com/rss/business
https://www.business-standard.com/rss/markets-106.rss""".split()]
for name, url in feeds:
    try:
        r = requests.get(url, headers=FEED_HEADERS, timeout=(6, 12))
        p = feedparser.parse(r.content[:3_000_000])
        e = p.entries
        dates = sorted(time.strftime("%m-%d", x.published_parsed) for x in e if x.get("published_parsed"))
        print("FEED", name, r.status_code, len(e), dates[:1], dates[-1:], (p.feed.get("title") or "")[:50])
        for x in e:
            text = strip_markup(x.get("title", "")) ; body = strip_markup(x.get("summary", ""))
            if ASK.search(text) or (ASK.search(body) and "crore" in body):
                print("  HIT", time.strftime("%m-%d", x.published_parsed) if x.get("published_parsed") else "?", "|", text[:160], "|", body[:260].replace("\n", " "))
    except Exception as exc:
        print("FEED", name, "failed", type(exc).__name__)
