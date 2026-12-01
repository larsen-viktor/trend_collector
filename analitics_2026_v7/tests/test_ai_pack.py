"""
tests/test_ai_pack.py: ai_pack.py сверяется с trend_collector_v20.py: файл пакета для ИИ (write_ai_pack) и выбор событий
(select_pack_events) на сотне случайных наборов: паспорт, события по темам с полным текстом и без, достаточность данных,
динамика тем, слова без темы, первоисточники, расписание, рынки прогнозов, ручные материалы, лимиты показа.
"""

import copy
import importlib.util
import random
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ai_pack
import analysis
import common
import events as events_mod
from filters import assign_themes

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


THEMES = [("Камеры", ["camera", "mirrorless"]), ("Объективы", ["lens", "объектив"]), ("Рынок", ["sales", "prices", "market"])]
HEADS = ["Camera sales rise 12% in Q3", "Lens prices fall after weak demand", "Mirrorless market grows to $33M", "Объектив подешевел на 5%",
         "Factory recall hits camera maker", "Weather report for the weekend", "Sensor shortage again", "Tariff on cameras raised to 25%"]
SOURCES = ["Reuters", "BBC", "Интерфакс", "dpreview.com", "CNN"]


def make_data(seed):
    rng = random.Random(seed)
    records = []
    for i in range(rng.randint(0, 45)):
        base = rng.choice(HEADS)
        title = base + rng.choice(["", " today", " - " + rng.choice(SOURCES), " report"])
        url = rng.choice([f"https://{rng.choice(['a', 'b', 'c'])}.example/{i}", f"https://news.google.com/rss/articles/CBMi{rng.randint(1, 9999)}?oc=5"])
        records.append(common.normalize_article_record({
            "title": title, "link": url, "source": rng.choice(SOURCES), "published": f"202611{rng.randint(1, 28):02d}",
            "full_text": ""}, "rss"))
    evs = events_mod.build_events(records, 3)
    assign_themes(evs, THEMES if rng.random() < 0.85 else [])
    for event in evs:
        kind = rng.random()
        if kind < 0.4:
            event["fulltext"] = {"status": "ok", "url": "https://x.example/a", "source": rng.choice(SOURCES), "chars": rng.randint(300, 8000),
                                 "text": "t", "facts": [f"Fact {k} says 12% of {k} units." for k in range(rng.randint(0, 7))],
                                 "numbers_detail": [], "quotes": [f"Quote number {k} is long enough to count here" for k in range(rng.randint(0, 3))]}
        elif kind < 0.6:
            event["fulltext"] = {"status": "failed", "attempts": ["x"]}
    return records, evs


def make_extras(rng):
    docs = []
    for i in range(rng.randint(0, 5)):
        kind = rng.choice(["regulator", "official", "schedule", "other"])
        name = f"Document {i} about cameras"
        doc = {"label": f"L{i}", "name": name, "url": f"https://doc.example/{i}", "date": rng.choice(["2026-05-01", "", "2026-11-01"]),
               "kind": kind, "text": (name + ". " + rng.choice(["Duty 25% on 1,200 cameras.", "", "A " * 50])) if kind == "regulator"
               else "Official page text with numbers 12% and more words. " * rng.randint(1, 120),
               "facts": [f"Official fact {k} 12%." for k in range(rng.randint(0, 6))], "numbers": []}
        if kind == "regulator" and rng.random() < 0.7:
            doc["agency"] = "Commerce"
        docs.append(doc)
    schedule = [{"date": f"2026-1{rng.randint(0, 2)}-{rng.randint(10, 28)}", "kind": rng.choice(["предстоящий", "прошедший"]), "name": f"Rocket {i}",
                 "status": "Go", "mission": "M", "description": rng.choice(["", "Desc " * 80])} for i in range(rng.randint(0, 30))]
    markets = [{"source": rng.choice(["Manifold", "Polymarket"]), "question": f"Will thing {i} happen?",
                "probability": rng.choice([None, 0.0, 0.37, 1, "n/a"]), "close": rng.choice(["", "2026-12-31"]),
                "resolved": rng.random() < 0.3, "resolution": rng.choice(["", "YES"]), "volume": rng.choice([None, 0, 12.5, 9000]),
                "url": "https://m.example"} for i in range(rng.randint(0, 18))]
    status = [(f"Источник {i}", "ok: 5") for i in range(rng.randint(0, 3))]
    return {"documents": docs, "schedule": schedule, "markets": markets, "status": status, "records": []}


PASSPORTS = [{}, {"forecast_question": "Will X happen?", "resolution_criterion": "Y", "deadline": "2027", "geography": "world", "subject": "cams",
                  "verification_source": "canon.com", "evidence_for": ["a", "b"], "evidence_against": ["c"], "historical_reference_group": "past launches"},
             {"forecast_question": "Q", "evidence_for": []}]


