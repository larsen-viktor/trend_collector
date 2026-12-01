"""
tests/test_sources_registry.py: реестр источников (sources/__init__.py).
Главная проверка: v20.collect_extra_sources и sources.collect_extra запускаются на одних заглушках сети
(без сети, без пауз) и должны дать одно и то же: документы, расписание, рынки, статусы и список публикаций
(заголовок, ссылка, источник) в том же порядке. Отдельно проверяются выбор источников по паспорту
(как в v20 и по явному списку "sources"), настройки из паспорта, загрузка по имени и защита от сбоев.
"""

import contextlib
import importlib.util
import io
import sys
import time
import types
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
import sources
from sources import bing, federal_register, launch_library, pages, prediction_markets, rss

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

RSS_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Feed One</title>
<item><title>Camera sales grow</title><link>https://one.example/a</link><description>Up 5%.</description>
<pubDate>Tue, 17 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>Football news</title><link>https://one.example/b</link><description>Not on topic.</description>
<pubDate>Tue, 17 Nov 2026 09:00:00 GMT</pubDate></item></channel></rss>"""
BING_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Bing</title>
<item><title>Camera prices rise</title>
<link>https://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.two.example%2fp&amp;c=1</link>
<description>10% up.</description><pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate></item></channel></rss>"""
PAGE_HTML = "<html><head><title>Awards 2026</title></head><body><p>" + (
    "Camera sensor shipments rose 12% to 3 million units in the quarter, says the report. " * 6) + "</p></body></html>"
SHORT_HTML = "<html><head><title>Tiny</title></head><body><p>short</p></body></html>"
FR_DATA = {"results": [{"title": "Camera duties", "abstract": "Duty 25% on 1,200 cameras.", "document_number": "2026-1",
                        "publication_date": "2026-05-01", "html_url": "https://fr.gov/a", "type": "Rule",
                        "agencies": [{"name": "Commerce"}]}]}
LL_DATA = {"results": [{"net": "2026-12-05T10:00:00Z", "name": "Rocket | Camera sat", "status": {"name": "Go"},
                        "mission": {"name": "Sat", "description": "Camera satellite."}}]}
MANIFOLD = [{"question": "Will camera sales grow?", "probability": 0.6, "closeTime": 1798675200000,
             "isResolved": False, "volume": 10, "url": "https://m.example/1"}]
POLY = {"events": [{"title": "Camera event", "slug": "cam", "markets": [
    {"question": "Camera ban?", "outcomes": '["Yes","No"]', "outcomePrices": '["0.2","0.8"]', "volume": "5"}]}]}
DDGS_RESULTS = [{"title": "Camera review", "href": "https://r.example/x", "body": "A camera body."}]

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


def fake_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    if "feed.example/ok" in url:
        return RSS_FEED, {"status": 200, "error": None}
    if "feed.example/notxml" in url:
        return "<html>blocked", {"status": 200, "error": None}
    if "bing.com" in url:
        return BING_FEED, {"status": 200, "error": None}
    if "page.example/full" in url:
        return PAGE_HTML, {"status": 200, "error": None}
    if "page.example/short" in url:
        return SHORT_HTML, {"status": 200, "error": None}
    return None, {"status": 404, "error": "HTTP Error 404 " * 10}


def fake_json(url, retries=3, contact_wiki=False):
    for key, data in (("federalregister", FR_DATA), ("thespacedevs", LL_DATA),
                      ("manifold", MANIFOLD), ("polymarket", POLY)):
        if key in url:
            return data, {"status": 200, "error": None}
    return None, {"status": 500, "error": "x"}


class FakeDDGS:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def text(self, query, max_results=10):
        return DDGS_RESULTS


def install_ddgs(present):
    for name in ("ddgs", "duckduckgo_search"):
        sys.modules.pop(name, None)
    fake = types.ModuleType("ddgs")
    fake.DDGS = FakeDDGS
    sys.modules["ddgs"] = fake if present else None
    sys.modules["duckduckgo_search"] = None


@contextlib.contextmanager
def offline():
    """Заглушки сети, времени и пауз для v20 и для всех модулей источников."""
    with ExitStack() as stack:
        for module, name, value in ((v20, "request_json", fake_json), (v20, "request_text", fake_text),
                                    (v20, "utc_now", lambda: FROZEN), (rss, "request_text", fake_text),
                                    (rss, "utc_now", lambda: FROZEN), (bing, "request_text", fake_text),
                                    (pages, "request_text", fake_text), (federal_register, "request_json", fake_json),
                                    (federal_register, "utc_now", lambda: FROZEN),
                                    (launch_library, "request_json", fake_json),
                                    (prediction_markets, "request_json", fake_json)):
            stack.enter_context(mock.patch.object(module, name, value))
        stack.enter_context(mock.patch.object(time, "sleep", lambda s: None))
        yield


def quiet(func, *args, **kwargs):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        out = func(*args, **kwargs)
    return out, buffer.getvalue()


