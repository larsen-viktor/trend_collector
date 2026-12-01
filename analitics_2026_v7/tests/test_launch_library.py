"""
tests/test_launch_library.py: sources/launch_library.py сверяется с trend_collector_v20.py на заглушке ответов
(без сети, без пауз): расписание, документы, статусы, адреса запросов, ошибки одного из двух запросов.
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import launch_library as new

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

LONG = "Payload mass 4,500 kg to orbit; <b>second</b> stage reuse.   " * 12
UPCOMING = {"results": [
    {"net": "2026-12-05T10:00:00Z", "name": "Rocket B | Sat 2", "status": {"name": "Go"},
     "mission": {"name": "Sat 2", "description": "Deploys 12 satellites."}},
    {"net": "2026-11-30T01:00:00Z", "name": "Rocket A | Sat 1", "status": None, "mission": None},
    {"net": None, "name": "Rocket X | TBD", "status": {"name": "TBD"}, "mission": {"description": LONG}},
]}
PREVIOUS = {"results": [
    {"net": "2026-10-01T00:00:00Z", "name": "Old 1", "status": {"name": "Success"},
     "mission": {"name": "M1", "description": None}},
]}

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


class Stub:
    def __init__(self, upcoming=UPCOMING, previous=PREVIOUS):
        self.calls, self.answers = [], {"upcoming": upcoming, "previous": previous}

    def __call__(self, url, retries=3, contact_wiki=False):
        self.calls.append((url, retries, contact_wiki))
        answer = self.answers["upcoming" if "/upcoming/" in url else "previous"]
        if answer is None:
            return None, {"status": 429, "error": "Too Many Requests " * 10}
        return answer, {"status": 200, "error": None}


def run(module, config, **answers):
    stub, sleeps = Stub(**answers), []
    saved = (module.request_json, module.time.sleep)
    module.request_json, module.time.sleep = stub, sleeps.append
    try:
        out = module.collect_launch_library(config)
    except Exception as exc:
        out = ("EXC", type(exc).__name__)
    finally:
        module.request_json, module.time.sleep = saved
    return out, stub.calls, sleeps


cases = [
    ("строка", "Starship", {}),
    ("строка с пробелом и кириллицей", "Falcon 9 запуск", {}),
    ("словарь", {"search": "ULA", "limit": 3}, {}),
    ("словарь без поиска", {"limit": 5}, {}),
    ("limit строкой", {"search": "x", "limit": "7"}, {}),
    ("limit мусор", {"search": "x", "limit": "много"}, {}),
    ("предстоящие недоступны", "Starship", {"upcoming": None}),
    ("прошедшие недоступны", "Starship", {"previous": None}),
    ("обе недоступны", "Starship", {"upcoming": None, "previous": None}),
    ("пустые результаты", "Starship", {"upcoming": {"results": []}, "previous": {"nothing": 1}}),
]
for name, config, answers in cases:
    a, b = run(v20, config, **answers), run(new, config, **answers)
    for j, what in enumerate(("результат", "запросы", "паузы")):
        check(f"{name}: {what}", a[j] == b[j], f"\n   v20: {a[j]}\n   new: {b[j]}")

(schedule, docs, status), calls, sleeps = run(new, "Starship")
check("расписание отсортировано по дате", [r["date"] for r in schedule] == ["", "2026-10-01", "2026-11-30", "2026-12-05"],
      str([r["date"] for r in schedule]))
check("описание обрезано до 300", len(schedule[0]["description"]) == 300, str(len(schedule[0]["description"])))
check("теги в описании убраны", all("<b>" not in r["description"] for r in schedule))
check("документ: вид и ссылка", docs[0]["kind"] == "schedule" and docs[0]["url"] == "https://thespacedevs.com/llapi")
check("прошедшие в обратном порядке", "ordering=-net" in calls[1][0] and "ordering" not in calls[0][0])
check("две паузы", sleeps == [new.REQUEST_PAUSE] * 2)
check("retries=2", all(c[1] == 2 for c in calls))

print("launch_library: collect(ctx)")
res = new.collect(common.SourceContext(days=30, config={}))
check("без настройки пустой результат", not res.schedule and not res.documents and not res.status)
saved = (new.request_json, new.time.sleep)
new.request_json, new.time.sleep = Stub(), (lambda s: None)
try:
    res = new.collect(common.SourceContext(days=30, config={"launch_library": {"search": "x", "limit": 2}}))
finally:
    new.request_json, new.time.sleep = saved
check("collect: расписание и документы", len(res.schedule) == 4 and len(res.documents) == 4 and not res.records)
check("collect: статусы", [s[0] for s in res.status] == ["Launch Library 2 (предстоящий)", "Launch Library 2 (прошедший)"])
check("collect: as_dict", set(res.as_dict()) == {"records", "documents", "schedule", "markets", "status"})

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
