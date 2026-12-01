"""
tests/test_passport.py: passport.py сверяется с trend_collector_v20.py: ввод с клавиатуры (подставной input), загрузка
паспорта из файла (в том числе все ошибки и их тексты), сохранение в папку паспортов, запрос из паспорта,
список поисковых запросов с языками и редакциями. Время заморожено, консольный вывод сравнивается тоже.
"""

import builtins
import contextlib
import copy
import importlib.util
import io
import json
import random
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
import passport as new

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


def call(func, *args, answers=None, **kwargs):
    """Вызов с подставным вводом; возвращает (результат или SystemExit-текст, консоль, оставшиеся ответы)."""
    queue = list(answers or [])

    def fake_input(prompt=""):
        print(prompt, end="")
        if not queue:
            raise EOFError("ответы закончились")
        return queue.pop(0)

    buffer = io.StringIO()
    with mock.patch.object(builtins, "input", fake_input), contextlib.redirect_stdout(buffer):
        try:
            result = ("ok", func(*args, **kwargs))
        except SystemExit as exc:
            result = ("exit", str(exc))
        except EOFError as exc:
            result = ("eof", str(exc))
    return result, buffer.getvalue(), queue


def frozen():
    stack = contextlib.ExitStack()
    now, iso = (lambda: FROZEN), (lambda: FROZEN.isoformat())
    for module, name, value in ((v20, "utc_now", now), (v20, "iso_now", iso), (new, "utc_now", now), (new, "iso_now", iso)):
        stack.enter_context(mock.patch.object(module, name, value))
    return stack


print("passport: ask_value и ask_list")
for answers in (["x"], ["", "", "y"], ["  spaced  "], [""], ["a, b ,, c", ], [",,,"]):
    for kwargs in ({}, {"required": True}, {"default": "dflt"}, {"required": True, "default": "d"}):
        a, b = call(v20.ask_value, "Вопрос", answers=answers, **kwargs), call(new.ask_value, "Вопрос", answers=answers, **kwargs)
        check(f"ask_value {answers} {kwargs}", a == b)
for answers in (["a, b ,, c"], [""], [",,,"], ["один"]):
    check(f"ask_list {answers}", call(v20.ask_list, "Список", answers=answers) == call(new.ask_list, "Список", answers=answers))

print("passport: опрос")
FULL_ANSWERS = ["Will cameras sell?", "12% growth", "2027-01-01", "world", "Cameras", "canon.com", "camera sales", "Canon, Nikon", "CX, NX", "lottery",
                "camera, lens", "en, ru", "main1, main2", "add1", "bg1", "up", "down", "publications, stats", "past launches"]
for answers in (FULL_ANSWERS + ["д"], FULL_ANSWERS + [""], FULL_ANSWERS + ["Н"], FULL_ANSWERS + ["no"], FULL_ANSWERS + ["нет"],
                ["", "Q", "", "", "", "R", "d", "g", "s", "v"] + [""] * 14 + ["д"], ["Q"]):
    with frozen():
        a, b = call(v20.interview_forecast_passport, answers=list(answers)), call(new.interview_forecast_passport, answers=list(answers))
    check(f"interview {len(answers)} ответов, финал {answers[-1]!r}", a == b, f"\n{a[:2]}\n{b[:2]}")
with frozen():
    res = call(new.interview_forecast_passport, answers=list(FULL_ANSWERS + ["д"]))[0][1]
check("опрос: поля и значения", res["entities"] == ["Canon", "Nikon"] and res["research_directions"]["main"] == ["main1", "main2"] and res["collection_days"] == 90)

print("passport: загрузка из файла")
BASE = {"forecast_question": "Q?", "resolution_criterion": "R", "deadline": "2027-01-01", "geography": "world", "subject": "S", "verification_source": "V"}


def variants():
    yield "минимальный", json.dumps(BASE)
    yield "полный", json.dumps(dict(BASE, search_query="x", entities=["a"], themes={"T": ["w"]}, collection_days=30, launch_library="Starship",
                                    bing_news=True, rss_feeds=["https://f"], passport_id="fixed_id", research_directions={"main": ["m"]}))
    yield "нет поля", json.dumps({k: v for k, v in BASE.items() if k != "geography"})
    yield "пустое поле", json.dumps(dict(BASE, subject="   "))
    yield "число вместо строки", json.dumps(dict(BASE, deadline=2027))
    yield "не JSON", "{bad json"
    yield "список вместо объекта", "[1, 2]"
    yield "пустой файл", ""
    for field in ("entities", "aliases", "exclude_terms", "languages", "must_have", "search_queries", "required_data", "rss_feeds", "official_pages",
                  "federal_register_queries", "prediction_markets", "site_searches"):
        yield f"{field} не список", json.dumps(dict(BASE, **{field: "строка"}))
        yield f"{field} null", json.dumps(dict(BASE, **{field: None}))
    for days in (0, -5, "30", 3.5, True, None, 45):
        yield f"collection_days={days!r}", json.dumps(dict(BASE, collection_days=days))


