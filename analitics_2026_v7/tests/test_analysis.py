"""
tests/test_analysis.py: analysis.py сверяется с trend_collector_v20.py: пометки предложений (отрицание, план),
числа, required_data, доверенные домены, проверка достаточности данных, динамика тем, слова событий без темы.
Сравнение на случайных (воспроизводимых) наборах событий, документов, пунктов паспорта и публикаций.
"""

import copy
import importlib.util
import random
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import analysis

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


# ---------------- пометки и числа ----------------

SENTENCES = [
    "The company has not yet shipped the camera.", "Canon plans to launch a new lens next year.", "Sales rose 12% in 2025.",
    "It will be released in March.", "It may be delayed.", "It will rain tomorrow.", "Nobody has seen the sensor yet.",
    "The target is 5 million units.", "Прототип ещё не был испытан.", "Компания планирует выпуск в 2027 году.",
    "Цель — 3 млн штук.", "Они никогда не проводили такие испытания.", "Shipments reached 3,5 million.", "Unproven technology.",
    "The goal is upcoming.", "She hasn’t finished.", "He haven't started", "No camera yet.", "Without first testing.",
    "Aims to reach 10 percent.", "scheduled for Friday", "Hopes were high.", "A couldn't-be-plan", "", None,
    "It could be anything.", "may become", "may happen", "will grow", "they expect it", "expected delivery",
]
for sentence in SENTENCES:
    check(f"sentence_tag {sentence!r}", analysis.sentence_tag(sentence) == v20.sentence_tag(sentence))
for text in ("In 2026 sales rose", "12 000 units", "113 , 5 kg", "year 1999 and 2005", "no numbers", "", None, "1.5", "20", "2026.5", ".5%", "a1b",
             "2019, 2020, 2021", "price $5"):
    check(f"_has_number {text!r}", analysis._has_number(text) == v20._has_number(text))

print("analysis: required_data и домены")
raw_items = [[{"name": "Рынок", "groups": ["camera", "lens"]}, {"name": "Число", "groups": [["camera"], ["sales", "shipments"]],
                                                                    "needs_number": True, "completion": True},
              {"name": "Через any", "any": ["sensor"]}, {"name": "", "groups": ["x"]}, {"name": "Пусто", "groups": []}, "строка", None,
              {"name": " Пробелы ", "groups": [" a ", [" b ", ""], []]}], None, [], "oops", [{"name": "x"}]]
for raw in raw_items:
    check(f"normalize_required_data {str(raw)[:30]!r}", analysis.normalize_required_data(raw) == v20.normalize_required_data(raw))
passports = [None, {}, {"trusted_domains": ["Reuters.com", "https://www.bbc.co.uk/news", "bad", "site.org:8080", "reuters.com"]},
             {"trusted_domains": "a.com, b.org; c.net d.io"}, {"verification_source": "Canon official site canon.com; and nikon.com."},
             {"verification_source": "no domains here"}, {"trusted_domains": [], "verification_source": "x.com (official)"},
             {"trusted_domains": ["UPPER.COM", "sub.domain.example.com", "localhost", "1.2.3"]}]
for passport in passports:
    check(f"trusted_domains {str(passport)[:40]!r}", analysis.trusted_domains(passport) == v20.trusted_domains(passport))
for url in ("https://www.reuters.com/a", "https://news.reuters.com/a", "https://evilreuters.com/a", "http://reuters.com:8080/x", "", None,
            "reuters.com/a", "https://REUTERS.com", "https://a.b.reuters.com.evil.org"):
    for domains in ([], ["reuters.com"], ["reuters.com", "bbc.co.uk"]):
        check(f"domain_trusted {url!r} {domains}", analysis.domain_trusted(url, domains) == v20.domain_trusted(url, domains))

# ---------------- случайные наборы для check_required_data ----------------