QUERIES = [{"label": "main", "lang": "en", "query": "camera sales"}]
MUST, EXCLUDE, TERMS = [["camera"]], ["lottery"], ["camera"]
FULL = {"rss_feeds": ["https://feed.example/ok", {"url": "https://feed.example/notxml", "label": "Broken"},
                      {"url": "ftp://bad"}, "https://feed.example/missing"],
        "bing_news": True, "site_searches": ["site:r.example camera", "  "],
        "official_pages": ["https://page.example/full", {"url": "https://page.example/short", "label": "S"},
                           "https://page.example/404", "not a url"],
        "federal_register_queries": ["camera", "", {"term": "lens"}],
        "launch_library": {"search": "camera", "limit": 3},
        "prediction_markets": ["camera", " "]}


def v20_wanted(extra_config, flags):
    """Условие `wanted` из main v20, один в один."""
    return any(extra_config[k] for k in ("rss_feeds", "official_pages", "federal_register_queries",
                                         "launch_library", "prediction_markets")) \
        or extra_config["bing_news"] or flags.get("bing") or (extra_config["site_searches"] and flags.get("ddgs"))


def run_v20(passport, flags, ddgs_present=True):
    install_ddgs(ddgs_present)
    config = v20.normalize_extra_config(passport)
    if not v20_wanted(config, flags):
        return {"records": [], "documents": [], "schedule": [], "markets": [], "status": []}, False
    with offline():
        out, _ = quiet(v20.collect_extra_sources, config, QUERIES, 30, EXCLUDE, MUST, TERMS,
                       use_bing=bool(flags.get("bing")), use_ddgs=bool(flags.get("ddgs")))
    return out, True


def run_new(passport, flags, ddgs_present=True):
    install_ddgs(ddgs_present)
    with offline():
        result, text = quiet(sources.collect_extra, passport, QUERIES, 30, EXCLUDE, MUST, TERMS, flags=flags)
    return result.as_dict(), text


def triples_v20(records):
    return [(r["title"], r["link"], r["source_id"]) for r in records]


def triples_new(records):
    return [(r["title"], r["url"], r["source_id"]) for r in records]


print("реестр: сверка с v20")
BAD_LIMIT = dict(FULL, launch_library={"search": "x", "limit": "много"})
cases = [
    ("всё включено, оба флага", FULL, {"bing": True, "ddgs": True}, True),
    ("паспорт без флагов (bing по паспорту, ddgs выключен)", FULL, {}, True),
    ("bing только по флагу", {"rss_feeds": ["https://feed.example/ok"]}, {"bing": True}, True),
    ("только ленты", {"rss_feeds": ["https://feed.example/ok"]}, {}, True),
    ("только страницы", {"official_pages": ["https://page.example/full"]}, {}, True),
    ("только Federal Register и рынки", {"federal_register_queries": ["camera"], "prediction_markets": ["camera"]}, {}, True),
    ("пустой паспорт", {}, {}, True),
    ("ddgs без флага и больше ничего", {"site_searches": ["camera"]}, {}, True),
    ("ddgs с флагом и больше ничего", {"site_searches": ["camera"]}, {"ddgs": True}, True),
    ("ddgs с флагом, библиотеки нет", {"site_searches": ["camera"], "rss_feeds": ["https://feed.example/ok"]},
     {"ddgs": True}, False),
    ("сбой Launch Library (limit не число)", BAD_LIMIT, {"bing": True, "ddgs": True}, True),
    ("все ленты и страницы недоступны", {"rss_feeds": ["https://feed.example/missing"],
                                         "official_pages": ["https://page.example/404"]}, {}, True),
]
for name, passport, flags, ddgs_present in cases:
    a, ran = run_v20(passport, flags, ddgs_present)
    b, _ = run_new(passport, flags, ddgs_present)
    for key in ("documents", "schedule", "markets", "status"):
        check(f"{name}: {key}", a[key] == b[key], f"\n   v20: {a[key]}\n   new: {b[key]}")
    check(f"{name}: публикации", triples_v20(a["records"]) == triples_new(b["records"]),
          f"\n   v20: {triples_v20(a['records'])}\n   new: {triples_new(b['records'])}")
    check(f"{name}: wanted", ran == sources.extras_wanted(passport, flags))

print("реестр: настройки из паспорта")
passports = [FULL, {}, {"launch_library": "Starship", "bing_news": 0, "site_searches": [" a ", 7]},
             {"official_pages": [5, None, {"url": "http://x", "label": " L "}], "prediction_markets": [3, " a "]}]
for i, passport in enumerate(passports):
    old = v20.normalize_extra_config(passport)
    settings = sources.extra_settings(passport)
    check(f"паспорт {i}: ленты", settings["rss"]["feeds"] == old["rss_feeds"])
    check(f"паспорт {i}: страницы", settings["pages"]["pages"] == old["official_pages"])
    check(f"паспорт {i}: Federal Register", settings["federal_register"]["queries"] == old["federal_register_queries"])
    check(f"паспорт {i}: Launch Library", settings["launch_library"]["launch_library"] == old["launch_library"])
    check(f"паспорт {i}: рынки", settings["prediction_markets"]["phrases"] == old["prediction_markets"])
    check(f"паспорт {i}: поиск по сайтам", settings["ddgs"]["site_searches"] == old["site_searches"])
    check(f"паспорт {i}: bing", settings["bing"]["enabled"] == old["bing_news"])

