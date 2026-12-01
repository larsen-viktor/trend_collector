"""
Тесты sources/gdelt.py. Запуск из папки TrendCollector:  python tests\\test_gdelt.py
Сети нет: request_json заменяется заглушкой, одинаковой для v20 и нового модуля.
Сверяются: даты, подготовка запросов, статьи, timeline, архив, сбор по нескольким запросам, повтор при 429.
"""
import sqlite3
import sys
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import Checker, load_v20, no_sleep  # noqa: E402
import common  # noqa: E402
from sources import gdelt as gd  # noqa: E402

v20 = load_v20()
t = Checker()
no_sleep()

FIXED = datetime(2026, 11, 20, 10, 30, 5, tzinfo=timezone.utc)
v20.utc_now = lambda: FIXED
gd.utc_now = lambda: FIXED

CALLS = []
STATE = {}


def fake_request_json(url, retries=3, contact_wiki=False):
    CALLS.append(url)
    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    mode = params["mode"][0]
    query = params["query"][0]
    diag = {"url": url, "status": 200, "error": None, "body_preview": ""}
    if "FAILING" in query:
        return None, {"url": url, "status": 500, "error": "HTTP Error 500", "body_preview": ""}
    if "RATELIMIT" in query and mode == "ArtList":
        STATE[query] = STATE.get(query, 0) + 1
        if STATE[query] == 1:
            return None, {"url": url, "status": 429, "error": "HTTP Error 429", "body_preview": ""}
    if mode == "ArtList":
        articles = [
            {"title": "Camera maker announces new lens", "url": "https://news.example/a?utm_source=x", "domain": "news.example",
             "seendate": "20261118T080000Z", "language": "English", "sourcecountry": "United States"},
            {"title": "Mirrorless camera sales grow", "url": "https://www.other.org/b/", "domain": "other.org",
             "seendate": "20261119T090000Z", "language": "English", "sourcecountry": "Japan"},
            {"title": "Doorbell camera catches thief", "url": "https://sec.example/c", "domain": "sec.example", "seendate": "20261117T000000Z"},
            {"title": "Football results tonight", "url": "https://sport.example/d", "domain": "sport.example", "seendate": "20261117T000000Z"},
            {"title": "", "url": "https://empty.example/e", "domain": "empty.example"},
            {"title": "No url camera", "url": "", "domain": "x.example"},
            {"title": "Камера нового поколения", "url": "https://ru.example/f", "domain": "ru.example", "seendate": "20261116T000000Z", "language": "Russian"},
        ]
        if "NODATA" in query:
            return {}, diag
        return {"articles": articles + ([{"title": f"Camera {query[:5]}", "url": f"https://q.example/{abs(hash(query)) % 1000}", "domain": "q.example"}] if "UNIQUE" in query else [])}, diag
    if mode == "timelinevol":
        return {"timeline": [{"series": "Volume", "data": [{"date": "20261101T000000Z", "value": 0.0125}, {"date": "20261102T000000Z", "value": 0.02},
                                                        {"date": None, "value": 1}, {"date": "20261103T000000Z", "value": None}]}]}, diag
    if mode == "timelinetone":
        if "NOTONE" in query:
            return None, {"url": url, "status": 500, "error": "HTTP Error 500", "body_preview": ""}
        return {"timeline": [{"series": "Tone", "data": [{"date": "20261101T000000Z", "value": -1.5}]}]}, diag
    return {}, diag


v20.request_json = fake_request_json
gd.request_json = fake_request_json

# ---------- архив: БД для v20 и функции записи для нового модуля ----------
tmp = Path(tempfile.mkdtemp())
v20.DATA_DIR = tmp
v20.REPORT_DIR = tmp
v20.DB_FILE = tmp / "v20.db"
v20.init_database()
ART_ROWS = {}
TL_ROWS = {}


def archive_articles(records, topic, query, collected):
    inserted = 0
    for r in records:
        key = (common.make_id(r["url"], r["title"]), topic, query)
        if key not in ART_ROWS:
            ART_ROWS[key] = (key[0], topic, query, r["title"], r["title_norm"], r["url"], r["domain"], r["seen"],
                             r["language"], r["country"], "GDELT")
            inserted += 1
    return inserted


def archive_timeline(topic, query, rows):
    for r in rows:
        TL_ROWS[(topic, query, r["metric"], r["date"])] = (topic, query, r["metric"], r["date"], r["value"])