with tempfile.TemporaryDirectory() as tmp, frozen():
    for name, content in variants():
        path = Path(tmp) / "p.json"
        path.write_text(content, encoding="utf-8")
        a, b = call(v20.load_forecast_passport, str(path)), call(new.load_forecast_passport, str(path))
        check(f"load {name}", a == b, f"\n   v20: {a[:2]}\n   new: {b[:2]}")
    a, b = call(v20.load_forecast_passport, str(Path(tmp) / "no.json")), call(new.load_forecast_passport, str(Path(tmp) / "no.json"))
    check("load: файла нет", a[0][0] == "exit" and a[0] == b[0] and a[1] == b[1], f"{a[:2]} {b[:2]}")
    # значения по умолчанию не общие между паспортами (в v20 общие)
    path = Path(tmp) / "p.json"
    path.write_text(json.dumps(BASE), encoding="utf-8")
    first = call(new.load_forecast_passport, str(path))[0][1]
    first["entities"].append("leak")
    first["research_directions"]["main"].append("leak")
    second = call(new.load_forecast_passport, str(path))[0][1]
    check("значения по умолчанию не общие", second["entities"] == [] and second["research_directions"]["main"] == [])

print("passport: сохранение")
with tempfile.TemporaryDirectory() as tmp, frozen():
    for label, kwargs, answers in (("из файла без id", "file", None), ("из файла с id", "file_id", None), ("опрос", None, FULL_ANSWERS + ["д"])):
        dir_a, dir_b = Path(tmp) / f"a_{label}", Path(tmp) / f"b_{label}"
        source = None
        if kwargs:
            source = Path(tmp) / f"{kwargs}.json"
            source.write_text(json.dumps(dict(BASE, passport_id="fixed_id") if kwargs == "file_id" else dict(BASE, subject="Камеры / 2026!")), encoding="utf-8")
        with mock.patch.object(v20, "PASSPORT_DIR", dir_a):
            a = call(v20.collect_forecast_passport, str(source) if source else None, answers=list(answers or []))
        with mock.patch.object(common, "PASSPORT_DIR", dir_b):
            b = call(new.collect_forecast_passport, str(source) if source else None, answers=list(answers or []))
        norm = lambda r, d: (r[0][0], {**r[0][1], "passport_file": str(r[0][1]["passport_file"]).replace(str(d), "<D>")} if r[0][0] == "ok" else r[0][1])
        check(f"collect {label}: паспорт", norm(a, dir_a) == norm(b, dir_b) and a[0][0] == "ok", f"{a[0]} {b[0]}")
        check(f"collect {label}: консоль", a[1].replace(str(dir_a), "<D>") == b[1].replace(str(dir_b), "<D>"))
        files_a = {p.name: p.read_text(encoding="utf-8").replace(str(dir_a), "<D>") for p in dir_a.iterdir()}
        files_b = {p.name: p.read_text(encoding="utf-8").replace(str(dir_b), "<D>") for p in dir_b.iterdir()}
        check(f"collect {label}: файл паспорта", files_a == files_b and len(files_a) == 1, str(list(files_a)))

print("passport: запрос и список запросов")
rng = random.Random(7)
words = ["Canon", "Nikon Z", "  ", "", "Sony", "Fuji film", "Canon"]
for i in range(150):
    p = {"subject": rng.choice(words), "entities": rng.sample(words, rng.randint(0, 3)), "aliases": rng.sample(words, rng.randint(0, 2)),
         "forecast_question": "Question?", "search_query": rng.choice(["", "  ", "explicit query", None])}
    if rng.random() < 0.1:
        del p["search_query"]
    check(f"build_passport_query {i}", new.build_passport_query(p) == v20.build_passport_query(p))
check("запрос из объекта и синонимов", new.build_passport_query({"subject": "Nikon Z", "entities": ["Canon"], "aliases": [], "forecast_question": "Q"})
      == '"Nikon Z" OR Canon')
RAW = ["plain", {"query": "q2", "lang": "RU"}, {"query": "q3", "lang": "xx", "label": "L" * 90}, {"query": "q4", "edition": {"hl": "de", "gl": "DE", "ceid": "DE:de"}},
       {"query": "q5", "edition": {"hl": "fr"}}, {"query": "  "}, {"lang": "en"}, 5, None, {"query": "q6", "gdelt": False, "gdelt_sourcelang": " russian "},
       {"query": "q7", "edition": {"gl": "DE"}}, {"query": "q8", "gdelt": 0}]
for i in range(80):
    raw = rng.sample(RAW, rng.randint(0, len(RAW)))
    p = {"search_queries": raw if rng.random() < 0.9 else None}
    check(f"normalize_search_queries {i}", new.normalize_search_queries(p, "default q") == v20.normalize_search_queries(p, "default q"))
check("без запросов: один основной", new.normalize_search_queries({}, "dq") == [{"query": "dq", "lang": "en", "label": "основной", "edition": new.LANG_EDITIONS["en"],
                                                                                   "gdelt": True, "gdelt_sourcelang": ""}])

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
