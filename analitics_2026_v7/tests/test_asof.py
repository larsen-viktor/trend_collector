"""
tests/test_asof.py: режим «на дату» (as_of). Сеть заглушена, время в сквозных запусках заморожено (28.11.2026).
Проверяет: разбор и проверку даты, финальный фильтр, даты в запросах каждого источника, отключение источников без
SUPPORTS_AS_OF в реестре, сквозной запуск main (ничего позже as_of, счётчики, имя отчёта, шапка пакета для ИИ,
архив не пишется, полные тексты выключены, ошибки дат). Регрессия «без as_of» это tests/snapshot.py check.
Запуск: python tests\\test_asof.py (или через run_all.py).
"""

import json
import sys
import urllib.parse

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import Checker  # noqa: E402  (добавляет корень проекта в sys.path)

c = Checker()
check = c.check

# Сначала заморозка времени и заглушки сети (snapshot._setup), и только потом импорт модулей проекта.
import snapshot  # noqa: E402

state = snapshot._setup()
tmp = state["tmp"]

import asof  # noqa: E402
import common  # noqa: E402
import netstubs  # noqa: E402
from common import SourceContext  # noqa: E402

AS_OF = date(2026, 9, 1)

# ---------- common: разбор даты и конец периода ----------
check("parse_as_of обычная", common.parse_as_of("2026-09-01"), AS_OF)
check("parse_as_of пусто", common.parse_as_of(""), None)
check("parse_as_of None", common.parse_as_of(None), None)
check("parse_as_of date", common.parse_as_of(AS_OF), AS_OF)
try:
    common.parse_as_of("01.09.2026")
    check("parse_as_of неверный формат", "нет ошибки", "ValueError")
except ValueError:
    check("parse_as_of неверный формат", "ValueError", "ValueError")
check("period_end конец дня as_of", common.period_end(AS_OF), datetime(2026, 9, 1, 23, 59, 59, tzinfo=timezone.utc))
check("today_date as_of", common.today_date(AS_OF), AS_OF)
check("period_end без as_of это «сейчас» (время заморожено)", common.period_end(None), snapshot.FROZEN)
check("SourceContext.as_of по умолчанию", SourceContext().as_of, None)
check("SourceContext.as_of задан", SourceContext(as_of=AS_OF).as_of, AS_OF)

# ---------- asof: даты ----------
for value, expected in [("20261124T223000Z", "20261124"), ("20261124223000", "20261124"), ("2026-11-24T10:00:00Z", "20261124"),
                        ("2026-11-24", "20261124"), ("Tue, 17 Nov 2026 08:00:00 GMT", "20261117"), ("", ""), (None, ""),
                        ("20261340", ""), ("мусор", "")]:
    check(f"day8 {value!r}", asof.day8(value), expected)

today = date(2026, 11, 28)
for as_of, deadline, ok in [(date(2026, 11, 10), "2026-12-31", True), (date(2026, 11, 29), "2026-12-31", False),
                            (date(2026, 12, 31), "2026-12-31", False), (date(2026, 11, 10), "не дата", True),
                            (date(2026, 11, 10), None, True)]:
    try:
        asof.validate_as_of(as_of, deadline, today)
        got = True
    except ValueError:
        got = False
    check(f"validate_as_of {as_of} срок {deadline}", got, ok)

# ---------- asof: финальный фильтр ----------
LIMIT = date(2026, 11, 10)
gdelt = {"records": [{"seen": "20261105T100000Z"}, {"seen": "20261110T235959Z"}, {"seen": "20261111T000000Z"}, {"seen": ""}],
         "received": 4}
