"""
Тесты sources/google_news.py. Запуск из папки TrendCollector:  python tests\\test_google_news.py
Сети нет: request_text заменяется заглушкой, которая отдаёт одну и ту же выдачу для v20 и нового модуля.
Сверяются: окна, запросы, записи, статистика, слияние запросов, архив, раскрытие ссылок.
"""
import base64
import json
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import Checker, load_v20, no_sleep  # noqa: E402
import common  # noqa: E402
from sources import google_news as gn  # noqa: E402

v20 = load_v20()
t = Checker()
no_sleep()

# ---------- заглушка выдачи Google News ----------
CALLS = []


def rss(items):
    body = "".join(items)
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


def item(title, link, day, source="Example News", desc=None):
    pub = format_datetime(datetime(day.year, day.month, day.day, 9, 0, tzinfo=timezone.utc))
    desc = title if desc is None else desc
    src = f'<source url="https://x">{source}</source>' if source else ""
    return f"<item><title>{title} - {source}</title><link>{link}</link><pubDate>{pub}</pubDate><description>{desc}</description>{src}</item>"


def fake_request_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    CALLS.append(url)
    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    q = params["q"][0]
    after = q.split(" after:")[1].split(" ")[0]
    before = q.split(" before:")[1].split(" ")[0]
    start = date.fromisoformat(after)
    kind = start.toordinal() % 5
    diag = {"url": url, "status": 200, "error": None, "body_preview": ""}
    if kind == 2:
        return None, {"url": url, "status": 503, "error": "HTTP Error 503", "body_preview": ""}
    if kind == 3:
        return "<html>not rss", diag
    if kind == 4:
        return rss([]), diag
    day = start + timedelta(days=1)
    if kind == 1:   # окно на пределе записей
        return rss([item(f"Camera story {after} #{i}", f"https://news.example/{after}/{i}", day) for i in range(100)]), diag
    items = [
        item(f"Camera news {after}", f"https://news.example/a/{after}", day),
        item("Repeat camera story", "https://news.example/repeat?utm_source=x", day, desc="short"),
        item("Repeat camera story", "https://www.news.example/repeat/", day, desc="a longer description of the repeated camera story"),
        item(f"Doorbell camera {after}", f"https://news.example/d/{after}", day),
        item(f"Football results {after}", f"https://news.example/f/{after}", day),
        "<item><title></title><link>https://news.example/empty</link></item>",
        "<item><title>No link camera</title></item>",
        item(f"Описание отличается {after} camera", f"https://news.example/b/{after}", day, desc=f"Camera news with additional text for {after} that differs"),
        item(f"Camera без источника {after}", f"https://news.example/n/{after}", day, source=""),
    ]
    return rss(items), diag


v20.request_text = fake_request_text
gn.request_text = fake_request_text

# ---------- 1. окна по датам ----------
print("== date_windows")
for days in (1, 7, 8, 30, 325):
    for interval in (None, 3, 7, 14):
        got = gn.date_windows(days, interval)
        exp = v20.date_windows(days, interval if interval else v20.GNEWS_INTERVAL_DAYS)
        t.check(f"date_windows days={days} interval={interval}", got, exp)
windows = gn.date_windows(30, 7)
t.check("окна не пересекаются и идут подряд", all(a[1] == b[0] for a, b in zip(windows, windows[1:])), True)
t.check("последнее окно заканчивается завтра (полуоткрытое)", windows[-1][1], common.utc_now().date() + timedelta(days=1))

# ---------- 2. classify_description ----------
print("== classify_description")
CASES = [("", "Title"), ("Title", "Title - Reuters"), ("Title.", "Title"), ("A very different text about cameras and lenses", "Title"),
         ("Sony unveils camera", "Sony unveils camera with new sensor"), ("x", ""), ("Camera", "Sony Camera")]
for desc, title in CASES:
    t.check(f"classify {desc[:20]!r}/{title[:20]!r}", gn.classify_description(desc, title), v20.classify_description(desc, title))

# ---------- 3. сбор по одному запросу ----------
print("== collect_google_news (то же, что v20)")
tmp = Path(tempfile.mkdtemp())
v20.DATA_DIR = tmp
v20.REPORT_DIR = tmp
v20.DB_FILE = tmp / "v20.db"
v20.init_database()
seen_archive = set()


def archive(records, topic, query, collected):
    """Как INSERT OR IGNORE с ключом (id, topic, query) в v20."""
    inserted = 0
    for r in records:
        key = (r["id"], topic, query)
        if key not in seen_archive:
            seen_archive.add(key)
            inserted += 1
    return inserted


def run(func, *args, **kwargs):
    CALLS.clear()
    result = func(*args, **kwargs)
    return result, list(CALLS)


