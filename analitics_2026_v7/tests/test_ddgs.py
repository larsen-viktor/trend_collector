"""
tests/test_ddgs.py: sources/ddgs.py сверяется с trend_collector_v20.py на подставной библиотеке ddgs
(без сети, без пауз): записи, статусы, лимиты запросов и результатов, сбои запросов, отсутствие библиотеки.
"""

import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import ddgs as new

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

RESULTS = [
    {"title": "Camera <b>review</b>", "href": "https://www.site.com/r?utm_source=x", "body": "Great camera, 24 MP."},
    {"title": "Alt key url", "url": "https://alt.org/p", "body": "uses url key"},
    {"title": "", "href": "https://empty.org", "body": "no title"},
    {"title": "No link", "href": "ftp://x", "body": "bad link"},
    {"title": "Football camera", "href": "https://f.org/1", "body": "football fans"},
    {"title": "Lens only", "href": "https://l.org/1", "body": "lens"},
]

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


calls = []


class FakeDDGS:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def text(self, query, max_results=10):
        calls.append((query, max_results))
        if "fail" in query:
            raise RuntimeError("Ratelimit " * 30)
        return RESULTS if "empty" not in query else []


def install(kind):
    """kind: 'ddgs' (новая библиотека), 'old' (duckduckgo_search), 'none' (нет ни одной)."""
    for name in ("ddgs", "duckduckgo_search"):
        sys.modules.pop(name, None)
    fake = types.ModuleType("x")
    fake.DDGS = FakeDDGS
    sys.modules["ddgs"] = fake if kind == "ddgs" else None
    sys.modules["duckduckgo_search"] = fake if kind == "old" else None


def run(module, queries, exclude=None, must=None, kind="ddgs"):
    del calls[:]
    sleeps = []
    install(kind)
    saved = module.time.sleep
    module.time.sleep = sleeps.append
    try:
        out = module.collect_ddgs(queries, exclude, must)
    finally:
        module.time.sleep = saved
    return out, list(calls), sleeps


cases = [
    ("один запрос", ["site:a.com camera"], {}),
    ("семь запросов, берутся пять", [f"q{i}" for i in range(7)], {}),
    ("exclude", ["camera"], {"exclude": ["football"]}),
    ("must_have", ["camera"], {"must": [["camera"]]}),
    ("сбой и пустая выдача", ["fail me", "empty", "camera"], {}),
    ("старая библиотека", ["camera"], {"kind": "old"}),
    ("библиотеки нет", ["camera"], {"kind": "none"}),
    ("длинный запрос", ["x" * 80], {}),
]
for name, queries, kw in cases:
    a, b = run(v20, queries, **kw), run(new, queries, **kw)
    for j, what in enumerate(("результат", "обращения к библиотеке", "паузы")):
        check(f"{name}: {what}", a[j] == b[j], f"\n   v20: {a[j]}\n   new: {b[j]}")

(records, status), made, sleeps = run(new, ["camera"])
check("заголовок очищен от тегов", records[0]["title"] == "Camera review", records[0]["title"])
check("ключ url принимается", any(r["link"] == "https://alt.org/p" for r in records))
check("источник = домен без www", records[0]["source"] == "site.com")
check("даты нет", all(r["published"] == "" for r in records))
check("лимит результатов 10", made == [("camera", 10)])
check("пауза после запроса", sleeps == [new.REQUEST_PAUSE])
check("ошибка обрезана", len(run(new, ["fail"])[0][1][0][1]) < 120)

print("ddgs: collect(ctx)")
install("ddgs")
saved = new.time.sleep
new.time.sleep = lambda s: None
try:
    res = new.collect(common.SourceContext(days=30, config={}))
    check("без запросов пусто", not res.records and not res.status)
    res = new.collect(common.SourceContext(days=30, config={"site_searches": ["camera", "", None]}))
    check("без флага: выключен", not res.records and res.status == [("ddgs", "выключен (включается флагом --ddgs)")], str(res.status))
    res = new.collect(common.SourceContext(days=30, config={"site_searches": ["camera"]}, flags={"ddgs": True}))
    check("с флагом: записи в общем формате", len(res.records) == 4 and
          all(r["source_id"] == "ddgs" and r["record_type"] == "publication" for r in res.records), str(len(res.records)))
    for r in res.records:
        common.validate_record(r)
    install("none")
    res = new.collect(common.SourceContext(days=30, config={"site_searches": ["camera"]}, flags={"ddgs": True}))
    check("без библиотеки: статус", res.status == [("ddgs", "пропущен: библиотека не установлена (pip install ddgs)")])
finally:
    new.time.sleep = saved
    install("none")

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
