"""
tests/test_reports.py: reports.py сверяется с trend_collector_v20.py. Подсказки для выжимки (повторы и похожие заголовки,
всплески, частые слова, числовые ряды), сама выжимка (make_digest, write_digest) и главное: create_reports целиком.
В create_reports v20 и новый модуль получают одни и те же данные (GDELT, Google News, timeline, Wikipedia, дополнительные
источники, паспорт, настройки) на заглушках сети и пишут в две папки: четыре файла (JSON, выжимка, отсеянное, пакет для ИИ)
и текст в консоли должны совпасть до символа. Время заморожено.
"""

import contextlib
import copy
import importlib.util
import io
import json
import random
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import analysis
import common
import fulltext
import reports

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


THEMES = [("Камеры", ["camera", "mirrorless"]), ("Объективы", ["lens", "объектив"]), ("Рынок", ["sales", "prices", "market"])]
HEADS = ["Camera sales rise 12% in Q3 for major makers", "Lens prices fall after weak demand in Europe", "Mirrorless market grows to $33M this year",
         "Объектив подешевел на 5% в магазинах города", "Factory recall hits camera maker in Japan", "Weather report for the weekend in region",
         "Sensor shortage again hits supply chain", "Tariff on cameras raised to 25% by the government"]
SOURCES = ["Reuters", "BBC", "Интерфакс", "dpreview.com", "CNN"]


def silent(func, *args, **kwargs):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        out = func(*args, **kwargs)
    return out, buffer.getvalue()


# ---------------- данные ----------------

