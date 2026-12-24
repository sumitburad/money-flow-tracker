"""How the public broadcaster words the monthly foreign-flow total. Prints only sentences with an amount."""
import re, time
import feedparser, requests
from backend.market_news import FEED_HEADERS, strip_markup
import html
for u in ("https://www.newsonair.gov.in/robots.txt", "https://www.thehindubusinessline.com/robots.txt", "https://www.newsorbiter.com/robots.txt"):
    r = requests.get(u, headers=FEED_HEADERS, timeout=(6, 20)); print("ROBOTS", u, r.status_code, r.text[:700].replace("\n", " ; "))
for q in ("FPI", "FPIs+equities", "foreign+investors+equities"):
    for page in (1, 2, 3, 4):
        t = time.time()
        try:
            r = requests.get("https://www.newsonair.gov.in/?s=%s&feed=rss2&paged=%d" % (q, page), headers=FEED_HEADERS, timeout=(6, 25))
        except Exception as exc:
            print("PAGE", q, page, type(exc).__name__); continue
        p = feedparser.parse(r.content)
        print("PAGE", q, page, r.status_code, len(p.entries), round(time.time() - t, 1))
        for x in p.entries:
            body = (x.get("content") or [{}])[0].get("value") or x.get("summary", "")
            text = html.unescape(strip_markup(body)).replace("\n", " ")
            keep = [s.strip() for s in re.split(r"(?<=[.])\s+(?=[A-Z])", text) if "crore" in s.lower()]
            if re.search(r"FPI|foreign", x.title + text, re.I) and "crore" in (x.title + text).lower():
                print("HIT", time.strftime("%Y-%m-%d", x.published_parsed), "|", html.unescape(x.title), "|", x.link, "|", " // ".join(keep)[:900])
