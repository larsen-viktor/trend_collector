"""
tests/test_archive.py: archive.py сверяется с trend_collector_v20.py. Настоящие сборщики v20 (GDELT, Google News,
Wikipedia) и новые источники с функциями записи из archive.callbacks() работают на одних заглушках сети (без сети,
без пауз) и пишут в две разные базы; содержимое всех четырёх таблиц и числа новых записей должны совпасть.
Отдельно: схема таблиц, достройка старой базы, повторная запись, пустые данные, закрытие соединений.
"""

import contextlib
import importlib.util
import sqlite3
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import archive
import common
from sources import gdelt, google_news, wikipedia

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
TABLES = ("articles", "gdelt_timeline", "news_rss", "wiki_views")

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


def dump(db_file):
    out = {}
    with contextlib.closing(sqlite3.connect(db_file)) as db:
        for table in TABLES:
            out[table] = sorted(db.execute(f"SELECT * FROM {table}"), key=lambda r: tuple(str(x) for x in r))
    return out


def schema(db_file):
    with contextlib.closing(sqlite3.connect(db_file)) as db:
        return {t: [tuple(r[1:]) for r in db.execute(f"PRAGMA table_info({t})")] for t in TABLES}, \
            sorted(r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))


# ---------------- данные заглушек ----------------

GDELT_ARTICLES = {"articles": [
    {"title": "Camera sales rise", "url": "https://a.example/1", "domain": "a.example", "seendate": "20261105T100000Z",
     "language": "English", "sourcecountry": "US"},
    {"title": "Lens prices fall", "url": "https://b.example/2", "domain": "b.example", "seendate": "20261106T100000Z",
     "language": "English", "sourcecountry": "UK"},
    {"title": "Football lottery news", "url": "https://c.example/3", "domain": "c.example", "seendate": "20261107T100000Z",
     "language": "English", "sourcecountry": "US"},
    {"title": "Weather report", "url": "https://d.example/4", "domain": "d.example", "seendate": "20261107T100000Z"},
    {"title": "Камеры подешевели", "url": "https://e.example/5", "domain": "e.example", "seendate": "20261108T100000Z",
     "language": "Russian", "sourcecountry": "RU"},
    {"title": "Camera sales rise", "url": "https://a.example/1", "domain": "a.example", "seendate": "20261105T100000Z"},
    {"title": "", "url": "https://x.example/6"},
]}
GDELT_TIMELINE = {"timeline": [{"data": [{"date": "20261101T000000Z", "value": 1.5}, {"date": "20261102T000000Z", "value": 2},
                                         {"date": "20261103T000000Z", "value": None}, {"date": None, "value": 3}]}]}