WORDS = ["camera", "lens", "sensor", "mirrorless", "sales", "shipments", "tariff", "factory", "recall", "profit"]
PHRASES = ["{w} deliveries reached 3 million units in the quarter", "the company has not yet started {w} production",
           "plans to expand {w} output by 12%", "{w} was announced in 2025", "analysts expect {w} demand to grow",
           "{w} revenue was $33M", "nothing about {w} here", "unrelated football news", "the {w} will be released soon",
           "Ещё не было {w} в продаже", "Компания планирует {w} в 2027 году", "Продажи {w} выросли на 5%"]
DOMAINS = ["reuters.com", "news.reuters.com", "bbc.co.uk", "canon.com", "blog.example.org", "evil-reuters.com", ""]


def sentence(rng):
    return rng.choice(PHRASES).format(w=rng.choice(WORDS)).capitalize() + "."


def make_check_data(seed):
    rng = random.Random(seed)
    items = []
    for i in range(rng.randint(1, 5)):
        groups = [rng.sample(WORDS, rng.randint(1, 3)) for _ in range(rng.randint(1, 2))]
        items.append({"name": f"Пункт {i}", "groups": groups, "needs_number": rng.random() < 0.4, "completion": rng.random() < 0.5})
    events = []
    for i in range(rng.randint(0, 8)):
        status = rng.choice(["ok", "ok", "failed", None])
        full = None
        if status == "ok":
            full = {"status": "ok", "url": f"https://{rng.choice(DOMAINS)}/p{i}" if rng.random() < 0.9 else None,
                    "text": " ".join(sentence(rng) for _ in range(rng.randint(1, 6)))}
        elif status == "failed":
            full = {"status": "failed", "attempts": ["x"]}
        events.append({"event_id": f"E{i + 1:02d}", "title": sentence(rng).rstrip("."), "other_titles": [sentence(rng) for _ in range(rng.randint(0, 3))],
                       "fulltext": full, "refs": [{"url": f"https://{rng.choice(DOMAINS)}/r{j}"} for j in range(rng.randint(0, 3))]})
    docs = []
    for i in range(rng.randint(0, 3)):
        doc = {"name": f"d{i}.txt", "text": " ".join(sentence(rng) for _ in range(rng.randint(1, 5)))}
        if rng.random() < 0.5:
            doc["label"] = f"метка {i}"
        if rng.random() < 0.5:
            doc["url"] = f"https://{rng.choice(DOMAINS)}/d{i}"
        docs.append(doc)
    trusted = rng.choice([None, [], ["reuters.com"], ["reuters.com", "canon.com"], ["bbc.co.uk"]])
    return items, events, docs, trusted


print("analysis: check_required_data на случайных наборах")
statuses = set()
for seed in range(300):
    items, events, docs, trusted = make_check_data(seed)
    a = v20.check_required_data(copy.deepcopy(items), copy.deepcopy(events), copy.deepcopy(docs), trusted)
    b = analysis.check_required_data(copy.deepcopy(items), copy.deepcopy(events), copy.deepcopy(docs), trusted)
    check(f"набор {seed}: строки", a == b)
    check(f"набор {seed}: текст для отчёта", analysis.sufficiency_lines(b) == v20.sufficiency_lines(a))
    statuses.update(r["status"] for r in b)
check("наборы содержательные: встретились все статусы", len(statuses) >= 6, str(sorted(statuses)))
check("пустые данные", analysis.check_required_data([], [], [], None) == [] and analysis.sufficiency_lines([]) == [])

# ---------------- динамика тем ----------------

THEMES = [("Камеры", ["camera", "mirrorless"]), ("ИИ", ["ai", "machine learning"]), ("Война", ["war", "conflict"]),
          ("Цены", ["цены", "price"])]
TITLES = ["Camera sales rise", "AI camera announced", "War affects supply", "Цены на камеры выросли", "Said about nothing", "Warner deal",
          "Machine learning in mirrorless", "Price war on cameras", "Sunny weather", "Maine news"]


