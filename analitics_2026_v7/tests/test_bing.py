"""
tests/test_bing.py: sources/bing.py сверяется с trend_collector_v20.py на заглушке ответов (без сети, без пауз):
записи, статусы, адреса запросов, подстановка настоящих ссылок, ошибки сети и разбора, фильтры.
"""

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import bing as new
from sources import rss

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Bing</title>
<item><title>Camera maker raises prices</title>
<link>https://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2fwww.example.com%2fa%3fid%3d1&amp;c=2</link>
<description>Prices up by 10% on mirrorless cameras.</description><pubDate>Tue, 17 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>Direct link story about cameras</title><link>https://news.site.org/b</link>
<description>Direct.</description><pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>Old camera story</title><link>https://old.site.org/c</link><description>Old.</description>
<pubDate>Mon, 01 Jan 2024 08:00:00 GMT</pubDate></item>
<item><title>Camera gossip about football</title><link>https://x.org/d</link><description>football</description>
<pubDate>Mon, 16 Nov 2026 09:00:00 GMT</pubDate></item>
<item><title>Bing-only camera link</title><link>https://www.bing.com/news/apiclick.aspx?ref=y</link>
<description>No url param.</description><pubDate>Mon, 16 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Unrelated lens story</title><link>https://y.org/e</link><description>lens only</description>
<pubDate>Mon, 16 Nov 2026 11:00:00 GMT</pubDate></item>
</channel></rss>"""

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


class Stub:
    def __init__(self, bodies):
        self.calls, self.bodies = [], bodies

    def __call__(self, url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
        self.calls.append((url, retries, timeout, user_agent))
        for key, body in self.bodies.items():
            if key in url:
                return (body, {"status": 200, "error": None}) if body is not None else (None, {"status": 403, "error": "x"})
        return FEED, {"status": 200, "error": None}


def run(module, queries, days=30, exclude=None, must=None, bodies=None):
    stub, sleeps = Stub(bodies or {}), []
    saved = (module.request_text, module.time.sleep, module.parse_feed.__globals__["utc_now"])
    module.request_text, module.time.sleep = stub, sleeps.append
    module.parse_feed.__globals__["utc_now"] = lambda: FROZEN
    try:
        out = module.collect_bing_news(queries, days, exclude, must)
    finally:
        module.request_text, module.time.sleep = saved[0], saved[1]
        module.parse_feed.__globals__["utc_now"] = saved[2]
    return out, stub.calls, sleeps


Q = lambda label, query: {"label": label, "query": query}
cases = [
    ("один запрос", [Q("a", "camera prices")], {}),
    ("четыре запроса, берутся три", [Q(str(i), f"q{i} кириллица") for i in range(4)], {}),
    ("exclude", [Q("a", "camera")], {"exclude": ["football"]}),
    ("must_have", [Q("a", "camera")], {"must": [["camera"]]}),
    ("must_have двумя группами", [Q("a", "camera")], {"must": [["camera"], ["prices", "10%"]]}),
    ("сеть недоступна", [Q("a", "down"), Q("b", "ok")], {"bodies": {"down": None}}),
    ("не XML", [Q("a", "bad")], {"bodies": {"bad": "<html><body>blocked"}}),
    ("пустая лента", [Q("a", "empty")], {"bodies": {"empty": "<rss><channel></channel></rss>"}}),
    ("узкое окно", [Q("a", "camera")], {"days": 2}),
]
for name, queries, kw in cases:
    a, b = run(v20, queries, **kw), run(new, queries, **kw)
    for j, what in enumerate(("результат", "запросы", "паузы")):
        check(f"{name}: {what}", a[j] == b[j], f"\n   v20: {a[j]}\n   new: {b[j]}")

(records, status), calls, sleeps = run(new, [Q("a", "camera prices")])
links = {r["title"]: r["link"] for r in records}
check("настоящая ссылка подставлена", links["Camera maker raises prices"] == "https://www.example.com/a?id=1", str(links))
check("источник = домен без www", [r["source"] for r in records][0] == "example.com", str([r["source"] for r in records]))
check("ссылка без url= остаётся ссылкой Bing, источник bing.com", any("bing.com" in r["link"] for r in records))
check("старые записи отброшены", all("Old" not in r["title"] for r in records))
check("статус считает прямые ссылки", "прямых ссылок на статьи 4" in status[0][1], status[0][1])
check("формат запроса", calls[0][0].startswith("https://www.bing.com/news/search?q=camera%20prices&format=rss"), calls[0][0])
check("пауза после каждого запроса", sleeps == [new.REQUEST_PAUSE])
check("реальный адрес не меняется для обычных ссылок", new.bing_real_url("https://a.org/x?url=1") == "https://a.org/x?url=1")
check("bing.com без url=", new.bing_real_url("https://www.bing.com/news?x=1") == "https://www.bing.com/news?x=1")

print("bing: collect(ctx)")
def ctx_run(**kw):
    saved = (new.request_text, new.time.sleep, rss.utc_now)
    new.request_text, new.time.sleep, rss.utc_now = Stub({}), (lambda s: None), (lambda: FROZEN)
    try:
        return new.collect(common.SourceContext(days=30, **kw))
    finally:
        new.request_text, new.time.sleep, rss.utc_now = saved

check("выключен по умолчанию", not ctx_run(queries=[Q("a", "x")]).records and not ctx_run(queries=[Q("a", "x")]).status)
check("без запросов пусто", not ctx_run(config={"enabled": True}).records)
for how, kw in (("паспорт", {"config": {"enabled": True}}), ("флаг", {"flags": {"bing": True}})):
    res = ctx_run(queries=[Q("a", "camera")], **kw)
    check(f"включён ({how}): записи в общем формате", len(res.records) == 5 and
          all(r["source_id"] == "bing" and r["record_type"] == "publication" for r in res.records), str(len(res.records)))
    check(f"включён ({how}): статус", res.status and res.status[0][0] == "Bing News «a»")
    for r in res.records:
        common.validate_record(r)

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
