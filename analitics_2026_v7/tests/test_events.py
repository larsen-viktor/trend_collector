"""
tests/test_events.py: events.py сверяется с trend_collector_v20.py. На сотне случайных (но воспроизводимых) наборов
публикаций v20.build_events и events.build_events должны дать полностью одинаковые события (заголовки, даты,
источники, числа, ссылки, номера E01...). Отдельно: слова заголовка, сходство заголовков, даты, объединение групп,
числа с фрагментом вокруг (extract_numbers_detail) и особые случаи.
"""

import copy
import importlib.util
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
import events
import textparse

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


# ---------------- генератор наборов публикаций ----------------

EN = ("camera lens sensor mirrorless sales prices tariff launch Canon Nikon Sony Fujifilm record growth drops "
      "quarter profit market share factory Japan China tariffs cameras lenses sensors review leak patent "
      "recall shortage demand supply stock shares falls rises announces unveils partnership").split()
RU = ("камера объектив матрица продажи цены пошлины выпуск рекорд рост снижение квартал прибыль рынок "
      "завод Япония Китай обзор утечка патент отзыв дефицит спрос акции объявила представила").split()
NOISE = "the and for with from that this after over new says said about more than как что для при уже".split()
SOURCES = ["Reuters", "BBC", "The Verge", "dpreview.com", "Интерфакс", "", "Petapixel", "CNN"]
NUMBERS = ["$33M", "12%", "220 thousand units", "5 million", "1,200 cameras", "3.5 billion USD", "99.3%"]


def make_headline(rng, base_words):
    words = list(base_words)
    rng.shuffle(words)
    words = words[:rng.randint(max(3, len(words) - 2), len(words))]
    for _ in range(rng.randint(0, 2)):
        words.insert(rng.randint(0, len(words)), rng.choice(NOISE + EN[:5]))
    if rng.random() < 0.3:
        words.append(rng.choice(NUMBERS))
    if rng.random() < 0.2:
        words = [w + "s" if rng.random() < 0.3 and w.isalpha() else w for w in words]
    return " ".join(words)


def make_dataset(seed):
    rng = random.Random(seed)
    records = []
    n_base = rng.randint(1, 14)
    for b in range(n_base):
        pool = RU if rng.random() < 0.25 else EN
        base = rng.sample(pool, rng.randint(4, 7))
        day0 = rng.randint(1, 20)
        for _ in range(rng.randint(1, 9)):
            title = make_headline(rng, base)
            source = rng.choice(SOURCES)
            if source and rng.random() < 0.5:
                title += rng.choice([" - ", " – ", " — "]) + source
            day = day0 + rng.choice([0, 0, 1, 2, 3, 5, 9, 14])
            published = rng.choice([f"202611{day:02d}", f"202611{day:02d}T120000Z", f"202611{day:02d}120000", "", "garbage", "2026"])
            raw = {"title": title, "link": f"https://{rng.choice(['a', 'b', 'c', 'd.org'])}.example/{b}/{rng.randint(1, 10**6)}",
                   "source": source, "published": published, "description": "x",
                   "full_text": ("Camera sales rose 12% in the quarter. " * rng.choice([1, 50, 400])) if rng.random() < 0.25 else ""}
            records.append(common.normalize_article_record(raw, "rss"))
    for _ in range(rng.randint(0, 25)):   # шум: одиночные заголовки
        raw = {"title": " ".join(rng.sample(EN + RU, rng.randint(3, 8))), "link": f"https://n.example/{rng.randint(1, 10**7)}",
               "source": rng.choice(SOURCES), "published": f"202611{rng.randint(1, 28):02d}"}
        records.append(common.normalize_article_record(raw, "gdelt" if rng.random() < 0.3 else "rss"))
    if records and rng.random() < 0.5:                       # дубль по record_id
        records.append(copy.deepcopy(rng.choice(records)))
    rng.shuffle(records)
    return records


print("events: сверка с v20 на случайных наборах")
rich = merged = 0
N_SETS = 100   # наборов; больше даёт лишь минуты ожидания: сравнение заголовков в v20 медленное
for seed in range(N_SETS):
    records = make_dataset(seed)
    for window in (3, 1, 7):
        a = v20.build_events(copy.deepcopy(records), window)
        b = events.build_events(copy.deepcopy(records), window)
        check(f"набор {seed}, окно {window}", a == b)
        if window == 3:
            rich += any(e["sources_count"] > 1 for e in b)
            merged += any(e["records_count"] > 3 for e in b)
