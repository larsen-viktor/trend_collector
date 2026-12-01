"""
tests/netstubs.py: общие заглушки сети для сквозных тестов (test_main.py и др.). Не тест: в run_all не запускается.
fake_json и fake_text отвечают по адресу (GDELT, Wikipedia, Federal Register, Launch Library, рынки прогнозов, Google News,
RSS, Bing, страницы, статьи); FakeDDGS подменяет библиотеку ddgs; fake_decode раскрывает ссылки Google News.
"""

import sys
import types

GDELT_ARTICLES = {"articles": [
    {"title": "Camera sales rise in Q3 for major makers", "url": "https://a.example/1", "domain": "a.example", "seendate": "20261105T100000Z",
     "language": "English", "sourcecountry": "US"},
    {"title": "Lens prices fall after weak demand", "url": "https://b.example/2", "domain": "b.example", "seendate": "20261106T100000Z",
     "language": "English", "sourcecountry": "UK"},
    {"title": "Football lottery news about a camera", "url": "https://c.example/3", "domain": "c.example", "seendate": "20261107T100000Z"},
    {"title": "Weather report for the weekend", "url": "https://d.example/4", "domain": "d.example", "seendate": "20261107T100000Z"},
    {"title": "Камеры подешевели в магазинах города", "url": "https://e.example/5", "domain": "e.example", "seendate": "20261108T100000Z",
     "language": "Russian", "sourcecountry": "RU"},
    {"title": "Camera sales rise in Q3 for major makers", "url": "https://f.example/6", "domain": "f.example", "seendate": "20261105T110000Z"},
    {"title": "Mirrorless camera market grows to $33M", "url": "https://g.example/dead/7", "domain": "g.example", "seendate": "20261109T100000Z"},
]}
GDELT_TIMELINE = {"timeline": [{"data": [{"date": f"202611{d:02d}T000000Z", "value": 1.0 + (30.0 if d == 20 else d % 3)} for d in range(1, 28)]}]}
WIKI_SEARCH = {"query": {"search": [{"title": "Canon"}, {"title": "Nikon"}, {"title": "Sony"}, {"title": "Fujifilm"}]}}
WIKI_VIEWS = {"items": [{"timestamp": f"202611{d:02d}00", "views": 100 + d * 3} for d in range(1, 20)]}
FR_DATA = {"results": [{"title": "Camera duties", "abstract": "Duty 25% on 1,200 cameras.", "document_number": "2026-1", "publication_date": "2026-05-01",
                        "html_url": "https://fr.gov/a", "type": "Rule", "agencies": [{"name": "Commerce"}]}]}
LL_DATA = {"results": [{"net": "2026-12-05T10:00:00Z", "name": "Rocket | Camera sat", "status": {"name": "Go"},
                        "mission": {"name": "Sat", "description": "Camera satellite."}}]}
MANIFOLD = [{"question": "Will camera sales grow?", "probability": 0.6, "closeTime": 1798675200000, "isResolved": False, "volume": 10, "url": "https://m.example/1"},
            {"question": "Will it rain in Paris tomorrow?", "probability": 0.3, "url": "https://m.example/2"}]
POLY = {"events": [{"title": "Camera event", "slug": "cam", "markets": [
    {"question": "Camera ban?", "outcomes": '["Yes","No"]', "outcomePrices": '["0.2","0.8"]', "volume": "5"},
    {"question": "Will the election be close?", "outcomes": '["Yes","No"]', "outcomePrices": '["0.5","0.5"]', "volume": "9"}]}]}
