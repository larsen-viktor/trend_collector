"""
Тесты sources/rss.py. Запуск из папки TrendCollector:  python tests\\test_rss.py
Сверяют разбор ленты и сбор лент (через локальный сервер) с trend_collector_v20.py.
"""
import sys
from datetime import timedelta
from email.utils import format_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import Checker, load_v20, no_sleep, serve  # noqa: E402
import common  # noqa: E402
import filters  # noqa: E402
from sources import rss  # noqa: E402

v20 = load_v20()
t = Checker()
no_sleep()
rss.REQUEST_PAUSE = 0

now = common.utc_now()
def rfc(days_ago):
    return format_datetime(now - timedelta(days=days_ago))
def iso(days_ago):
    return (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

LONG = "<p>" + ("This camera review contains enough text to look like a full article body. " * 8) + "</p>"
RSS_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
<title>Photo Channel</title>
<item><title>Sony unveils new mirrorless camera</title><link>https://example.com/a?utm_source=x</link><pubDate>{rfc(1)}</pubDate>
 <description>&lt;b&gt;Great&lt;/b&gt; camera with 45 MP sensor</description><content:encoded><![CDATA[{LONG}]]></content:encoded></item>
<item><title>Old camera story</title><link>https://example.com/old</link><pubDate>{rfc(200)}</pubDate><description>old</description></item>
<item><title>Security camera catches thief</title><link>https://example.com/cctv</link><pubDate>{rfc(2)}</pubDate><description>doorbell footage</description></item>
<item><title>Football results</title><link>https://example.com/football</link><pubDate>{rfc(3)}</pubDate><description>no relation</description></item>
<item><title>Canon lenses price increase</title><link>https://www.example.com/canon/</link><pubDate>{rfc(4)}</pubDate><description>Canon raises prices</description></item>
<item><title>Item without link</title><pubDate>{rfc(1)}</pubDate></item>
<item><title></title><link>https://example.com/notitle</link></item>
<item><title>Camera item with no date</title><link>https://example.com/nodate</link><description>camera</description></item>
</channel></rss>"""
ATOM_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Photo</title>
<entry><title>Nikon announces camera body</title><link rel="alternate" href="https://atom.example/nikon"/><link rel="self" href="https://atom.example/self"/>
 <updated>{iso(2)}</updated><summary>Nikon camera news</summary><content type="html">{LONG.replace('<', '&lt;').replace('>', '&gt;')}</content></entry>
<entry><title>Lens roundup</title><link href="https://atom.example/lens"/><published>{iso(5)}</published><summary>lens</summary></entry>
<entry><title>Camera from long ago</title><link href="https://atom.example/ancient"/><updated>{iso(400)}</updated></entry>
</feed>"""
BROKEN = "<html><body>Not XML at all &nbsp; <br></body></html>"

print("== parse_feed (то же, что v20)")
must_sets = [[], [["camera", "lens"]], [["camera"], ["sony", "canon", "nikon"]]]
exclude_sets = [[], ["doorbell", "cctv"]]
for xml_name, xml in (("rss", RSS_XML), ("atom", ATOM_XML), ("broken", BROKEN), ("empty", "")):
    for days in (30, 365):
        for must in must_sets:
            for excl in exclude_sets:
                label = f"{xml_name} days={days} must={must} excl={excl}"
                got = rss.parse_feed(xml, "Метка" if xml_name == "rss" else "", days, excl, must, "rss")
                exp = v20.parse_feed(xml, "Метка" if xml_name == "rss" else "", days, excl, must, "rss")
                t.check(label, got, exp)
got = rss.parse_feed(RSS_XML, "", 30, [], [], "rss", url_fix=lambda u: u.replace("example.com", "fixed.org"))
exp = v20.parse_feed(RSS_XML, "", 30, [], [], "rss", url_fix=lambda u: u.replace("example.com", "fixed.org"))
t.check("url_fix (для Bing)", got, exp)
records, stats = rss.parse_feed(RSS_XML, "", 30, ["doorbell"], [["camera", "lens"]], "rss")
# «lens» из четырёх знаков не находит «lenses», поэтому «Canon lenses...» отсеивается как не по теме.
t.check("RSS: оставлено 2 записи (Sony и запись без даты)", [r["title"] for r in records], ["Sony unveils new mirrorless camera", "Camera item with no date"])
t.check("RSS: статистика", (stats["items"], stats["old"], stats["excluded"], stats["off_topic"], stats["kept"]), (8, 1, 1, 2, 2))
records2, _ = rss.parse_feed(RSS_XML, "", 30, ["doorbell"], [["camera", "lens", "lenses"]], "rss")
t.check("с формой «lenses» в must_have Canon проходит", "Canon lenses price increase" in [r["title"] for r in records2], True)
t.check("RSS: полный текст взят из content:encoded", stats["with_text"] >= 1, True)
t.check("не XML: ошибка вместо падения", "error" in rss.parse_feed(BROKEN, "", 30, [], [])[1], True)

print("== collect_rss_feeds и collect (локальный сервер)")
base, stop = serve({
    "/rss.xml": (200, "application/rss+xml", RSS_XML.encode("utf-8")),
    "/atom.xml": (200, "application/atom+xml", ATOM_XML.encode("utf-8")),
    "/bad.xml": (200, "text/html", BROKEN.encode("utf-8")),
    "/forbidden": (403, "text/plain", b"no"),
})
feeds = [{"url": base + "/rss.xml", "label": "RSS-1"}, {"url": base + "/atom.xml", "label": ""},
         {"url": base + "/bad.xml", "label": "Bad"}, {"url": base + "/forbidden", "label": "F"}, {"url": base + "/missing", "label": "M"}]
excl, must = ["doorbell"], [["camera", "lens"]]
got = rss.collect_rss_feeds(feeds, 60, excl, must)
exp = v20.collect_rss_feeds(feeds, 60, excl, must)
t.check("collect_rss_feeds: записи", got[0], exp[0])
t.check("collect_rss_feeds: статусы", got[1], exp[1])
t.check("статусы: 5 источников", len(got[1]), 5)
t.check("статус рабочей ленты начинается с ok", got[1][0][1].startswith("ok"), True)
t.check("статус не-XML и 403 это ошибки", (got[1][2][1].startswith("ошибка"), got[1][3][1].startswith("ошибка")), (True, True))

ctx = common.SourceContext(days=60, exclude_terms=excl, must_have=must, config={"feeds": feeds})
result = rss.collect(ctx)
t.check("collect: тип результата", type(result).__name__, "SourceResult")
t.check("collect: статусы как у collect_rss_feeds", result.status, exp[1])
normalized = [v20.normalize_article_record(r, r.get("source_id", "rss"), collected_at="X") for r in exp[0]]
t.check("collect: число записей", len(result.records), len(normalized))
t.check("collect: record_id, заголовок, дата, источник как у v20 (после нормализации)",
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["url"]) for r in result.records],
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["url"]) for r in normalized])
t.check("collect: все записи проходят validate_record", [common.validate_record(r) for r in result.records], [[] for _ in result.records])
t.check("collect: без лент пустой результат", rss.collect(common.SourceContext(config={})).records, [])
t.check("collect: ленты строками и мусор", [f["url"] for f in rss.feeds_from_config(["http://a.org/f", {"url": "ftp://x"}, 5, {"url": "https://b.org/f", "label": " B "}])],
        ["http://a.org/f", "https://b.org/f"])
stop()
t.finish()