check("наборы содержательные: есть склейки из разных источников", rich > N_SETS // 3, str(rich))
check("наборы содержательные: есть крупные события", merged > N_SETS // 4, str(merged))
check("окно по умолчанию 3", events.build_events(make_dataset(5)) == v20.build_events(make_dataset(5)))

print("events: слова, сходство, даты")
titles = ["Canon cameras sales jump 12% in Q3", "", None, "Камеры продажи выросли — объектив", "The new lenses are here",
          "a b c dd ee", "Prices 2026 rise 100 percent glass glasses class classes boss", "Ünïcode words naïve café"]
for t in titles:
    check(f"title_tokens {t!r}", events.title_tokens(t) == v20.title_tokens(t))
check("стоп-слова и числа не слова", events.title_tokens("the 2026 camera says") == {"camera"})
# как в v20: «ss» на конце не отбрасывается, а «classes» становится «classe» (простое правило, не лемматизация)
check("множественное число сводится", events.title_tokens("cameras glass classes") == {"camera", "glass", "classe"})
for value in ("20261105", "20261105T120000Z", "", None, "garbage", "2026", "20261345", 20261105):
    check(f"record_day {value!r}", events.record_day({"published_at": value}) == v20.record_day({"published_at": value}))
rng = random.Random(1)
for _ in range(300):
    a = {"norm": " ".join(rng.sample(EN, rng.randint(1, 9))), }
    b = {"norm": " ".join(rng.sample(EN, rng.randint(1, 9)))}
    for x in (a, b):
        x["tokens"] = events.title_tokens(x["norm"])
    check("titles_similar", events.titles_similar(a, b) == v20.titles_similar(a, b))

print("events: числа с фрагментом")
for text in ("Sales rose 12% to $33M and 220 thousand units, 12% again.", "113 , 5 kg and 12 000 users", "", None,
             "no numbers here", "x" * 200 + " 5 million " + "y" * 200, "1% 2% 3% 4% 5% 6% 7% 8% 9% 10%"):
    for limit, width in ((8, 60), (3, 10), (20, 100)):
        check(f"extract_numbers_detail {str(text)[:20]!r} {limit}/{width}",
              textparse.extract_numbers_detail(text, limit, width) == v20.extract_numbers_detail(text, limit, width))

print("events: особые случаи")


def rec(title, day, source="Src", url=None, full_text="", rid=None):
    raw = {"title": title, "link": url or f"https://x.example/{abs(hash((title, day)))}", "source": source,
           "published": day, "full_text": full_text}
    r = common.normalize_article_record(raw, "rss")
    if rid:
        r["record_id"] = rid
    return r


check("пустой список", events.build_events([]) == [])
# Группа сливается: A и C не похожи друг на друга, B похоже на обе, B идёт позже по списку
A = rec("alpha beta gamma delta", "20261105")
C = rec("epsilon zeta eta theta", "20261105")
B = rec("alpha beta gamma epsilon zeta eta", "20261105")
out = events.build_events([A, C, B])
check("объединение двух групп", len(out) == 1 and out[0]["records_count"] == 3, str([e["records_count"] for e in out]))
check("объединение совпадает с v20", out == v20.build_events([A, C, B]))
# Окно: одна и та же тема в разные дни
same = [rec("alpha beta gamma delta", "20261101"), rec("alpha beta gamma delta epsilon", "20261120")]
check("далёкие даты не склеиваются", len(events.build_events(same)) == 2)
check("близкие даты склеиваются", len(events.build_events([rec("alpha beta gamma delta", "20261101"),
                                                           rec("alpha beta gamma delta epsilon", "20261103")])) == 1)
# Предел растяжения группы: цепочка по 3 дня не должна тянуться дольше 10 дней
chain = [rec(f"alpha beta gamma w{i} w{i + 1}x", f"202611{1 + 3 * i:02d}") for i in range(6)]
check("цепочка совпадает с v20", events.build_events(chain) == v20.build_events(chain))
check("цепочка не бесконечна", max(e["records_count"] for e in events.build_events(chain)) < 6)
# Дубли record_id
dup = [rec("alpha beta gamma delta", "20261105", rid="same"), rec("other words here now", "20261106", rid="same")]
check("дубль record_id отбрасывается", sum(e["records_count"] for e in events.build_events(dup)) == 1)
# Записи без даты
nodate = [rec("alpha beta gamma delta", ""), rec("alpha beta gamma delta eps", "20261105")]
check("запись без даты склеивается", len(events.build_events(nodate)) == 1)
check("даты события только по записям с датой", events.build_events(nodate)[0]["date_first"] == "2026-11-05")
only_nodate = events.build_events([rec("alpha beta gamma delta", "")])
check("событие без дат: None", only_nodate[0]["date_first"] is None and only_nodate[0]["date_last"] is None)
# Ссылки: не больше 8, с полным текстом вперёд, текст обрезается
many = [rec("alpha beta gamma delta", "20261105", source=f"S{i}", url=f"https://s{i}.example/p",
            full_text=("T" * 9000) if i == 9 else "") for i in range(12)]
ev = events.build_events(many)[0]
check("refs не больше 8", len(ev["refs"]) == 8)
check("ссылка с полным текстом идёт первой", ev["refs"][0].get("full_text") and len(ev["refs"][0]["full_text"]) == textparse.FULLTEXT_MAX_CHARS)
check("источников 8 в списке, всего 12", len(ev["sources"]) == 8 and ev["sources_count"] == 12)
check("other_titles не больше 3", len(ev["other_titles"]) <= 3)
# Номера и тема
many2 = [rec("alpha beta gamma delta", "20261105", source=f"S{i}", url=f"https://s{i}.example/q") for i in range(3)] + [rec("solo different words only", "20261105")]
ev = events.build_events(many2)
check("номера E01, E02", [e["event_id"] for e in ev] == ["E01", "E02"])
check("сначала событие с большим числом источников", ev[0]["sources_count"] == 3)
check("тема не выставлена", all(e["theme"] is None for e in ev) and all(e["fulltext"] is None for e in ev))
check("числа из заголовков", events.build_events([rec("Sales up 12% to $33M for camera makers", "20261105")])[0]["numbers_in_titles"]
      == ["12%", "$33M"])
before = copy.deepcopy(many)
events.build_events(many)
check("build_events не меняет входные записи", before == many)

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