GNEWS_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Google News</title>
<item><title>Camera sales rise - Reuters</title><link>https://news.google.com/rss/articles/CBMiAAA?oc=5</link>
<description>&lt;a href="x"&gt;Camera sales rise&lt;/a&gt;&amp;nbsp;&amp;nbsp;Reuters</description>
<pubDate>Tue, 17 Nov 2026 08:00:00 GMT</pubDate><source url="https://reuters.com">Reuters</source></item>
<item><title>Lens makers cut prices - BBC</title><link>https://news.google.com/rss/articles/CBMiBBB?oc=5</link>
<description>Lens makers cut prices after weak demand in the camera market.</description>
<pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate><source url="https://bbc.co.uk">BBC</source></item>
<item><title>Football camera gossip - X</title><link>https://news.google.com/rss/articles/CBMiCCC?oc=5</link>
<description>football</description><pubDate>Mon, 16 Nov 2026 09:00:00 GMT</pubDate><source url="https://x.org">X</source></item>
</channel></rss>"""
WIKI = {"items": [{"timestamp": "2026110100", "views": 10}, {"timestamp": "2026110200", "views": 20}]}


def fake_json(url, retries=3, contact_wiki=False):
    if "gdeltproject" in url:
        return (GDELT_TIMELINE if "mode=timeline" in url else GDELT_ARTICLES), {"status": 200, "error": None}
    if "pageviews" in url:
        return WIKI, {"status": 200, "error": None}
    return None, {"status": 404, "error": "x"}


def fake_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    return GNEWS_FEED, {"status": 200, "error": None}


def silent(func, *args, **kwargs):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def offline(db_v20, db_new):
    stack = ExitStack()
    for module, name, value in ((v20, "request_json", fake_json), (v20, "request_text", fake_text), (v20, "utc_now", lambda: FROZEN),
                                (v20, "iso_now", lambda: FROZEN.isoformat()), (v20, "DB_FILE", db_v20), (common, "DB_FILE", db_new),
                                (gdelt, "request_json", fake_json), (gdelt, "utc_now", lambda: FROZEN),
                                (gdelt, "iso_now", lambda: FROZEN.isoformat()),
                                (google_news, "request_text", fake_text), (google_news, "utc_now", lambda: FROZEN),
                                (google_news, "iso_now", lambda: FROZEN.isoformat()),
                                (wikipedia, "request_json", fake_json), (wikipedia, "utc_now", lambda: FROZEN)):
        stack.enter_context(mock.patch.object(module, name, value))
    stack.enter_context(mock.patch.object(time, "sleep", lambda s: None))
    return stack


# v20 не закрывает соединения с базой, на Windows его файлы заняты до конца процесса: очистка папки без падения
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    db_v20, db_new = tmp / "v20.db", tmp / "new.db"

    print("archive: схема и достройка старой базы")
    data_dir, report_dir = tmp / "data", tmp / "reports"
    with mock.patch.object(v20, "DATA_DIR", data_dir), mock.patch.object(v20, "REPORT_DIR", report_dir), \
            mock.patch.object(v20, "DB_FILE", db_v20), mock.patch.object(common, "DATA_DIR", tmp / "data2"), \
            mock.patch.object(common, "REPORT_DIR", tmp / "reports2"), mock.patch.object(common, "DB_FILE", db_new):
        v20.init_database()
        archive.init_database()
        check("папки созданы", (tmp / "data2").is_dir() and (tmp / "reports2").is_dir() and data_dir.is_dir())
        check("схема новой базы совпадает с v20", schema(db_v20) == schema(db_new))
        v20.init_database()
        archive.init_database()
        check("повторный запуск ничего не ломает", schema(db_v20) == schema(db_new))

        old_a, old_b = tmp / "old_v20.db", tmp / "old_new.db"
        for path in (old_a, old_b):   # старая база: без title_norm и description
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE articles (id TEXT, topic TEXT, query TEXT, title TEXT, url TEXT, domain TEXT, seen TEXT,"
                           " language TEXT, country TEXT, source TEXT, collected TEXT, PRIMARY KEY (id, topic, query))")
                db.execute("CREATE TABLE news_rss (id TEXT, topic TEXT, query TEXT, title TEXT, link TEXT, source TEXT, published TEXT,"
                           " collected TEXT, PRIMARY KEY (id, topic, query))")
                db.execute("INSERT INTO articles (id, topic, query, title) VALUES ('1', 't', 'q', 'old title')")
        with mock.patch.object(v20, "DB_FILE", old_a):
            v20.init_database()
        archive.init_database(old_b)
        check("старая база достроена как в v20", schema(old_a) == schema(old_b))
        with contextlib.closing(sqlite3.connect(old_b)) as db:
            check("старые данные сохранены", db.execute("SELECT title, title_norm FROM articles").fetchall() == [("old title", None)])

    print("archive: запись через сборщики")
    db_v20, db_new = tmp / "v20_run.db", tmp / "new_run.db"   # чистые базы под новый раздел (старые файлы удалять нельзя: см. выше)
    with mock.patch.object(v20, "DATA_DIR", data_dir), mock.patch.object(v20, "REPORT_DIR", report_dir), \
            mock.patch.object(common, "DATA_DIR", tmp / "data2"), mock.patch.object(common, "REPORT_DIR", tmp / "reports2"), \
            offline(db_v20, db_new):
        v20.init_database()
        archive.init_database()
        cb = archive.callbacks()
        check("четыре функции для источников", set(cb) == {"archive", "archive_articles", "archive_timeline", "archive_views"})
        for round_no in (1, 2, 3):
            topic, query = ("camera", "camera sales") if round_no < 3 else ("lens", "lens prices")
            exclude, must = ["lottery"], [["camera", "lens", "камер"]]
            a = silent(v20.collect_gdelt_articles, topic, query, 30, 250, exclude, must, "main")
            b = silent(gdelt.collect_gdelt_articles, topic, query, 30, 250, exclude, must, "main", archive=cb["archive_articles"])
            check(f"GDELT, проход {round_no}: число новых", a["archive_inserted"] == b["archive_inserted"], f"{a['archive_inserted']} {b['archive_inserted']}")
            check(f"GDELT, проход {round_no}: записи", a["records"] == b["records"])
            a = silent(v20.collect_gdelt_timeline, topic, query, 30, False)
            b = silent(gdelt.collect_gdelt_timeline, topic, query, 30, False, archive=cb["archive_timeline"])
            check(f"timeline, проход {round_no}: данные", a == b)
            a = silent(v20.collect_google_news, topic, query, 20, exclude, must, "en", "main")
            b = silent(google_news.collect_google_news, topic, query, 20, exclude, must, "en", "main", archive=cb["archive"])
            check(f"Google News, проход {round_no}: число новых", a["archive_inserted"] == b["archive_inserted"], f"{a['archive_inserted']} {b['archive_inserted']}")
            check(f"Google News, проход {round_no}: записи", [r["id"] for r in a["records"]] == [r["id"] for r in b["records"]])
            a = silent(v20.collect_wikipedia, topic, ["Canon", "Nikon"], 30)
            b = silent(wikipedia.collect_wikipedia, topic, ["Canon", "Nikon"], 30, archive=cb["archive_views"])
            check(f"Wikipedia, проход {round_no}: ряды", a == b)
        dump_a, dump_b = dump(db_v20), dump(db_new)
        for table in TABLES:
            check(f"таблица {table}: содержимое совпадает с v20", dump_a[table] == dump_b[table],
                  f"\n   v20: {dump_a[table][:3]}\n   new: {dump_b[table][:3]}")
        check("базы содержательные", all(len(dump_b[t]) > 0 for t in TABLES) and len(dump_b["articles"]) >= 6, str({t: len(dump_b[t]) for t in TABLES}))
        check("повторный проход не дублирует (articles)", len(dump_b["articles"]) == len({(r[0], r[1], r[2]) for r in dump_b["articles"]}))

    print("archive: прямые вызовы")
    direct = tmp / "direct.db"
    archive.init_database(direct)
    rec = {"id": "i1", "title": "T", "title_norm": "t", "link": "https://l", "source": "S", "published": "20261101", "description": "D",
           "url": "https://l", "domain": "d", "seen": "x", "language": "en", "country": "US"}
    check("пустые списки", archive.save_news([], "t", "q", "now", direct) == 0 and archive.save_articles([], "t", "q", "now", direct) == 0)
    check("новая запись: 1", archive.save_news([rec], "t", "q", "now", direct) == 1)
    check("повтор: 0", archive.save_news([rec], "t", "q", "now", direct) == 0)
    check("другой запрос: 1", archive.save_news([rec], "t", "q2", "now", direct) == 1)
    check("дубль внутри одного вызова: 1", archive.save_articles([rec, dict(rec)], "t", "q", "now", direct) == 1)
    archive.save_timeline("t", "q", [], direct)
    archive.save_timeline("t", "q", [{"metric": "m", "date": "d", "value": 1.0}], direct)
    archive.save_timeline("t", "q", [{"metric": "m", "date": "d", "value": 2.0}], direct)
    archive.save_wiki_views("t", "A", [{"date": "20261101", "views": 1}], direct)
    archive.save_wiki_views("t", "A", [{"date": "20261101", "views": 5}], direct)
    with contextlib.closing(sqlite3.connect(direct)) as db:
        check("точки ряда перезаписываются", db.execute("SELECT value FROM gdelt_timeline").fetchall() == [(2.0,)])
        check("просмотры перезаписываются", db.execute("SELECT views FROM wiki_views").fetchall() == [(5,)])
    direct.unlink()   # соединения закрыты: файл можно удалить
    check("файл базы освобождён", not direct.exists())

    print("archive: источники с функциями записи из callbacks()")
    reg = tmp / "reg.db"
    with mock.patch.object(common, "DATA_DIR", tmp / "data3"), mock.patch.object(common, "REPORT_DIR", tmp / "reports3"), \
            mock.patch.object(common, "DB_FILE", reg), offline(db_v20, reg):
        archive.init_database()
        cfg = dict(archive.callbacks(), topic="camera", max_records=250)
        ctx = common.SourceContext(days=30, queries=[{"label": "main", "lang": "en", "query": "camera sales"}], exclude_terms=["lottery"],
                                   must_have=[["camera", "lens", "камер"]], config=cfg)
        silent(gdelt.collect, ctx)
        silent(google_news.collect, ctx) if hasattr(google_news, "collect") else None
        with contextlib.closing(sqlite3.connect(reg)) as db:
            check("GDELT через collect(ctx) пишет в архив", db.execute("SELECT COUNT(*) FROM articles").fetchone()[0] >= 3)
            check("timeline через collect(ctx) пишет в архив", db.execute("SELECT COUNT(*) FROM gdelt_timeline").fetchone()[0] >= 2)

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