def make_gdelt(rng):
    records = []
    for i in range(rng.randint(0, 34)):
        title = rng.choice(HEADS) + rng.choice(["", "", " today", " (updated)"])
        records.append({"title": title, "title_norm": common.normalize_title(title), "url": f"https://d{rng.randint(1, 5)}.example/{i}",
                        "domain": rng.choice([f"d{k}.example" for k in range(1, 22)] + [""]), "seen": f"202611{rng.randint(1, 28):02d}T120000Z",
                        "language": "English", "country": "US", "source": "GDELT", "query_label": "main"})
    return {"records": records, "received": len(records) + rng.randint(0, 5), "archive_inserted": rng.randint(0, 9), "excluded": rng.randint(0, 3),
            "excluded_by_term": rng.choice([{}, {"lottery": 2}]), "off_topic": rng.randint(0, 4),
            "off_topic_titles": [f"2026-11-0{k} | d.example | Off topic {k}" for k in range(rng.randint(0, 3))],
            "per_query": [{"label": "main", "received": len(records), "kept": len(records), "new_unique": len(records) // 2}]}


def make_news(rng):
    records = []
    for i in range(rng.randint(0, 34)):
        title = rng.choice(HEADS) + rng.choice(["", " - " + rng.choice(SOURCES), " report"])
        link = rng.choice([f"https://n{rng.randint(1, 4)}.example/{i}", f"https://news.google.com/rss/articles/CBMi{rng.randint(1, 99)}?oc=5"])
        description = rng.choice(["", title, "A longer description with more details and the number 12% inside."])
        records.append({"id": common.make_id(link, title), "title": title, "title_norm": common.normalize_title(title), "link": link,
                        "clean_link": common.clean_url(link), "source": rng.choice(SOURCES + [f"Src{k}" for k in range(20)] + [""]),
                        "published": rng.choice([f"202611{rng.randint(1, 28):02d}", f"202611{rng.randint(1, 28):02d}T080000", ""]),
                        "description": description, "description_status": rng.choice(["ADDITIONAL_TEXT", "TITLE_DUPLICATE", "EMPTY"]),
                        "query_label": "main"})
    return {"records": records, "archive_inserted": rng.randint(0, 9), "excluded": rng.randint(0, 3), "excluded_by_term": rng.choice([{}, {"lottery": 1}]),
            "off_topic": rng.randint(0, 4), "off_topic_titles": [f"2026-11-0{k} | S | Off {k}" for k in range(rng.randint(0, 3))],
            "windows": [{"start": "2026-11-01", "end": "2026-11-08", "count": 12, "at_limit": False}],
            "any_window_at_limit": rng.random() < 0.3,
            "per_query": [{"label": "main", "unique": len(records), "new_unique": len(records) // 3}]}


def make_timeline(rng):
    kind = rng.random()
    if kind < 0.15:
        return []
    if kind > 0.8:   # длинный ряд: больше 400 точек
        start = date(2025, 1, 1)
        return [{"metric": "timelinevol", "date": (start + timedelta(days=d)).strftime("%Y%m%dT000000Z"), "value": float(d % 7)} for d in range(450)]
    rows = [{"metric": "timelinevol", "date": f"202611{d:02d}T000000Z", "value": (rng.random() * 3 if d != 20 else 40.0)} for d in range(1, 28)]
    if kind > 0.6:
        rows += [{"metric": "timelinetone", "date": f"202611{d:02d}T000000Z", "value": rng.uniform(-3, 3)} for d in range(1, 28)]
    return rows


def make_wiki(rng):
    if rng.random() < 0.4:
        return {}
    return {title: [{"date": f"202611{d:02d}", "views": rng.randint(0, 900)} for d in range(1, rng.randint(2, 20))]
            for title in rng.sample(["Camera", "Lens", "Мирролес"], rng.randint(1, 3))}


def make_extra(rng):
    if rng.random() < 0.3:
        return None
    docs = []
    for i in range(rng.randint(0, 3)):
        kind = rng.choice(["regulator", "official", "schedule"])
        name = f"Doc {i} on cameras"
        docs.append({"label": f"L{i}", "name": name, "url": f"https://doc.example/{i}", "date": rng.choice(["2026-05-01", ""]), "kind": kind,
                     "text": (name + ". Duty 25% on 1,200 cameras.") if kind == "regulator" else "Official page with 12% numbers. " * 40,
                     "facts": ["Fact 12%."], "numbers": ["12%"], "agency": "Commerce"})
    records = [{"id": common.make_id(f"https://r{i}.example/x", f"Camera feed story {i} sales"), "title": f"Camera feed story {i} sales",
                "link": f"https://r{i}.example/x", "clean_link": f"https://r{i}.example/x", "source": "Feed", "published": "20261110",
                "description": "d", "full_text": "Camera sales rose 12% in the quarter. " * 12 if rng.random() < 0.5 else "", "source_id": rng.choice(["rss", "bing"])}
               for i in range(rng.randint(0, 4))]
    return {"records": records, "documents": docs, "schedule": [{"date": "2026-12-01", "kind": "предстоящий", "name": "Rocket", "status": "Go",
                                                                   "mission": "M", "description": "D"}] * rng.randint(0, 3),
            "markets": [{"source": "Manifold", "question": "Will it?", "probability": 0.4, "close": "2026-12-31", "resolved": False, "resolution": "",
                         "volume": 10, "url": "u"}] * rng.randint(0, 2),
            "status": [("RSS", "ok: 5")] * rng.randint(0, 2)}


PASSPORTS = [
    {"passport_id": "p1", "forecast_question": "Will cameras sell?", "resolution_criterion": "12% growth", "trusted_domains": ["reuters.com"]},
    {"passport_id": "p2", "forecast_question": "Q", "trusted_domains": ["bad"]},
    {"passport_id": "p3", "forecast_question": "Q", "verification_source": "canon.com official"},
    {"passport_id": "p4"},
]
REQUIRED_RAW = [{"name": "Рост", "groups": [["camera", "lens"]], "needs_number": True}, {"name": "Отзыв", "groups": [["recall"]]}]


def make_opts(rng, tmp, extra):
    manual = None
    if rng.random() < 0.5:
        manual = Path(tmp) / f"manual{rng.randint(0, 10 ** 9)}"
        manual.mkdir()
        (manual / "a.txt").write_text("Camera sales rose 12% in the quarter. Recall of lens units 5 percent. " * 8, encoding="utf-8")
    opts = {"queries": [{"label": "main", "lang": "en", "query": "camera sales"}, {"label": "ru", "lang": "ru", "query": "камеры продажи"}][:rng.randint(0, 2)],
            "themes": rng.choice([THEMES, THEMES[:1], []]), "topic_terms": rng.choice([None, ["camera", "lens"], ["sales"]]),
            "required_data": v20.normalize_required_data(rng.choice([REQUIRED_RAW, REQUIRED_RAW[:1], None])),
            "fulltext_top": rng.choice([0, 3, 40]), "resolve_gnews": rng.random() < 0.5, "pack_events": rng.choice([5, 80]),
            "per_theme": rng.choice([2, 12]), "extra": extra, "manual_dir": str(manual) if manual else None}
    if rng.random() < 0.5:
        opts["event_window"] = rng.choice([1, 3, 7])
    return opts


GOOD = "<html><body><p>" + "Camera shipments rose 12% to 3 million units in the quarter, the lens maker said. " * 6 + "</p></body></html>"


def fake_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    if "/dead" in url:
        return None, {"status": 404, "error": "gone"}
    return GOOD, {"status": 200, "error": None}


def fake_decode(link):
    return "https://resolved.example/" + link.split("CBMi")[-1].split("?")[0], {"status": 200, "error": None}


def frozen():
    stack = ExitStack()
    now, iso = (lambda: FROZEN), (lambda: FROZEN.isoformat())
    for module, name, value in ((v20, "utc_now", now), (v20, "iso_now", iso), (common, "utc_now", now), (common, "iso_now", iso),
                                (reports, "utc_now", now), (reports, "iso_now", iso), (analysis, "utc_now", now),
                                (v20, "request_text", fake_text), (fulltext, "request_text", fake_text),
                                (v20, "decode_gnews_online", fake_decode), (fulltext, "decode_gnews_online", fake_decode)):
        stack.enter_context(mock.patch.object(module, name, value))
    stack.enter_context(mock.patch.object(time, "sleep", lambda s: None))
    stack.enter_context(mock.patch.object(time, "time", lambda: 1000.0))
    return stack


# ---------------- подсказки и выжимка ----------------

print("reports: подсказки для выжимки")
for seed in range(60):
    rng = random.Random(seed)
    records = make_gdelt(rng)["records"] + [dict(r, link=r["link"]) for r in make_news(rng)["records"]]
    rng.shuffle(records)
    records = records[:30]
    check(f"repeated_titles {seed}", reports.repeated_titles(records) == v20.repeated_titles(records))
    check(f"repeated_titles limit {seed}", reports.repeated_titles(records, 2) == v20.repeated_titles(records, 2))
    for threshold in (0.9, 0.7):
        check(f"similar_title_groups {seed} {threshold}", reports.similar_title_groups(records, threshold, 5) == v20.similar_title_groups(records, threshold, 5))
    check(f"top_words {seed}", reports.top_words(records, 7) == v20.top_words(records, 7))
    points = [{"value": rng.choice([1, 2, 3, 2, 1, 50, 2]), "views": rng.randint(0, 9)} for _ in range(rng.randint(0, 20))]
    for key, minimum in (("value", 7), ("views", 7), ("value", 3)):
        check(f"find_spikes {seed} {key}", reports.find_spikes(points, key, minimum) == v20.find_spikes(points, key, minimum))
    timeline, wiki = make_timeline(rng), make_wiki(rng)
    check(f"build_numeric_series {seed}", reports.build_numeric_series(timeline, wiki) == v20.build_numeric_series(timeline, wiki))
check("find_spikes: ровный ряд без всплесков", reports.find_spikes([{"value": 5}] * 10) == [])
check("find_spikes: мало точек", reports.find_spikes([{"value": 1}] * 3) == [])
check("repeated_titles: без повторов пусто", reports.repeated_titles([{"title": "A b c d", "title_norm": "a b c d"}]) == [])

print("reports: выжимка")
with tempfile.TemporaryDirectory() as tmp, frozen():
    for seed in range(60):
        rng = random.Random(seed + 300)
        gdelt, news, timeline, wiki = make_gdelt(rng), make_news(rng), make_timeline(rng), make_wiki(rng)
        args = ("camera", "camera sales", "camera sales when:30d", rng.choice([7, 30]))
        a = v20.make_digest(*args, gdelt, timeline, news, wiki)
        b = reports.make_digest(*args, gdelt, timeline, news, wiki)
        check(f"make_digest {seed}", a == b)
        for limit in (None, 0, 3):
            pa, pb = Path(tmp) / "a.txt", Path(tmp) / "b.txt"
            with mock.patch.object(v20, "DIGEST_LIMIT", 80 if limit is None else limit):
                v20.write_digest(pa, a, gdelt, timeline, news, wiki, {})
            reports.write_digest(pb, b, gdelt, timeline, news, wiki, {}, digest_limit=limit)
            check(f"write_digest {seed} limit={limit}", pa.read_text(encoding="utf-8") == pb.read_text(encoding="utf-8"))

# ---------------- create_reports целиком ----------------

print("reports: create_reports целиком, сверка файлов и консоли")
FILES = (".json", "_digest.txt", "_dropped_off_topic.txt", "_ai_pack.txt")
sizes, themed, with_fulltext, with_extra = [], 0, 0, 0
with tempfile.TemporaryDirectory() as tmp:
    for seed in range(40):
        rng = random.Random(seed + 900)
        gdelt, news, timeline, wiki = make_gdelt(rng), make_news(rng), make_timeline(rng), make_wiki(rng)
        extra = make_extra(rng)
        opts = make_opts(rng, tmp, extra)
        passport = copy.deepcopy(rng.choice(PASSPORTS))
        topic = rng.choice(["camera market", "Камеры 2026", "!!!"])
        run_id = rng.choice([None, "RUN1_abc"])
        digest_limit = rng.choice([None, 4])
        if digest_limit:
            opts["digest_limit"] = digest_limit
        global_run = "G1" if (run_id is None and rng.random() < 0.3) else ""
        dir_a, dir_b = Path(tmp) / f"a{seed}", Path(tmp) / f"b{seed}"
        dir_a.mkdir()
        dir_b.mkdir()
        args = ("camera", "camera sales", "camera sales when:30d", rng.choice([30, 60]))
        call = lambda module, **extra_kw: module.create_reports(topic, args[1], args[2], args[3], copy.deepcopy(gdelt), copy.deepcopy(timeline),
                                                                  copy.deepcopy(news), copy.deepcopy(wiki), {"d": 1}, passport=copy.deepcopy(passport),
                                                                  opts=copy.deepcopy(opts), **extra_kw)
        with frozen(), mock.patch.object(v20, "REPORT_DIR", dir_a), mock.patch.object(common, "REPORT_DIR", dir_b), \
                mock.patch.object(v20, "RUN_ID", global_run), mock.patch.object(v20, "DIGEST_LIMIT", digest_limit or 80):
            _, out_a = silent(lambda: call(v20, run_id=run_id))
            _, out_b = silent(lambda: call(reports, run_id=run_id or (global_run or None)))
        files_a, files_b = sorted(p.name for p in dir_a.iterdir()), sorted(p.name for p in dir_b.iterdir())
        check(f"сценарий {seed}: набор файлов", files_a == files_b and len(files_a) == 4, f"{files_a} {files_b}")
        for name_a, name_b in zip(files_a, files_b):
            ta, tb = (dir_a / name_a).read_text(encoding="utf-8"), (dir_b / name_b).read_text(encoding="utf-8")
            check(f"сценарий {seed}: {name_a.split('_', 1)[-1][-22:]}", ta == tb)
        check(f"сценарий {seed}: консоль", out_a.replace(str(dir_a), "<DIR>") == out_b.replace(str(dir_b), "<DIR>"),
              "\n".join(__import__("difflib").unified_diff(out_a.replace(str(dir_a), "<DIR>").split("\n"), out_b.replace(str(dir_b), "<DIR>").split("\n"), lineterm="", n=0)))
        report = json.loads((dir_b / next(n for n in files_b if n.endswith(".json"))).read_text(encoding="utf-8"))
        sizes.append(len(report["events"]))
        themed += any(e["theme"] not in ("Прочее", "Все события") for e in report["events"])
        with_fulltext += any((e.get("fulltext") or {}).get("status") == "ok" for e in report["events"])
        with_extra += bool(extra and extra["documents"])
    check("сценарии содержательные: есть события", sum(1 for s in sizes if s > 3) > 20, str(sizes))
    check("сценарии содержательные: есть темы", themed > 10, str(themed))
    check("сценарии содержательные: есть полные тексты", with_fulltext > 5, str(with_fulltext))
    check("сценарии содержательные: есть первоисточники", with_extra > 8, str(with_extra))

print("reports: особые случаи")
with tempfile.TemporaryDirectory() as tmp, frozen(), mock.patch.object(common, "REPORT_DIR", Path(tmp)):
    rng = random.Random(1)
    out, text = silent(reports.create_reports, "t", "q", "g", 30, make_gdelt(rng), [], make_news(rng), {}, {}, passport=None, run_id="X", opts=None)
    names = sorted(p.name for p in Path(tmp).iterdir())
    check("passport=None и opts=None не падают", names == ["t_X.json", "t_X_ai_pack.txt", "t_X_digest.txt", "t_X_dropped_off_topic.txt"], str(names))
    data = json.loads((Path(tmp) / "t_X.json").read_text(encoding="utf-8"))
    check("версия и схема в JSON", data["version"] == common.VERSION and data["schema_version"] == common.SCHEMA_VERSION and data["run_id"] == "X")
    check("реестр источников", list(data["source_registry"]) == ["gdelt", "google_news", "wikipedia"])
    check("в выжимке версия", (Path(tmp) / "t_X_digest.txt").read_text(encoding="utf-8").startswith(f"TREND COLLECTOR {common.VERSION}"))
    out, text = silent(reports.create_reports, "t", "q", "g", 30, make_gdelt(rng), [], make_news(rng), {}, {}, passport={}, run_id=None, opts={})
    check("без run_id в имени отметка времени", any(p.name.startswith("t_20261128_120000") for p in Path(tmp).iterdir()))
    check("только текущий запуск: сообщение в консоли", "Отчёт содержит только текущий запуск" in text)

print("reports: записи дополнительных источников, сырые и нормализованные")
with tempfile.TemporaryDirectory() as tmp, frozen():
    for seed in range(10):
        rng = random.Random(seed + 4000)
        gdelt, news, timeline, wiki = make_gdelt(rng), make_news(rng), make_timeline(rng), make_wiki(rng)
        extra_raw = None
        while extra_raw is None:
            extra_raw = make_extra(rng)
        extra_norm = dict(extra_raw, records=[common.normalize_article_record(r, r.get("source_id", "rss")) for r in extra_raw["records"]])
        texts = []
        for label, extra in (("raw", extra_raw), ("norm", extra_norm)):
            out_dir = Path(tmp) / f"{label}{seed}"
            out_dir.mkdir()
            with mock.patch.object(common, "REPORT_DIR", out_dir):
                silent(reports.create_reports, "t", "q", "g", 30, copy.deepcopy(gdelt), copy.deepcopy(timeline), copy.deepcopy(news),
                       copy.deepcopy(wiki), {}, passport={}, run_id="R", opts={"extra": copy.deepcopy(extra), "themes": THEMES, "fulltext_top": 0})
            texts.append({p.name: p.read_text(encoding="utf-8") for p in out_dir.iterdir()})
        check(f"extras сырые = нормализованные {seed}", texts[0] == texts[1])
        check(f"extras содержательные {seed}", len(extra_raw["records"]) == 0 or "Feed" in texts[1]["t_R.json"])

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