def make_records(seed):
    rng = random.Random(seed)
    records = []
    for i in range(rng.randint(0, 60)):
        kind = rng.random()
        if kind < 0.1:
            published = ""
        elif kind < 0.2:
            published = "garbage"
        else:
            published = rng.choice(["2026%02d%02d" % (rng.randint(1, 12), rng.randint(1, 28)), "2025%02d%02d" % (rng.randint(9, 12), rng.randint(1, 28)),
                                    "20261105T120000Z"])
        records.append({"record_id": f"r{rng.randint(0, 50)}", "title": rng.choice(TITLES) + (" extra" if rng.random() < 0.3 else ""),
                        "published_at": published})
    return records


print("analysis: динамика тем")
nonempty = 0
for seed in range(150):
    rng = random.Random(seed + 1000)
    records = make_records(seed)
    days = rng.choice([7, 30, 45, 90, 180, 365, 400])
    end = date(2026, rng.randint(1, 12), rng.randint(1, 28))
    themes = rng.choice([THEMES, THEMES[:2], [("Одна", ["camera"])], []])
    a = v20.theme_trends(copy.deepcopy(records), themes, days, end)
    b = analysis.theme_trends(copy.deepcopy(records), themes, days, end)
    check(f"темы {seed}: данные", a == b)
    check(f"темы {seed}: строки", analysis.theme_trend_lines(b) == v20.theme_trend_lines(a))
    nonempty += bool(b and sum(b["total"]))
check("наборы содержательные: есть публикации в периоде", nonempty > 60, str(nonempty))
frozen = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
for module in (v20, analysis):
    pass
with mock.patch.object(v20, "utc_now", lambda: frozen), mock.patch.object(analysis, "utc_now", lambda: frozen):
    for days in (10, 90, 200):
        check(f"темы без end, {days} дней", analysis.theme_trends(make_records(3), THEMES, days) == v20.theme_trends(make_records(3), THEMES, days))
check("нет тем: None", analysis.theme_trends(make_records(1), [], 30, date(2026, 5, 5)) is None and analysis.theme_trend_lines(None) == [])
trend = analysis.theme_trends([{"record_id": "1", "title": "camera news", "published_at": "20260310"}], [("Камеры", ["camera"])], 30, date(2026, 3, 20))
check("мало данных помечается", "мало данных" in analysis.theme_trend_lines(trend)[5], str(analysis.theme_trend_lines(trend)))
check("короткое слово ai не находится в said", analysis.theme_trends([{"record_id": "1", "title": "He said so", "published_at": "20260310"}],
                                                                  [("ИИ", ["ai"])], 30, date(2026, 3, 20))["rows"]["ИИ"] == [0, 0])

# ---------------- слова событий без темы ----------------

NOISE_TITLES = ["Mirrorless prototype leaked online", "Prototype mirrorless spotted again", "Новая матрица для камер", "Матрица для камер сняли",
                "Random thing happens", "Another random thing", "the and for", "Sensor shortage hits market", "Sensor shortage again today"]


def make_events(seed):
    rng = random.Random(seed)
    return [{"event_id": f"E{i}", "title": rng.choice(NOISE_TITLES), "other_titles": [rng.choice(NOISE_TITLES) for _ in range(rng.randint(0, 2))],
             "theme": rng.choice(["Прочее", "Прочее", "Камеры", None, "Все события"])} for i in range(rng.randint(0, 25))]


print("analysis: слова событий без темы")
for seed in range(100):
    events = make_events(seed)
    for extra, top_w, top_p in ((None, 25, 15), (["random"], 3, 2), (["Prototype"], 25, 15)):
        a = v20.other_theme_terms(events, extra, top_w, top_p)
        b = analysis.other_theme_terms(events, extra, top_w, top_p)
        check(f"слова {seed} {extra}", a == b)
        check(f"строки слов {seed} {extra}", analysis.other_terms_lines(b) == v20.other_terms_lines(a))
check("по умолчанию", analysis.other_theme_terms(make_events(2)) == v20.other_theme_terms(make_events(2)))
check("пустые события", analysis.other_terms_lines(analysis.other_theme_terms([])) == [] and analysis.other_terms_lines(None) == [])

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
