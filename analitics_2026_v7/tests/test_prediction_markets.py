"""
tests/test_prediction_markets.py: sources/prediction_markets.py сверяется с trend_collector_v20.py на заглушке
ответов (без сети, без пауз): рынки, статусы, адреса запросов, фильтр по словам темы, дубли, разные формы ответов.
"""

import importlib.util
import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import prediction_markets as new

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

MANIFOLD = [
    {"question": "Will Starship reach orbit in 2026?", "probability": 0.62, "closeTime": 1798675200000,
     "isResolved": False, "volume": 1234.5, "url": "https://manifold.markets/a"},
    {"question": "Will Starship reach orbit in 2026?", "probability": 0.5, "url": "dup"},          # дубль
    {"question": "Starship catch resolved", "probability": 1, "closeTime": 0, "isResolved": True,
     "resolution": "YES", "volume": 10, "url": "https://manifold.markets/b"},
    {"question": "Will the Warner deal close?", "probability": 0.3, "url": "https://manifold.markets/c"},
    {"question": None, "probability": 0.1},
]
POLY = {"events": [
    {"title": "Starship event", "slug": "starship-event", "endDate": "2026-12-31T00:00:00Z", "markets": [
        {"question": "Starship orbit by Dec?", "outcomes": '["Yes", "No"]', "outcomePrices": '["0.41", "0.59"]',
         "closed": False, "volume": "9000", "endDate": "2026-12-31T00:00:00Z"},
        {"question": "", "outcomes": ["No", "Yes"], "outcomePrices": ["0.7", "bad"], "closed": True, "volume": 5},
        {"question": "Starship orbit by Dec?", "outcomes": "[]", "outcomePrices": "[]"},                # дубль
        {"question": "Starship no yes outcome", "outcomes": "not json", "outcomePrices": None, "endDate": None},
    ]},
    {"title": "Other", "slug": "other", "markets": [{"question": "Unrelated thing", "outcomes": '["Yes"]',
                                                       "outcomePrices": '["0.9"]'}]},
    {"title": "No markets", "slug": "nm", "markets": None},
]}

ANSWERS = {
    ("manifold", "starship"): MANIFOLD, ("polymarket", "starship"): POLY,
    ("manifold", "empty"): [], ("polymarket", "empty"): {"events": []},
    ("manifold", "weird"): {"error": "x"}, ("polymarket", "weird"): [1],
    ("manifold", "same"): MANIFOLD, ("polymarket", "same"): POLY,
}

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


class Stub:
    def __init__(self):
        self.calls = []

    def __call__(self, url, retries=3, contact_wiki=False):
        self.calls.append((url, retries, contact_wiki))
        site = "manifold" if "manifold" in url else "polymarket"
        phrase = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                                      .get("term", urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("q", [""]))[0])
        if (site, phrase) in ANSWERS:
            return ANSWERS[(site, phrase)], {"status": 200, "error": None}
        return None, {"status": 500, "error": "Server Error " * 10}


def run(module, phrases, terms):
    stub, sleeps = Stub(), []
    saved = (module.request_json, module.time.sleep)
    module.request_json, module.time.sleep = stub, sleeps.append
    try:
        out = module.collect_prediction_markets(phrases, terms)
    finally:
        module.request_json, module.time.sleep = saved
    return out, stub.calls, sleeps


cases = [
    ("по теме", ["starship"], ["starship"]),
    ("без слов темы: всё", ["starship"], []),
    ("слов темы нет в вопросах", ["starship"], ["camera"]),
    ("короткое слово темы с границей", ["starship"], ["war"]),
    ("дубли между фразами", ["starship", "same"], ["starship"]),
    ("пусто и странные ответы", ["empty", "weird"], ["starship"]),
    ("сеть недоступна", ["nothing here", "starship"], ["starship"]),
    ("кириллица и пробелы", ["космос корабль"], []),
    ("нет фраз", [], ["starship"]),
]
for name, phrases, terms in cases:
    a, b = run(v20, phrases, terms), run(new, phrases, terms)
    for j, what in enumerate(("результат", "запросы", "паузы")):
        check(f"{name}: {what}", a[j] == b[j], f"\n   v20: {a[j]}\n   new: {b[j]}")

(markets, status), calls, sleeps = run(new, ["starship"], ["starship"])
by_q = {m["question"]: m for m in markets}
check("Manifold: дата закрытия", by_q["Will Starship reach orbit in 2026?"]["close"] == "2026-12-31", str(by_q))
check("Manifold: closeTime=0 даёт пустую дату", by_q["Starship catch resolved"]["close"] == "")
check("Manifold: решённый рынок", by_q["Starship catch resolved"]["resolved"] and by_q["Starship catch resolved"]["resolution"] == "YES")
check("Manifold: дубль убран", sum(1 for m in markets if m["question"] == "Will Starship reach orbit in 2026?") == 1)
check("Polymarket: вероятность из Yes", by_q["Starship orbit by Dec?"]["probability"] == 0.41)
check("Polymarket: нет исхода Yes = None", by_q["Starship no yes outcome"]["probability"] is None)
check("Polymarket: ссылка по slug", by_q["Starship orbit by Dec?"]["url"] == "https://polymarket.com/event/starship-event")
check("Polymarket: дата из события", by_q["Starship no yes outcome"]["close"] == "2026-12-31")
check("статусы по обоим сайтам", [s[0] for s in status] == ["Manifold «starship»", "Polymarket «starship»"])
check("по два запроса на фразу и пауза после каждого", len(calls) == 2 and sleeps == [new.REQUEST_PAUSE] * 2)
check("retries=2, без contact_wiki", all(c[1] == 2 and not c[2] for c in calls))
check("текст ошибки обрезан", len(run(new, ["zzz"], [])[0][1][0][1]) < 120)

print("prediction_markets: collect(ctx)")
res = new.collect(common.SourceContext(days=30, config={}))
check("без фраз пустой результат", not res.markets and not res.status)
saved = (new.request_json, new.time.sleep)
new.request_json, new.time.sleep = Stub(), (lambda s: None)
try:
    res = new.collect(common.SourceContext(days=30, topic_terms=["starship"],
                                           config={"phrases": ["starship", "", None, 5, "  "]}))
finally:
    new.request_json, new.time.sleep = saved
check("collect: рынки, без записей", len(res.markets) == 5 and not res.records, str(len(res.markets)))
check("collect: статусы", len(res.status) == 2)
check("collect: as_dict", set(res.as_dict()) == {"records", "documents", "schedule", "markets", "status"})

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