GNEWS_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Google News</title>
<item><title>Camera sales rise - Reuters</title><link>https://news.google.com/rss/articles/CBMiAAA?oc=5</link>
<description>&lt;a href="x"&gt;Camera sales rise&lt;/a&gt;&amp;nbsp;&amp;nbsp;Reuters</description>
<pubDate>Tue, 17 Nov 2026 08:00:00 GMT</pubDate><source url="https://reuters.com">Reuters</source></item>
<item><title>Lens makers cut prices - BBC</title><link>https://news.google.com/rss/articles/CBMiBBB?oc=5</link>
<description>Lens makers cut prices after weak demand in the camera market.</description>
<pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate><source url="https://bbc.co.uk">BBC</source></item>
<item><title>Football camera gossip lottery - X</title><link>https://news.google.com/rss/articles/CBMiCCC?oc=5</link>
<description>football</description><pubDate>Mon, 16 Nov 2026 09:00:00 GMT</pubDate><source url="https://x.org">X</source></item>
</channel></rss>"""
RSS_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Feed One</title>
<item><title>Camera sales grow in Europe</title><link>https://one.example/a</link><description>Up 5%.</description>
<pubDate>Tue, 17 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>Football news</title><link>https://one.example/b</link><description>Not on topic.</description>
<pubDate>Tue, 17 Nov 2026 09:00:00 GMT</pubDate></item></channel></rss>"""
BING_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Bing</title>
<item><title>Camera prices rise in Asia</title>
<link>https://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.two.example%2fp&amp;c=1</link>
<description>10% up.</description><pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate></item></channel></rss>"""
GOOD = ("<html><head><title>Article</title></head><body><p>"
        + "Camera shipments rose 12% to 3 million units in the quarter, the lens maker said, as demand for cameras recovered. " * 5 + "</p><p>"
        + "Analysts told reporters that “The camera market will recover faster than anyone expected this year” and gave more detail. " * 2
        + "</p></body></html>")
PAGE_HTML = ("<html><head><title>Awards 2026</title></head><body><p>"
             + "Camera sensor shipments rose 12% to 3 million units in the quarter, says the report on the camera market. " * 6 + "</p></body></html>")
SHORT_HTML = "<html><head><title>Tiny</title></head><body><p>short</p></body></html>"
DDGS_RESULTS = [{"title": "Camera review from site", "href": "https://r.example/x", "body": "A camera body review with details."}]


def fake_json(url, retries=3, contact_wiki=False):
    if "gdeltproject" in url:
        return (GDELT_TIMELINE if "mode=timeline" in url else GDELT_ARTICLES), {"status": 200, "error": None}
    if "list=search" in url:
        return WIKI_SEARCH, {"status": 200, "error": None}
    if "pageviews" in url:
        return WIKI_VIEWS, {"status": 200, "error": None}
    for key, data in (("federalregister", FR_DATA), ("thespacedevs", LL_DATA), ("manifold", MANIFOLD), ("polymarket", POLY)):
        if key in url:
            return data, {"status": 200, "error": None}
    return None, {"status": 404, "error": "no stub for " + url}


def fake_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    if "news.google.com/rss/search" in url:
        return GNEWS_FEED, {"status": 200, "error": None}
    if "feed.example/ok" in url:
        return RSS_FEED, {"status": 200, "error": None}
    if "bing.com/news" in url:
        return BING_FEED, {"status": 200, "error": None}
    if "page.example/full" in url:
        return PAGE_HTML, {"status": 200, "error": None}
    if "page.example/short" in url:
        return SHORT_HTML, {"status": 200, "error": None}
    if "/dead" in url or "page.example/404" in url or "feed.example/missing" in url:
        return None, {"status": 404, "error": "HTTP Error 404"}
    return GOOD, {"status": 200, "error": None}


def fake_decode(link):
    return "https://resolved.example/" + link.split("CBMi")[-1].split("?")[0], {"status": 200, "error": None}


class FakeDDGS:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def text(self, query, max_results=10):
        return DDGS_RESULTS


def install_ddgs(present=True):
    for name in ("ddgs", "duckduckgo_search"):
        sys.modules.pop(name, None)
    fake = types.ModuleType("ddgs")
    fake.DDGS = FakeDDGS
    sys.modules["ddgs"] = fake if present else None
    sys.modules["duckduckgo_search"] = None