timeline = [{"date": "20261101T000000Z", "value": 1.0}, {"date": "20261120T000000Z", "value": 2.0}, {"date": "", "value": 3.0}]
news = {"records": [{"published": "20261109120000"}, {"published": "20261117080000"}], "windows": [{"w": 1}]}
wiki = {"A": [{"date": "20261109", "views": 1}, {"date": "20261110", "views": 2}, {"date": "20261111", "views": 3}], "B": []}
extras = {"records": [{"published_at": "20261108120000"}, {"published_at": "20261120120000"}, {"published": "20261101"}],
          "documents": [{"date": "2026-11-05"}, {"date": "2026-11-12"}, {"date": ""}],
          "schedule": [{"date": "2026-11-09"}, {"date": "2026-12-05"}],
          "markets": [{"question": "q"}], "status": [("x", "y")]}
g2, t2, n2, w2, e2, cut = asof.apply_as_of(LIMIT, gdelt, timeline, news, wiki, extras)
check("GDELT оставлено", [r["seen"] for r in g2["records"]], ["20261105T100000Z", "20261110T235959Z"])
check("GDELT другие поля сохранены", g2["received"], 4)
check("вход не изменён", len(gdelt["records"]), 4)
check("timeline оставлено", [r["date"] for r in t2], ["20261101T000000Z"])
check("Google News оставлено", [r["published"] for r in n2["records"]], ["20261109120000"])
check("окна Google News не тронуты", n2["windows"], [{"w": 1}])
check("Wikipedia A", [p["date"] for p in w2["A"]], ["20261109", "20261110"])
check("Wikipedia B пустой ряд сохранён", w2["B"], [])
check("доп. записи", [r.get("published_at") or r.get("published") for r in e2["records"]], ["20261108120000", "20261101"])
check("документы", [d["date"] for d in e2["documents"]], ["2026-11-05"])
check("расписание", [r["date"] for r in e2["schedule"]], ["2026-11-09"])
check("рынки убраны", e2["markets"], [])
check("статус сохранён", e2["status"], [("x", "y")])
check("счётчик GDELT", cut["gdelt_records"], 2)
check("счётчик timeline", cut["timeline_points"], 2)
check("счётчик Google News", cut["google_news_records"], 1)
check("счётчик Wikipedia", cut["wiki_points"], 1)
check("счётчик доп. записей", cut["extra_records"], 1)
check("счётчик документов", cut["documents"], 2)
check("счётчик расписания", cut["schedule"], 1)
check("счётчик рынков", cut["markets"], 1)
check("без даты", cut["no_date"], 3)
check("всего", cut["total"], 11)
lines = asof.cut_lines(LIMIT, cut)
check("cut_lines заголовок", lines[0], "Отсечено по as_of 2026-11-10: 11 (из них без даты: 3)")
header = asof.as_of_header(LIMIT, cut, False)
check("шапка: дата", "2026-11-10" in header[0], True)
check("шапка: правило", any("не используй знания" in l for l in header), True)
check("шапка: без полных текстов", any("не загружались" in l for l in header), True)
check("шапка: с полными текстами", any("ВНИМАНИЕ: полные тексты включены" in l for l in asof.as_of_header(LIMIT, cut, True)), True)

# ---------- источники: даты в запросах ----------
from sources import bloomberg, federal_register, gdelt as gdelt_src, google_news, launch_library, thenextweb, wikipedia  # noqa: E402

wins = google_news.date_windows(30, 7, AS_OF)
check("окна: первое начало", wins[0][0], date(2026, 8, 3))
check("окна: последний конец (исключая)", wins[-1][1], date(2026, 9, 2))
check("окна: без дыр", all(a[1] == b[0] for a, b in zip(wins, wins[1:])), True)
check("окна без as_of кончаются завтра", google_news.date_windows(30, 7)[-1][1],
      snapshot.FROZEN.date() + timedelta(days=1))
check("gdelt_dates as_of", gdelt_src.gdelt_dates(30, AS_OF), ("20260802235959", "20260901235959"))

urls = []


def capture_json(url, retries=3, contact_wiki=False):
    urls.append(url)
    return {"items": [], "results": []}, {"status": 200, "error": None}


def capture_text(url, **kwargs):
    urls.append(url)
    return netstubs.GNEWS_FEED, {"status": 200, "error": None}