EXCL, MUST = ["doorbell"], [["camera", "камер"]]
scenarios = [
    ("основной en 40 дней", dict(days=40, exclude_terms=EXCL, must_have=MUST, lang="en", label="основной")),
    ("русская редакция", dict(days=30, exclude_terms=EXCL, must_have=MUST, lang="ru", label="ru")),
    ("своя редакция", dict(days=20, exclude_terms=[], must_have=[], lang="en", label="x", edition=("en-GB", "GB", "GB:en"))),
    ("без фильтров, 8 дней", dict(days=8, exclude_terms=None, must_have=None, lang="uk", label="")),
]
for name, kw in scenarios:
    kw20 = dict(kw)
    new_kw = dict(kw)
    exp, exp_calls = run(v20.collect_google_news, "topic", "\"camera\"", **kw20)
    got, got_calls = run(gn.collect_google_news, "topic", "\"camera\"", archive=archive, **new_kw)
    t.check(f"{name}: адреса запросов", got_calls, exp_calls)
    for key in sorted(exp):
        t.check(f"{name}: поле {key}", got[key], exp[key])
    t.check(f"{name}: набор полей", sorted(got), sorted(exp))
kw = dict(days=40, exclude_terms=EXCL, must_have=MUST, lang="en", label="основной")
exp, _ = run(v20.collect_google_news, "topic", "\"camera\"", **kw)
got, _ = run(gn.collect_google_news, "topic", "\"camera\"", archive=archive, **kw)
t.check("повторный запуск: в архив ничего нового (v20)", exp["archive_inserted"], 0)
t.check("повторный запуск: в архив ничего нового (новый)", got["archive_inserted"], 0)
got, _ = run(gn.collect_google_news, "topic", "\"camera\"", **kw)
t.check("без archive запись не делается (inserted=0)", got["archive_inserted"], 0)
got, _ = run(gn.collect_google_news, "topic", "\"camera\"", interval_days=14, **kw)
exp, _ = run(v20.collect_google_news, "topic", "\"camera\"", **kw)
t.check("окно 14 дней: меньше окон, чем при 7", len(got["windows"]) < len(exp["windows"]), True)

# содержательные проверки на самих данных заглушки
got, _ = run(gn.collect_google_news, "t", "q", days=40, exclude_terms=EXCL, must_have=MUST, lang="en", label="L")
titles = [r["title"] for r in got["records"]]
t.check("исключённое (doorbell) не попало", any("Doorbell" in x for x in titles), False)
t.check("не по теме (Football) не попало", any("Football" in x for x in titles), False)
t.check("повтор склеен в одну запись с более длинным описанием",
        [r["description"] for r in got["records"] if "Repeat" in r["title"]],
        ["a longer description of the repeated camera story"])
t.check("есть окна с ошибкой и окна на пределе", (any(w["error"] for w in got["windows"]), any(w["at_limit"] for w in got["windows"])), (True, True))
t.check("any_window_at_limit совпадает с окнами", got["any_window_at_limit"], any(w["at_limit"] for w in got["windows"]))
t.check("статусы описаний посчитаны", set(got["description_counts"]) <= {"EMPTY", "HAS_TEXT", "TITLE_DUPLICATE", "ADDITIONAL_TEXT"}, True)

# ---------- 4. несколько запросов и collect(ctx) ----------
print("== слияние запросов и collect(ctx)")
queries = [{"label": "основной", "lang": "en", "query": "\"camera\""},
           {"label": "бренды", "lang": "en", "query": "(Canon OR Nikon) camera"},
           {"label": "ru", "lang": "ru", "query": "камера", "edition": ("ru", "RU", "RU:ru")}]
context = {"topic": "topic", "days": 30, "queries": queries, "exclude_terms": EXCL, "must_have": MUST}
exp_all, exp_calls = run(v20.collect_source_google_news, context)
ctx = common.SourceContext(days=30, queries=queries, exclude_terms=EXCL, must_have=MUST,
                           config={"topic": "topic", "archive": archive})
result, got_calls = run(gn.collect, ctx)
merged = result.details["google_news"]
t.check("collect: адреса запросов", got_calls, exp_calls)
for key in sorted(exp_all["news"]):
    t.check(f"collect: merged поле {key}", merged[key], exp_all["news"][key])
normalized = [v20.normalize_article_record(r, "google_news", collected_at="X") for r in exp_all["news"]["records"]]
t.check("collect: записи (id, заголовок, дата, источник) как у v20",
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["source_id"]) for r in result.records],
        [(r["record_id"], r["title"], r["published_at"], r["source_name"], r["source_id"]) for r in normalized])