def run(func, *args, **kwargs):
    CALLS.clear()
    STATE.clear()
    result = func(*args, **kwargs)
    return result, list(CALLS)


def db_rows(table, columns):
    with sqlite3.connect(v20.DB_FILE) as db:
        return sorted(db.execute(f"SELECT {columns} FROM {table}").fetchall())


# ---------- 1. даты ----------
print("== gdelt_dates")
for days in (1, 30, 325):
    t.check(f"gdelt_dates {days}", gd.gdelt_dates(days), v20.gdelt_dates(days))

# ---------- 2. подготовка запроса ----------
print("== gdelt_safe_query")
QUERIES = ["UK election 5G", "US tariffs OR EU duties", '(Canon OR Nikon OR Sony) (camera OR lens)', '("computational photography" OR "AI camera")',
           '("Hugo Award" OR "Nebula Award") shortlist', '"science fiction" novels', "AI OR 5G", "AI 5G", "", None, "sourcelang:english camera",
           "(AI) funding", "camera OR OR lens", '("a b" OR "c d")']
for q in QUERIES:
    t.check(f"gdelt_safe_query {q!r}", gd.gdelt_safe_query(q), v20.gdelt_safe_query(q))
t.check("короткие слова убраны, остаётся поисковый термин", gd.gdelt_safe_query("UK election 5G"), "election")
t.check("пустая строка, если терминов не осталось", gd.gdelt_safe_query("AI 5G"), "")
t.check("скобки без пробелов внутри", gd.gdelt_safe_query('(Canon OR Nikon) (camera OR lens)'), "(Canon OR Nikon) (camera OR lens)")

# ---------- 3. статьи ----------
print("== collect_gdelt_articles")
EXCL, MUST = ["doorbell"], [["camera", "камер"]]
cases = [
    ("с фильтрами", ("topic", "camera", 30, 250, EXCL, MUST), dict(label="основной")),
    ("без фильтров", ("topic", "camera lens", 30, 250), dict()),
    ("maxrecords больше 250", ("topic", "camera", 30, 1000, EXCL, MUST), dict(label="x")),
    ("maxrecords 0", ("topic", "camera", 30, 0, EXCL, MUST), dict(label="x")),
    ("нет данных", ("topic", "NODATA camera", 30, 250, EXCL, MUST), dict()),
    ("ошибка запроса", ("topic", "FAILING camera", 30, 250, EXCL, MUST), dict()),
]
for name, args, kw in cases:
    exp, exp_calls = run(v20.collect_gdelt_articles, *args, **kw)
    got, got_calls = run(gd.collect_gdelt_articles, *args, archive=archive_articles, **kw)
    t.check(f"{name}: адрес запроса", got_calls, exp_calls)
    t.check(f"{name}: набор полей", sorted(got), sorted(exp))
    for key in sorted(exp):
        t.check(f"{name}: поле {key}", got[key], exp[key])
got, _ = run(gd.collect_gdelt_articles, "topic", "camera", 30, 250, EXCL, MUST)
t.check("без archive запись не делается (inserted=0)", got["archive_inserted"], 0)
exp, _ = run(v20.collect_gdelt_articles, "topic", "camera", 30, 250, EXCL, MUST)
got, _ = run(gd.collect_gdelt_articles, "topic", "camera", 30, 250, EXCL, MUST, archive=archive_articles)
t.check("повтор: в архив ничего нового (оба)", (exp["archive_inserted"], got["archive_inserted"]), (0, 0))
exp_rows = [r[:11] for r in db_rows("articles", "id, topic, query, title, title_norm, url, domain, seen, language, country, source, collected")]
t.check("содержимое архива совпадает с базой v20", sorted(ART_ROWS.values()), exp_rows)
res, _ = run(gd.collect_gdelt_articles, "t", "camera", 30, 250, EXCL, MUST)
t.check("фильтры работают: 3 записи, 1 исключена, 1 не по теме", (len(res["records"]), res["excluded"], res["off_topic"]), (3, 1, 1))
t.check("статьи без заголовка или ссылки пропущены, но посчитаны как полученные", res["received"], 7)

# ---------- 4. timeline ----------
print("== collect_gdelt_timeline")
for tone in (False, True):
    for q in ("camera", "NOTONE camera", "FAILING camera"):
        exp, exp_calls = run(v20.collect_gdelt_timeline, "topic", q, 30, tone)
        got, got_calls = run(gd.collect_gdelt_timeline, "topic", q, 30, tone, archive=archive_timeline)
        t.check(f"timeline tone={tone} {q}: строки и диагностика", got, exp)
        t.check(f"timeline tone={tone} {q}: адреса", got_calls, exp_calls)