wikipedia.request_json = capture_json
urls.clear()
wikipedia.collect_wikipedia("t", ["A"], 30, as_of=AS_OF)
check("Wikipedia: диапазон до as_of", urls[0].endswith("/daily/20260802/20260901"), True)

federal_register.request_json = capture_json
urls.clear()
federal_register.collect_federal_register(["camera"], 30, as_of=AS_OF)
check("Federal Register: lte", "%5Blte%5D=2026-09-01" in urls[0], True)
check("Federal Register: gte год назад", "%5Bgte%5D=2025-09-01" in urls[0], True)
urls.clear()
federal_register.collect_federal_register(["camera"], 30)
check("Federal Register без as_of: без lte", "%5Blte%5D" in urls[0], False)

launch_library.request_json = capture_json
urls.clear()
launch_library.collect_launch_library("camera", as_of=AS_OF)
check("Launch Library as_of: один запрос", len(urls), 1)
check("Launch Library as_of: previous и net__lte", "/previous/" in urls[0] and "net__lte=2026-09-01T23:59:59Z" in urls[0], True)
urls.clear()
launch_library.collect_launch_library("camera")
check("Launch Library без as_of: два запроса", len(urls), 2)

queries = [{"label": "x", "lang": "en", "query": "Moldova OR Romania", "edition": None, "gdelt": True, "gdelt_sourcelang": ""}]
for module, name in ((bloomberg, "bloomberg"), (thenextweb, "thenextweb")):
    module.request_text = capture_text
    urls.clear()
    module.collect(SourceContext(days=30, queries=queries, as_of=AS_OF))
    decoded = [urllib.parse.unquote(u) for u in urls]
    check(f"{name}: after/before", any("after:2026-08-03 before:2026-09-02" in u for u in decoded), True)
    check(f"{name}: без when:", any("when:" in u for u in decoded), False)
    check(f"{name}: ленты нет в as_of", any("/feed" in u for u in decoded), False)
    urls.clear()
    module.collect(SourceContext(days=30, queries=queries))
    decoded = [urllib.parse.unquote(u) for u in urls]
    check(f"{name}: без as_of when:30d", any("when:30d" in u for u in decoded), True)
check("thenextweb без as_of читает ленту", any("thenextweb.com/feed" in u for u in urls), True)
for module in (bloomberg, thenextweb, gdelt_src, google_news, wikipedia, federal_register, launch_library):
    check(f"{module.NAME}: SUPPORTS_AS_OF", getattr(module, "SUPPORTS_AS_OF", False), True)

# вернуть заглушки сети, подменённые выше (иначе сквозной запуск ниже получит пустые ответы)
for module in (wikipedia, federal_register, launch_library):
    module.request_json = netstubs.fake_json
for module in (bloomberg, thenextweb):
    module.request_text = netstubs.fake_text

# ---------- реестр ----------
import sources  # noqa: E402
from sources import rss  # noqa: E402

rss.request_text = netstubs.fake_text
passport = {"sources": ["rss", "bloomberg"], "rss_feeds": ["https://feed.example/ok"]}
urls.clear()
res = sources.collect_extra(passport, queries, 30, [], [], [], flags={}, as_of=AS_OF)
check("реестр as_of: RSS отключён", ("RSS", "отключено в режиме as_of") in res.status, True)
check("реестр as_of: Bloomberg запущен", any(n.startswith("Bloomberg") for n, _ in res.status), True)
res = sources.collect_extra(passport, queries, 30, [], [], [], flags={})
check("реестр без as_of: RSS запущен", any(n.startswith("RSS https://feed.example/ok") for n, _ in res.status), True)
check("реестр без as_of: нет «отключено»", any("отключено в режиме" in t for _, t in res.status), False)

# ---------- сквозной запуск main на заглушках ----------
base = json.loads((Path(__file__).resolve().parent / "data" / "photo_passport.json").read_text(encoding="utf-8"))
base.update({"as_of": "2026-11-10", "deadline": "2026-12-31", "sources": ["rss", "bloomberg"],
             "rss_feeds": ["https://feed.example/ok"]})