t.check("collect: все записи проходят validate_record", [common.validate_record(r) for r in result.records], [[] for _ in result.records])
t.check("collect: по статусу на запрос", [s[0] for s in result.status], [f"Google News: {q['label']}" for q in queries])
t.check("collect: per_query как у v20", merged["per_query"], exp_all["news"]["per_query"])
t.check("collect: без запросов пустой результат", gn.collect(common.SourceContext()).records, [])

# ---------- 5. раскрытие ссылок ----------
print("== раскрытие ссылок Google News")
old_token = base64.urlsafe_b64encode(b"\x08\x13\x22\x20https://example.com/path/to/article?id=5\xd2\x01\x00").decode().rstrip("=")
LINKS = ["https://news.google.com/rss/articles/" + old_token + "?oc=5", "https://news.google.com/rss/articles/CBMiAU_yqLabcdef?oc=5",
         "https://news.google.com/rss/articles/", "https://example.com/a", "", "https://news.google.com/articles/@@@"]
for link in LINKS:
    t.check(f"is_google_news_link {link[:45]!r}", gn.is_google_news_link(link), v20.is_google_news_link(link))
    t.check(f"gnews_article_id {link[:45]!r}", gn.gnews_article_id(link), v20.gnews_article_id(link))
    t.check(f"decode_gnews_offline {link[:45]!r}", gn.decode_gnews_offline(link), v20.decode_gnews_offline(link))
t.check("старая ссылка раскрывается офлайн", gn.decode_gnews_offline(LINKS[0]), "https://example.com/path/to/article?id=5")
t.check("новая ссылка офлайн не раскрывается", gn.decode_gnews_offline(LINKS[1]), None)

inner = json.dumps(["garturlres", "https://example.com/real/article", 1])
good_payload = ")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", inner, None, None, None, "generic"]]) + "\n"
payloads = [good_payload, "garbage", "", None, 'x "garturlres\\",\\"https://example.com/fallback\\u003d1\\u0026b=2"']
for payload in payloads:
    t.check(f"_parse_batchexecute {str(payload)[:30]!r}", gn._parse_batchexecute(payload), v20._parse_batchexecute(payload))
t.check("_parse_batchexecute достаёт ссылку", gn._parse_batchexecute(good_payload), "https://example.com/real/article")
for diag in ({"status": 429}, {"error": "HTTP Error 429: x"}, {"status": 500}, None, {}):
    t.check(f"_is_429 {diag}", gn._is_429(diag), v20._is_429(diag))

PAGE_OK = '<html><body><c-wiz data-n-a-sg="SIG123" data-n-a-ts="1700000000"></c-wiz></body></html>'


class FakeResponse:
    def __init__(self, body):
        self.body = body
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def online(module, page, payload, raise_code=None):
    """Запускает decode_gnews_online с заглушками страницы и служебного запроса."""
    saved_rt, saved_open = module.request_text, urllib.request.urlopen
    module.request_text = lambda url, **kw: (page, {"url": url, "status": 200 if page else 404, "error": None if page else "HTTP Error 404"})

    def fake_open(request, timeout=0):
        if raise_code:
            raise urllib.error.HTTPError(request.full_url, raise_code, "err", {}, None)
        return FakeResponse(payload.encode("utf-8"))
    urllib.request.urlopen = fake_open
    try:
        return module.decode_gnews_online("https://news.google.com/rss/articles/CBMiAU_yqLabcdef?oc=5")
    finally:
        module.request_text, urllib.request.urlopen = saved_rt, saved_open


for name, args in [("успех", (PAGE_OK, good_payload, None)), ("страницы нет", (None, good_payload, None)),
                   ("нет signature", ("<html></html>", good_payload, None)), ("ответ без ссылки", (PAGE_OK, "garbage", None)),
                   ("429 на служебном запросе", (PAGE_OK, good_payload, 429))]:
    got, exp = online(gn, *args), online(v20, *args)
    t.check(f"decode_gnews_online: {name}", (got[0], got[1].get("error"), got[1].get("status")), (exp[0], exp[1].get("error"), exp[1].get("status")))
t.check("decode_gnews_online: успех возвращает ссылку", online(gn, PAGE_OK, good_payload)[0], "https://example.com/real/article")
t.check("константы совпадают с v20", (gn.GNEWS_PAUSE, gn.GNEWS_INTERVAL_DAYS, gn.GNEWS_LIMIT_PER_INTERVAL, gn.GNEWS_DECODE_PAUSE, gn.GNEWS_DECODE_MAX, gn.LANG_EDITIONS),
        (v20.GNEWS_PAUSE, v20.GNEWS_INTERVAL_DAYS, v20.GNEWS_LIMIT_PER_INTERVAL, v20.GNEWS_DECODE_PAUSE, v20.GNEWS_DECODE_MAX, v20.LANG_EDITIONS))
t.finish()