exp_tl = db_rows("gdelt_timeline", "topic, query, metric, date, value")
t.check("timeline: содержимое архива совпадает с базой v20", sorted(TL_ROWS.values()), exp_tl)
rows, _ = run(gd.collect_gdelt_timeline, "t", "camera", 30)
t.check("timeline: точки без даты или значения отброшены", [r["date"] for r in rows[0]], ["20261101T000000Z", "20261102T000000Z"])

# ---------- 5. сбор по нескольким запросам ----------
print("== collect_source_gdelt / collect(ctx)")
queries = [
    {"label": "основной", "lang": "en", "query": '"camera" UNIQUEONE'},
    {"label": "бренды", "lang": "en", "query": "(Canon OR Nikon) camera", "gdelt_sourcelang": "english"},
    {"label": "выключен", "lang": "en", "query": "camera lens", "gdelt": False},
    {"label": "только короткие", "lang": "en", "query": "AI 5G"},
    {"label": "лимит", "lang": "en", "query": "RATELIMIT camera"},
]
context = {"topic": "topic", "days": 30, "queries": queries, "max_records": 250, "tone": True,
           "exclude_terms": EXCL, "must_have": MUST}
exp, exp_calls = run(v20.collect_source_gdelt, context)
got, got_calls = run(gd.collect_source_gdelt, dict(context, archive_articles=archive_articles, archive_timeline=archive_timeline))
t.check("collect_source_gdelt: адреса запросов (в т.ч. повтор после 429)", got_calls, exp_calls)
t.check("collect_source_gdelt: весь результат", got, exp)
t.check("повтор после 429 действительно был", sum("RATELIMIT" in u for u in exp_calls if "ArtList" in u), 2)
t.check("запрос с gdelt=false не отправлялся", any("lens" in urllib.parse.unquote(u) and "camera+lens" in u for u in exp_calls), False)
t.check("дубль по ссылке склеен между запросами", len({r["url"] for r in got["gdelt"]["records"]}), len(got["gdelt"]["records"]))

all_off = dict(context, queries=[{"label": "x", "lang": "en", "query": "camera", "gdelt": False}])
t.check("все запросы gdelt=false: пустой результат как у v20", run(gd.collect_source_gdelt, all_off)[0], run(v20.collect_source_gdelt, all_off)[0])

ctx = common.SourceContext(days=30, queries=queries, exclude_terms=EXCL, must_have=MUST,
                           config={"topic": "topic", "max_records": 250, "tone": True})
result, calls = run(gd.collect, ctx)
t.check("collect: адреса запросов", calls, exp_calls)
def without_archive(full):
    """archive_inserted зависит от того, что уже лежит в архиве (в этом тесте оба архива уже заполнены), поэтому не сравниваем."""
    copy = {k: v for k, v in full.items()}
    copy["gdelt"] = {k: v for k, v in full["gdelt"].items() if k != "archive_inserted"}
    return copy


t.check("collect: details['gdelt'] совпадает с v20 (кроме archive_inserted)", without_archive(result.details["gdelt"]), without_archive(exp))
normalized = [v20.normalize_article_record(r, "gdelt", collected_at="X") for r in exp["gdelt"]["records"]]
t.check("collect: записи как у v20 после нормализации",
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["source_id"], r["domain"], r["language"], r["country"]) for r in result.records],
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["source_id"], r["domain"], r["language"], r["country"]) for r in normalized])
t.check("collect: все записи проходят validate_record", [common.validate_record(r) for r in result.records], [[] for _ in result.records])
t.check("collect: статус на каждый выполненный запрос", [s[0] for s in result.status], [f"GDELT: {q['label']}" for q in queries if q.get("gdelt", True) and q["label"] != "только короткие"])
t.check("collect: без запросов пустой результат", gd.collect(common.SourceContext()).records, [])
t.check("константы совпадают с v20", (gd.GDELT_URL, gd.GDELT_PAUSE, gd.GDELT_RETRIES, gd.GDELT_QUERY_PAUSE),
        (v20.GDELT_URL, v20.GDELT_PAUSE, v20.GDELT_RETRIES, v20.GDELT_QUERY_PAUSE))
t.finish()