base.pop("passport_id", None)
passport_path = tmp / "asof_passport.json"
passport_path.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
ARGS = ["--days", "30", "--yes", "--contact", "t@example.com", "--fulltext-top", "6"]

out, names = snapshot.run_scenario(passport_path, ARGS)
con = out["console.txt"]
report = json.loads(out["report.json"])
check("e2e: режим в консоли", "Режим «на дату»: as_of 2026-11-10" in con, True)
check("e2e: RSS отключён", "RSS: отключено в режиме as_of" in con, True)
check("e2e: Bloomberg запущен", "Bloomberg" in con, True)
check("e2e: счётчик отсечения в консоли", "Отсечено по as_of 2026-11-10:" in con, True)
check("e2e: имя отчёта с as_of", all("_asof-2026-11-10_" in n for n in names) and len(names) == 4, True)
days = [asof.day8(r["published_at"]) for r in report["normalized_records"]]
check("e2e: записи есть", len(days) > 0, True)
check("e2e: ничего позже as_of", all(d and d <= "20261110" for d in days), True)
check("e2e: отсечено > 0", report["as_of"]["cut"]["total"] > 0, True)
check("e2e: отсечены записи дополнительных источников", report["as_of"]["cut"]["extra_records"] > 0, True)
check("e2e: JSON as_of дата", report["as_of"]["date"], "2026-11-10")
check("e2e: полные тексты выключены", report["fulltext_summary"], {})
check("e2e: Wikipedia не позже as_of", all(p["date"] <= "20261110" for pts in report["wikipedia_views"].values() for p in pts), True)
check("e2e: Wikipedia что-то осталось", any(report["wikipedia_views"].values()), True)
check("e2e: timeline не позже as_of", all(p["date"][:8] <= "20261110" for p in report["gdelt_timeline"]), True)
check("e2e: Google News не позже as_of", all(asof.day8(r["published"]) <= "20261110" for r in report["google_news"]), True)
check("e2e: шапка пакета для ИИ", "РЕЖИМ «НА ДАТУ»: данные собраны на дату 2026-11-10" in out["ai_pack.txt"], True)
check("e2e: шапка в выжимке", "РЕЖИМ НА ДАТУ (as_of)" in out["digest.txt"], True)
check("e2e: архив не создан", state["common"].DB_FILE.exists(), False)
if report["theme_trends"]:
    check("e2e: динамика тем считается до as_of", "2026-10-11 … 2026-11-10" in con, True)

out, names = snapshot.run_scenario(passport_path, ARGS + ["--as-of", "2026-11-12", "--as-of-fulltext"])
report = json.loads(out["report.json"])
check("e2e ключ главнее паспорта: имя", all("_asof-2026-11-12_" in n for n in names), True)
check("e2e --as-of-fulltext: пометка", report["as_of"]["fulltext_enabled"], True)
check("e2e --as-of-fulltext: шапка предупреждает", "ВНИМАНИЕ: полные тексты включены" in out["ai_pack.txt"], True)
check("e2e --as-of-fulltext: тексты пытались получить", bool(report["fulltext_summary"]), True)

out, _ = snapshot.run_scenario(passport_path, ARGS + ["--as-of", "2026-11-30"])
check("e2e: дата в будущем", "позже сегодняшней даты 2026-11-28" in out["console.txt"], True)
check("e2e: отчёт при ошибке не создан", "report.json" in out, False)
out, _ = snapshot.run_scenario(passport_path, ARGS + ["--as-of", "10.11.2026"])
check("e2e: неверный формат", "ГГГГ-ММ-ДД" in out["console.txt"], True)
base["deadline"] = "2026-11-09"
passport_path.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
out, _ = snapshot.run_scenario(passport_path, ARGS)
check("e2e: as_of не раньше срока", "должен быть раньше срока паспорта" in out["console.txt"], True)

c.finish()
