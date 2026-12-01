"""
tests/test_wikipedia.py: sources/wikipedia.py сверяется с trend_collector_v20.py на заглушке ответов
(без сети, без пауз). Сравниваются: найденные кандидаты, ряды просмотров, диагностика, адреса запросов
(в том числе период и флаг contact_wiki), записи в архив (v20 пишет в SQLite, новый модуль вызывает функцию).
"""

import importlib.util
import sqlite3
import sys
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import wikipedia as new

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

SEARCH_ANSWER = {"query": {"search": [{"title": "Alpha"}, {"title": "Beta page"}, {"title": "Gamma"}]}}


def views_answer(*pairs):
    return {"items": [{"timestamp": f"{d}00", "views": v} for d, v in pairs]}


PAGEVIEWS = {
    "Alpha": views_answer(("20260901", 10), ("20260902", 20), ("20260903", 0)),
    "Beta_page": views_answer(("20260901", 5)),
    "Empty": {"items": []},
    "Cyrillic_Тест": views_answer(("20260905", 7)),
}

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


class Stub:
    """Заглушка request_json: пишет вызовы, отдаёт ответы по адресу."""
    def __init__(self):
        self.calls = []

    def __call__(self, url, retries=3, contact_wiki=False):
        self.calls.append((url, retries, contact_wiki))
        if "list=search" in url:
            if "srsearch=broken" in url:
                return None, {"url": url, "status": 500, "error": "boom"}
            return SEARCH_ANSWER, {"url": url, "status": 200, "error": None}
        for key, data in PAGEVIEWS.items():
            if f"/user/{urllib.parse.quote(key, safe='')}/" in url:
                return data, {"url": url, "status": 200, "error": None}
        return None, {"url": url, "status": 404, "error": "HTTP Error 404"}


def run_v20(topic, titles, days):
    stub = Stub()
    sleeps = []
    db = Path(tempfile.mkdtemp()) / "t.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE wiki_views (topic TEXT, article TEXT, date TEXT, views INTEGER, "
                    "PRIMARY KEY (topic, article, date))")
    saved = (v20.request_json, v20.utc_now, v20.DB_FILE, v20.time.sleep)
    v20.request_json, v20.utc_now, v20.DB_FILE = stub, (lambda: FROZEN), db
    v20.time.sleep = lambda s: sleeps.append(s)
    try:
        wiki, diag = v20.collect_wikipedia(topic, titles, days)
    finally:
        v20.request_json, v20.utc_now, v20.DB_FILE, v20.time.sleep = saved
    with sqlite3.connect(db) as con:
        rows = sorted(con.execute("SELECT topic, article, date, views FROM wiki_views"))
    return wiki, diag, stub.calls, rows, sleeps


def run_new(topic, titles, days):
    stub = Stub()
    sleeps = []
    archived = []
    saved = (new.request_json, new.utc_now, new.time.sleep)
    new.request_json, new.utc_now = stub, (lambda: FROZEN)
    new.time.sleep = lambda s: sleeps.append(s)
    try:
        wiki, diag = new.collect_wikipedia(topic, titles, days,
                                           archive=lambda t, a, pts: archived.append((t, a, pts)))
    finally:
        new.request_json, new.utc_now, new.time.sleep = saved
    rows = sorted((t, a, p["date"], p["views"]) for t, a, pts in archived for p in pts)
    return wiki, diag, stub.calls, rows, sleeps


print("wikipedia: поиск кандидатов")
for topic in ("space", "broken"):
    stub = Stub()
    saved = (v20.request_json, new.request_json)
    v20.request_json = new.request_json = stub
    try:
        a, b = v20.search_wikipedia(topic), new.search_wikipedia(topic)
    finally:
        v20.request_json, new.request_json = saved
    check(f"search {topic}: результат", a == b, f"{a} != {b}")
    check(f"search {topic}: запросы", stub.calls[0] == stub.calls[1], str(stub.calls))
    check(f"search {topic}: contact_wiki", all(c[2] for c in stub.calls))
check("search: сбой даёт пустой список", a == [] and b == [])
check("search: три кандидата в заглушке", len(SEARCH_ANSWER["query"]["search"]) == 3)

print("wikipedia: Pageviews")
cases = [
    ("t1", ["Alpha", "Beta page"], 30),
    ("t2", ["Alpha", "Missing", "Beta page"], 90),
    ("t3", ["Empty"], 7),
    ("t4", ["Cyrillic_Тест"], 14),
    ("t5", [], 30),
]
for topic, titles, days in cases:
    a, b = run_v20(topic, titles, days), run_new(topic, titles, days)
    for i, what in enumerate(("ряды", "диагностика", "запросы", "архив", "паузы")):
        check(f"{topic}: {what}", a[i] == b[i], f"\n   v20: {a[i]}\n   new: {b[i]}")

wiki, diag, calls, rows, sleeps = run_new("t1", ["Alpha", "Beta page"], 30)
check("период: начало = сегодня минус days", "/daily/20261021/20261118" in calls[0][0], calls[0][0])
check("запрос идёт с contact_wiki", all(c[2] for c in calls))
check("пауза после каждой удачной статьи", sleeps == [new.WIKI_PAUSE] * 2, str(sleeps))
check("ряд Alpha", wiki["Alpha"][1] == {"date": "20260902", "views": 20})

print("wikipedia: collect(ctx)")
ctx = common.SourceContext(days=30, config={"topic": "t", "titles": []})
res = new.collect(ctx)
check("без статей пустой результат", not res.records and not res.status and not res.details)

archived = []
saved = (new.request_json, new.utc_now, new.time.sleep)
new.request_json, new.utc_now, new.time.sleep = Stub(), (lambda: FROZEN), (lambda s: None)
try:
    ctx = common.SourceContext(days=30, config={"topic": "t", "titles": ["Alpha", "Missing", " ", 5],
                                                "archive_views": lambda t, a, p: archived.append(a)})
    res = new.collect(ctx)
finally:
    new.request_json, new.utc_now, new.time.sleep = saved
check("collect: записей нет", res.records == [])
check("collect: статусы", res.status == [("Wikipedia: Alpha", "3 дней, просмотров 30"),
                                          ("Wikipedia: Missing", "нет данных")], str(res.status))
check("collect: ряды в details", list(res.details["wikipedia"]["wiki"]) == ["Alpha"])
check("collect: диагностика по каждой статье", len(res.details["wikipedia"]["diagnostics"]) == 2)
check("collect: архив только по найденным", archived == ["Alpha"])
check("collect: as_dict совместим", set(res.as_dict()) == {"records", "documents", "schedule", "markets", "status"})

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