print("реестр: загрузка по имени")
for name in sources.EXTRA_SOURCES + sources.CORE_SOURCES:
    module = sources.load_source(name)
    check(f"{name}: NAME и collect", module.NAME == name and callable(module.collect))
for bad in ("../evil", "os", "_private", "Rss", "", None, "nonexistent", "a.b", "rss "):
    try:
        sources.load_source(bad)
        check(f"недопустимое имя {bad!r}", False, "загрузилось")
    except sources.SourceLoadError:
        check(f"недопустимое имя {bad!r}", True)

print("реестр: явный список sources")
dummy = types.ModuleType("sources.dummy")
dummy.NAME = "dummy"
dummy.collect = lambda ctx: common.SourceResult(status=[("dummy", f"config={ctx.config}")])
wrong = types.ModuleType("sources.wrongname")
wrong.NAME = "other"
wrong.collect = lambda ctx: common.SourceResult()
raiser = types.ModuleType("sources.raiser")
raiser.NAME = "raiser"
raiser.collect = lambda ctx: (_ for _ in ()).throw(ValueError("boom " * 50))
notresult = types.ModuleType("sources.notresult")
notresult.NAME = "notresult"
notresult.collect = lambda ctx: {"records": []}
for module in (dummy, wrong, raiser, notresult):
    sys.modules[module.__name__] = module

passport = dict(FULL, sources=["rss", "dummy", "nonexistent", "gdelt", "raiser", "bing", "bing"],
                source_settings={"dummy": {"k": 1}})
chosen = sources.plan(passport, {})
check("порядок: сначала таблица v20, потом новые по списку",
      [n for n, _ in chosen] == ["rss", "bing", "dummy", "nonexistent", "raiser"], str([n for n, _ in chosen]))
check("bing из списка включён без bing_news", dict(sources.plan({"sources": ["bing"]}, {}))["bing"]["enabled"] is True)
check("настройки нового источника из source_settings", dict(chosen)["dummy"] == {"k": 1})
check("неперечисленные не запускаются", "pages" not in dict(chosen) and "launch_library" not in dict(chosen))
check("основные источники реестр пропускает", "gdelt" not in dict(chosen))
check("wanted по списку", sources.extras_wanted({"sources": ["rss"]}) and not sources.extras_wanted({"sources": ["gdelt"]})
      and not sources.extras_wanted({"sources": []}))

install_ddgs(True)
with offline():
    result, text = quiet(sources.collect_extra, passport, QUERIES, 30, EXCLUDE, MUST, TERMS, flags={})
statuses = dict(result.status)
check("новый источник отработал", statuses.get("dummy") == "config={'k': 1}", str(result.status))
check("нет файла: пропущен, запуск продолжается", statuses["nonexistent"].startswith("пропущен: источник не найден"),
      str(result.status))
check("сбой источника: статус и обрезка", statuses["raiser"] == "сбой: " + ("boom " * 50)[:120], statuses["raiser"])
check("после сбоя остальные работают", any(s[0].startswith("RSS") for s in result.status) and len(result.records) >= 1)
check("заголовок этапа напечатан", "RSS-ленты..." in text)

for module_name, expected in (("wrongname", "пропущен"), ("notresult", "сбой: источник вернул не SourceResult")):
    out, _ = quiet(sources.run_source, module_name, common.SourceContext())
    check(f"run_source {module_name}", out.status and out.status[0][1].startswith(expected), str(out.status))
out, _ = quiet(sources.run_source, "dummy", common.SourceContext(config={"z": 2}), "Метка")
check("run_source: результат источника как есть", out.status == [("dummy", "config={'z': 2}")])
out, text = quiet(sources.run_source, "raiser", common.SourceContext(), "Метка")
check("run_source: метка в статусе сбоя", out.status[0][0] == "Метка")

install_ddgs(True)
with offline():
    res, text = quiet(sources.collect_extra, {"site_searches": ["camera"], "rss_feeds": ["https://feed.example/ok"]}, QUERIES, 30, EXCLUDE, MUST, TERMS, flags={})
    res_on, text_on = quiet(sources.collect_extra, {"site_searches": ["camera"], "rss_feeds": ["https://feed.example/ok"]}, QUERIES, 30, EXCLUDE, MUST, TERMS,
                            flags={"ddgs": True})
check("ddgs без флага: пометка в статусе и нет строки со временем", ("ddgs", "выключен (включается флагом --ddgs)") in res.status and "ddgs: " not in text.replace("ddgs...", ""), text)
check("ddgs с флагом: строка со временем есть", "  ddgs: " in text_on and ("ddgs", "выключен (включается флагом --ddgs)") not in res_on.status)

print("реестр: пустые случаи")
res, _ = quiet(sources.collect_extra, {}, [], 30, [], [], [])
check("пустой паспорт даёт пустой результат", not res.records and not res.status and not res.documents)
res, _ = quiet(sources.collect_extra, {"sources": "rss"}, [], 30, [], [], [])
check("sources не списком игнорируется", not res.status)

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
