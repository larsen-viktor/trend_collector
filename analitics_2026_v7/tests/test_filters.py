"""
Тесты filters.py. Запуск из папки TrendCollector:  python tests/test_filters.py
Часть 1: ожидаемые результаты границ слов (заданы вручную).
Часть 2: сверка с trend_collector_v20.py на реальных заголовках и паспортах из tests/data.
"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import filters  # noqa: E402

DATA = ROOT / "tests" / "data"
failed = 0
checked = 0


def check(name, got, expected):
    global failed, checked
    checked += 1
    if got != expected:
        failed += 1
        print(f"  ОШИБКА {name}: получено {got!r}, ожидалось {expected!r}")


def load_v20():
    for path in (ROOT / "trend_collector_v20.py", ROOT.parent / "trend_collector_v20.py"):
        if path.exists():
            spec = importlib.util.spec_from_file_location("v20", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise SystemExit("trend_collector_v20.py не найден: положи его рядом с filters.py")


# ---------- 1. ожидаемые результаты (не сравнение с v20) ----------
print("== границы слов")
CASES = [
    ("Afrofuturism rises in new novels", "afrofuturis", True),
    ("A post-apocalyptic thriller", "post-apocalypt", True),
    ("Hard science fiction lists", "hard sci", True),
    ("Cozy sci-fi novels", "cozy sci", True),
    ("Best cameras of 2026", "camera", True),
    ("Why film photography grows", "photograph", True),
    ("Tariffs hit camera prices", "tariff", True),
    ("price increases announced", "price increase", True),
    ("New lenses from Sigma", "lenses", True),
    ("New lens from Sigma", "lens", True),
    ("New lenses from Sigma", "lens", False),          # короткий термин: «lens» не находит «lenses»
    ("Marsha Wells new novel", "mars", False),
    ("Mars mission update", "mars", True),
    ("Hugo award shortlist", "war", False),
    ("War in the region", "war", True),
    ("Warner Bros studio", "war", False),
    ("said the award was late", "ai", False),
    ("AI funding grows", "ai", True),
    ("The AI-powered camera", "ai-powered", True),
    ("Bonanza of cameras", "camera", False if False else True),   # множественное число находится
    ("Megapixel cameras", "pixel camera", False),
    ("Fujifilm camera", "film camera", False),
    ("Sony Alpha 35mm", "35mm", True),
    ("Ring doorbell camera", "doorbell", True),
    ("Лучшие камеры года", "камер", True),
    ("Планируется запуск", "планир", True),
    ("Мартовские новости", "март", False),   # 4 знака = короткий термин: правая граница, как у «lens» и «lenses»
    ("Март 2026 года", "март", True),
    ("Мартовские новости", "мартов", True),  # основу длиннее 4 знаков пишем как основу
    ("Hugo", "", False),
    ("", "camera", False),
    ("C++ news", "c++", True),
    ("Intel 5G modems", "5g", True),
    ("Pricing", "$", False),
    ("Costs $5", "$", True),
]
for text, term, expected in CASES:
    check(f"term_matches({term!r} в {text!r})", filters.term_matches(text, term), expected)

print("== exclude, must_have, темы")
check("matches_exclude находит", filters.matches_exclude(["cctv", "webcam"], "Best webcam 2026", ""), "webcam")
check("matches_exclude по нескольким полям", filters.matches_exclude(["cctv"], "title", "about CCTV systems"), "cctv")
check("matches_exclude не находит", filters.matches_exclude(["war"], "Hugo award shortlist"), None)
check("matches_exclude пустой список", filters.matches_exclude([], "anything"), None)
check("clean_exclude_terms", filters.clean_exclude_terms([" a ", "", 5, None, "b"]), ["a", "b"])
check("normalize_must_have плоский список", filters.normalize_must_have(["a", "b"]), [["a", "b"]])
check("normalize_must_have группы", filters.normalize_must_have([["a", "b"], ["c"]]), [["a", "b"], ["c"]])
check("normalize_must_have смесь", filters.normalize_must_have(["x", ["a"]]), [["x"], ["a"]])
groups = [["camera", "lens"], ["sony", "canon"]]
check("passes_must_have: обе группы", filters.passes_must_have(groups, "Sony camera"), True)
check("passes_must_have: одна группа", filters.passes_must_have(groups, "Sony TV"), False)
check("passes_must_have: пустые группы", filters.passes_must_have([], "anything"), True)
check("on_topic", filters.on_topic("About cameras", ["camera"]), True)
check("on_topic: нет слов", filters.on_topic("Other", ["camera"]), False)
check("on_topic: пустой список слов", filters.on_topic("Other", []), True)
themes = filters.normalize_themes({"A": ["alpha"], "B": ["beta", "gamma"], "Пустая": [], "": ["x"]})
check("normalize_themes (словарь)", themes, [("A", ["alpha"]), ("B", ["beta", "gamma"])])
check("normalize_themes (список)", filters.normalize_themes([{"name": "A", "words": ["a"]}, {"name": "B"}]), [("A", ["a"])])
check("normalize_themes (мусор)", filters.normalize_themes("text"), [])
check("matching_themes: несколько тем", filters.matching_themes("alpha and gamma", themes), ["A", "B"])
check("theme_of: первая подошедшая", filters.theme_of("alpha and gamma", themes), "A")
check("theme_of: Прочее", filters.theme_of("nothing", themes), filters.OTHER_THEME)
check("theme_of: без тем", filters.theme_of("nothing", []), filters.ALL_EVENTS_THEME)
events = [{"title": "x", "refs": [{"title": "gamma news"}]}, {"title": "nothing", "refs": []}]
filters.assign_themes(events, themes)
check("assign_themes", [e["theme"] for e in events], ["B", filters.OTHER_THEME])

# ---------- 2. сверка с v20 на реальных заголовках и паспортах ----------
print("== сверка с v20")
v20 = load_v20()
titles = [t for t in (DATA / "sample_titles.txt").read_text(encoding="utf-8").splitlines() if t.strip()]
print(f"  заголовков: {len(titles)}")
all_terms = set()
for name in ("photo_passport.json", "sf_passport.json"):
    passport = json.loads((DATA / name).read_text(encoding="utf-8"))
    must = passport.get("must_have")
    exclude = passport.get("exclude_terms")
    themes_raw = passport.get("themes")
    check(f"{name}: normalize_must_have", filters.normalize_must_have(must), v20.normalize_must_have(must))
    check(f"{name}: clean_exclude_terms", filters.clean_exclude_terms(exclude), v20.clean_exclude_terms(exclude))
    check(f"{name}: normalize_themes", filters.normalize_themes(themes_raw), v20.normalize_themes(themes_raw))
    groups = v20.normalize_must_have(must)
    ex = v20.clean_exclude_terms(exclude)
    th = v20.normalize_themes(themes_raw)
    for group in groups:
        all_terms.update(group)
    for _, words in th:
        all_terms.update(words)
    all_terms.update(ex)
    for t in titles:
        check(f"{name}: passes_must_have {t[:40]!r}", filters.passes_must_have(groups, t, "", "src"), v20.passes_must_have(groups, t, "", "src"))
        check(f"{name}: matches_exclude {t[:40]!r}", filters.matches_exclude(ex, t, ""), v20.matches_exclude(ex, t, ""))
        ev = {"title": t, "refs": [{"title": t}]}
        ev2 = {"title": t, "refs": [{"title": t}]}
        filters.assign_themes([ev], th)
        v20.assign_themes([ev2], th)
        check(f"{name}: assign_themes {t[:40]!r}", ev["theme"], ev2["theme"])
        check(f"{name}: on_topic {t[:40]!r}", filters.on_topic(t, groups[0] if groups else []), v20._on_topic(t, groups[0] if groups else []))
        inline = [n for n, words in th if any(v20.term_matches(t, w) for w in words)]
        check(f"{name}: matching_themes == логика theme_trends v20 {t[:40]!r}", filters.matching_themes(t, th), inline)
print(f"  терминов в сверке: {len(all_terms)}")
for term in sorted(all_terms):
    for t in titles:
        if filters.term_matches(t, term) != v20.term_matches(t, term):
            check(f"term_matches({term!r}, {t[:40]!r})", filters.term_matches(t, term), v20.term_matches(t, term))
checked += len(all_terms) * len(titles)
print(f"\nПроверок: {checked}, ошибок: {failed}")
sys.exit(1 if failed else 0)