def run_both(seed, tmp):
    rng = random.Random(seed + 500)
    records, evs = make_data(seed)
    themes = THEMES[:rng.randint(1, 3)]
    names = [n for n, _ in themes] if rng.random() < 0.9 else []
    items = [{"name": f"P{i}", "groups": [rng.sample(["camera", "lens", "sales", "recall", "tariff"], rng.randint(1, 3))],
              "needs_number": rng.random() < 0.4, "completion": rng.random() < 0.5} for i in range(rng.randint(0, 4))]
    docs = [{"name": "m.txt", "chars": 900, "text": "Manual text. " * 300, "facts": [f"Manual fact {k}." for k in range(rng.randint(0, 10))], "numbers": []}
            for _ in range(rng.randint(0, 2))]
    sufficiency = analysis.check_required_data(items, copy.deepcopy(evs), docs, None) if items else []
    must_show = {e["event_id"] for e in evs if rng.random() < 0.15} | ({"S99"} if rng.random() < 0.2 else set())
    trend = analysis.theme_trends(records, themes, 60, date(2026, 11, 28))
    other = analysis.other_theme_terms(evs)
    extras = make_extras(rng) if rng.random() < 0.75 else None
    kwargs = dict(theme_names=names, sufficiency=sufficiency, manual_docs=docs or None,
                  query_lines=rng.choice([None, [], ["- main (en): camera | Google News: 5 (новых 3), GDELT: 4 (новых 2)"]]),
                  per_theme=rng.choice([1, 3, 12]), must_show=must_show, extras=extras, trend=trend, other_terms=other,
                  trusted=rng.choice([None, [], ["reuters.com", "canon.com"]]))
    args = (copy.deepcopy(rng.choice(PASSPORTS)), evs, "camera sales", rng.choice([30, 60]), rng.choice([5, 20, 80]),
            rng.choice([{}, {"ok": 5, "failed": 2, "fetch_failed": 1}]))
    out = []
    for module, name in ((v20, "a.txt"), (ai_pack, "b.txt")):
        path = Path(tmp) / name
        module.write_ai_pack(path, *copy.deepcopy(args[:1]), *copy.deepcopy(args[1:]), **copy.deepcopy(kwargs))
        out.append(path.read_text(encoding="utf-8"))
    return out, evs, kwargs, args


print("ai_pack: сверка файлов с v20")
nonempty_events = with_extras = with_hidden = 0
with tempfile.TemporaryDirectory() as tmp:
    for seed in range(120):
        (a, b), evs, kwargs, args = run_both(seed, tmp)
        check(f"набор {seed}: файл пакета", a == b)
        nonempty_events += len(evs) > 5
        with_extras += bool(kwargs["extras"]) and len(kwargs["extras"]["documents"]) > 0
        with_hidden += "не показаны" in b
    check("наборы содержательные: много событий", nonempty_events > 60, str(nonempty_events))
    check("наборы содержательные: есть первоисточники", with_extras > 30, str(with_extras))
    check("наборы содержательные: часть событий скрыта лимитом", with_hidden > 10, str(with_hidden))

print("ai_pack: выбор событий")
for seed in range(120):
    rng = random.Random(seed)
    _, evs = make_data(seed)
    order = [n for n, _ in THEMES] + [ai_pack.OTHER_THEME, "Все события"]
    must = {e["event_id"] for e in evs if rng.random() < 0.2}
    for per_theme, limit in ((1, 100), (3, 4), (12, 2), (0, 100), (5, 0)):
        a = v20.select_pack_events(copy.deepcopy(evs), order, per_theme, must, limit)
        b = ai_pack.select_pack_events(copy.deepcopy(evs), order, per_theme, must, limit)
        check(f"select {seed} {per_theme}/{limit}", a == b)

print("ai_pack: особые случаи")
check("инструкция как в v20", ai_pack.AI_PROMPT == v20.AI_PROMPT and "[E03]" in ai_pack.AI_PROMPT)
check("пустая выборка", ai_pack.select_pack_events([], ["Камеры"], 5, set(), 10) == ([], {"Камеры": 0}))
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "empty.txt"
    ai_pack.write_ai_pack(path, {}, [], "t", 30, 80, {})
    text = path.read_text(encoding="utf-8")
    check("пустой пакет содержит инструкцию и паспорт", text.startswith("ЗАДАЧА") and "ПАСПОРТ ПРОГНОЗА" in text and "forecast_question: " in text)
    check("пакет в utf-8 с переводом строки в конце", text.endswith("\n") and "СОБЫТИЯ ИЗ НОВОСТЕЙ" in text)

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
