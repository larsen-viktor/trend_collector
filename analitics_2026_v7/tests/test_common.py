"""
Тесты common.py. Запуск из папки TrendCollector:  python tests/test_common.py
Сверяют поведение common.py с trend_collector_v20.py (положи его рядом с main.py или в папку выше).
"""
import http.server
import importlib.util
import socketserver
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import common  # noqa: E402


def load_v20():
    for path in (ROOT / "trend_collector_v20.py", ROOT.parent / "trend_collector_v20.py"):
        if path.exists():
            spec = importlib.util.spec_from_file_location("v20", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise SystemExit("trend_collector_v20.py не найден: положи его рядом с common.py")


v20 = load_v20()
failed = 0
checked = 0


def same(name, got, expected):
    global failed, checked
    checked += 1
    if got != expected:
        failed += 1
        print(f"  ОШИБКА {name}: common={got!r} v20={expected!r}")


def section(title):
    print("==", title)


# ---------- 1. чистые функции: те же входы, те же выходы ----------
section("текст, ссылки, даты")
titles = ["  Sony &amp; Canon <b>launch</b> new cameras - Reuters ", "Hello, World!!  ", "", "Ёж и ёлка: ‘тест’"]
for t in titles:
    same(f"clean_text {t!r}", common.clean_text(t), v20.clean_text(t))
    same(f"normalize_title {t!r}", common.normalize_title(t), v20.normalize_title(t))
for t, s in [("Camera news - Reuters", "Reuters"), ("Camera news — Reuters ", "reuters"), ("No suffix", "BBC"), ("x", "")]:
    same(f"strip_source_suffix {t!r}", common.strip_source_suffix(t, s), v20.strip_source_suffix(t, s))
urls = ["https://www.Example.com/a/b/?utm_source=x&b=2&a=1&fbclid=zzz", "http://x.org/path/", "", "https://news.google.com/rss/articles/CBMi?oc=5"]
for u in urls:
    same(f"clean_url {u!r}", common.clean_url(u), v20.clean_url(u))
    same(f"make_id {u!r}", common.make_id(u, "Some Title"), v20.make_id(u, "Some Title"))
same("make_id без ссылки", common.make_id("", "Title Only"), v20.make_id("", "Title Only"))
for v in ["20261119093127", "20261119", "", None, "2026"]:
    same(f"fmt_day {v!r}", common.fmt_day(v), v20.fmt_day(v))
for v in ["Photography Trends 2026", "Вино: Грузия!", "", "***"]:
    same(f"safe_filename {v!r}", common.safe_filename(v), v20.safe_filename(v))
for v in ["Wed, 18 Nov 2026 08:00:00 GMT", "Wed, 18 Nov 2026 08:00:00 +0300", "garbage", "", None]:
    same(f"parse_pubdate {v!r}", common.parse_pubdate(v), v20.parse_pubdate(v))
for v in ["Wed, 18 Nov 2026 08:00:00 GMT", "2026-11-18T08:00:00Z", "2026-11-18T08:00:00+03:00", "2026-11-18", "garbage", ""]:
    same(f"parse_date_any {v!r}", common.parse_date_any(v), v20._feed_date(v))
for rec in [{"published_at": "20261118093000"}, {"published_at": "20261118"}, {"published_at": ""}, {"published_at": "bad"}, {}]:
    same(f"record_day {rec!r}", common.record_day(rec), v20.record_day(rec))
same("STOPWORDS", common.STOPWORDS, v20.STOPWORDS)
same("USER_AGENT", common.USER_AGENT, v20.USER_AGENT)
same("ARTICLE_UA", common.ARTICLE_UA, v20.ARTICLE_UA)
same("TRACKING_PARAMS", common.TRACKING_PARAMS, v20.TRACKING_PARAMS)

# ---------- 2. формат записи ----------
section("формат записи")
fixed = "2026-11-20T00:00:00+00:00"
samples = [
    ({"id": "abc", "title": "T1", "link": "https://www.x.com/a", "source": "X", "published": "20261118080000",
      "description": "D", "title_norm": "t1", "description_status": "TITLE_DUPLICATE", "query_label": "основной"}, "google_news"),
    ({"title": "T2", "url": "https://y.org/b", "domain": "y.org", "seen": "20261117000000", "language": "English", "country": "US"}, "gdelt"),
    ({"title": "T3", "link": "", "full_text": "text " * 50, "source": ""}, "rss"),
]
for record, source_id in samples:
    got = common.normalize_article_record(record, source_id, collected_at=fixed)
    exp = v20.normalize_article_record(record, source_id, collected_at=fixed)
    same(f"normalize_article_record {source_id}", got, exp)
rec = common.make_record("rss", "Sony unveils camera", url="https://www.example.com/p?utm_x=1", published="20261118080000",
                         description="About the camera", source_name="Example", query_label="основной", collected_at=fixed)
exp = v20.normalize_article_record({"title": "Sony unveils camera", "link": "https://www.example.com/p?utm_x=1",
                                    "published": "20261118080000", "description": "About the camera", "source": "Example",
                                    "query_label": "основной", "id": None, "full_text": "", "language": "", "country": "",
                                    "description_status": "", "domain": ""}, "rss", collected_at=fixed)
same("make_record == v20 по всем полям, кроме provider_record",
     {k: v for k, v in rec.items() if k != "metadata"}, {k: v for k, v in exp.items() if k != "metadata"})
same("make_record: record_id считается от ссылки", rec["record_id"], v20.make_id("https://www.example.com/p?utm_x=1", "Sony unveils camera"))
same("make_record проходит validate_record", common.validate_record(rec), [])

section("validate_record")
cases = [
    ("пустая запись", {}, True),
    ("пустой title", {**rec, "title": " "}, True),
    ("плохой url", {**rec, "url": "ftp://x"}, True),
    ("плохая дата", {**rec, "published_at": "2026-11-18"}, True),
    ("не словарь", "text", True),
    ("дата без времени", {**rec, "published_at": "20261118"}, False),
    ("дата в формате GDELT", {**rec, "published_at": "20261118T080000Z"}, False),
    ("дата GDELT без Z", {**rec, "published_at": "20261118T080000"}, True),
    ("пустая дата допустима", {**rec, "published_at": ""}, False),
    ("пустой url допустим", {**rec, "url": ""}, False),
]
for name, record, has_problems in cases:
    same(f"validate_record: {name}", bool(common.validate_record(record)), has_problems)

# ---------- 3. SourceResult ----------
section("SourceResult и SourceContext")
a = common.SourceResult(records=[rec], status=[("RSS", "ok")])
b = common.SourceResult(documents=[{"label": "d"}], status=[("Страницы", "ok")], schedule=[1], markets=[2])
a.extend(b)
same("extend: records", len(a.records), 1)
same("extend: documents/schedule/markets", (len(a.documents), len(a.schedule), len(a.markets)), (1, 1, 1))
same("extend: status", [s[0] for s in a.status], ["RSS", "Страницы"])
c = common.SourceResult(details={"x": {"n": 1}})
a.extend(c)
same("extend: details объединяются", a.details, {"x": {"n": 1}})
same("details не общие между экземплярами", common.SourceResult().details, {})
same("as_dict: те же ключи, что у extras в v20", sorted(a.as_dict()), sorted(["records", "documents", "schedule", "markets", "status"]))
ctx = common.SourceContext(days=325)
same("SourceContext по умолчанию", (ctx.days, ctx.queries, ctx.flags), (325, [], {}))
ctx2 = common.SourceContext()
ctx2.queries.append("q")
same("SourceContext: списки не общие между экземплярами", common.SourceContext().queries, [])

# ---------- 4. сеть (локальный сервер) ----------
section("request_text / request_json")
BIG = b"x" * (common.MAX_READ_BYTES + 100)


class Handler(http.server.BaseHTTPRequestHandler):
    hits = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        Handler.hits[self.path] = Handler.hits.get(self.path, 0) + 1
        if self.path == "/404":
            self.send_response(404); self.end_headers(); return
        if self.path == "/500":
            self.send_response(500); self.send_header("Retry-After", "1"); self.end_headers(); return
        if self.path == "/cp":
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=windows-1251"); self.end_headers()
            self.wfile.write("Привет, мир.".encode("cp1251")); return
        if self.path == "/json":
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(b'{"a": 1}'); return
        if self.path == "/badjson":
            self.send_response(200); self.end_headers(); self.wfile.write(b"not json"); return
        if self.path == "/big":
            self.send_response(200); self.end_headers(); self.wfile.write(BIG); return
        if self.path == "/ua":
            self.send_response(200); self.end_headers(); self.wfile.write(self.headers.get("User-Agent", "").encode()); return
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")


class Server(socketserver.TCPServer):
    allow_reuse_address = True


server = Server(("127.0.0.1", 0), Handler)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{port}"

started = time.time()
raw, diag = common.request_text(base + "/404", retries=3)
same("404: нет текста и статус 404", (raw, diag["status"]), (None, 404))
same("404: ровно один запрос (без повторов)", Handler.hits["/404"], 1)
raw, diag = common.request_text(base + "/cp")
same("cp1251 читается", (raw, diag["charset"]), ("Привет, мир.", "windows-1251"))
raw, diag = common.request_text(base + "/500", retries=2)
same("500: повтор был (2 запроса), текста нет", (raw, Handler.hits["/500"], diag["status"]), (None, 2, 500))
raw, diag = common.request_text(base + "/big")
same("лимит чтения 5 МБ", (len(raw), diag["truncated"]), (common.MAX_READ_BYTES, True))
data, diag = common.request_json(base + "/json")
same("request_json", data, {"a": 1})
data, diag = common.request_json(base + "/badjson")
same("request_json: плохой JSON", (data, "JSON decode error" in diag["error"]), (None, True))
raw, _ = common.request_text(base + "/ua")
same("User-Agent по умолчанию", raw, common.USER_AGENT)
raw, _ = common.request_text(base + "/ua", user_agent="MyAgent/1")
same("User-Agent переопределяется", raw, "MyAgent/1")
common.set_wiki_user_agent("me@example.com")
raw, _ = common.request_text(base + "/ua", contact_wiki=True)
same("User-Agent для Wikipedia с контактом", raw, f"TrendCollector/{common.VERSION} (me@example.com)")
server.shutdown()

print(f"\nПроверок: {checked}, ошибок: {failed}")
sys.exit(1 if failed else 0)
