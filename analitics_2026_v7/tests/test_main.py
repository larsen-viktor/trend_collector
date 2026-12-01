"""
tests/test_main.py: main.py сверяется с trend_collector_v20.py целиком. Один и тот же запуск (аргументы командной строки,
паспорт из файла или опрос с клавиатуры) выполняют v20.main и main.main на одних заглушках сети (без сети, без пауз,
время заморожено). Сравниваются: текст в консоли, паспорт на диске, четыре файла отчёта (JSON, выжимка, отсеянное, пакет для ИИ)
и содержимое базы архива (четыре таблицы). Отдельно: ошибки аргументов, сбой источника, справка.
"""

import builtins
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import importlib.util

import analysis
import archive
import common
import fulltext
import main as new_main
import netstubs
import passport as passport_module
import reports
from sources import bing, federal_register, gdelt, google_news, launch_library, pages, prediction_markets, rss, wikipedia

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
TABLES = ("articles", "gdelt_timeline", "news_rss", "wiki_views")

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


FULL_PASSPORT = {
    "forecast_question": "Will camera sales grow in 2027?", "resolution_criterion": "12% growth reported", "deadline": "2027-12-31", "geography": "world",
    "subject": "Camera market", "verification_source": "canon.com", "passport_id": "camera_fixed",
    "search_queries": [{"query": "camera sales", "lang": "en", "label": "main"}, {"query": "камеры продажи", "lang": "ru", "label": "ru", "gdelt_sourcelang": "russian"},
                       {"query": "lens prices", "lang": "en", "label": "no-gdelt", "gdelt": False}],
    "exclude_terms": ["lottery"], "must_have": [["camera", "lens", "камер"]],
    "themes": {"Камеры": ["camera", "mirrorless"], "Объективы": ["lens", "объектив"], "Рынок": ["sales", "prices", "market"]},
    "required_data": [{"name": "Рост", "groups": [["camera", "lens"]], "needs_number": True}, {"name": "Отзыв", "groups": [["recall"]]}],
    "rss_feeds": ["https://feed.example/ok", "https://feed.example/missing"],
    "official_pages": ["https://page.example/full", {"url": "https://page.example/short", "label": "S"}, "https://page.example/404"],
    "federal_register_queries": ["camera"], "launch_library": {"search": "camera", "limit": 3}, "prediction_markets": ["camera"],
    "site_searches": ["site:r.example camera"], "bing_news": True, "trusted_domains": ["reuters.com"], "collection_days": 30,
    "evidence_for": ["demand"], "evidence_against": ["tariffs"],
}
MINIMAL_PASSPORT = {"forecast_question": "Q?", "resolution_criterion": "R", "deadline": "2027-01-01", "geography": "world",
                    "subject": "Camera", "verification_source": "V", "must_have": ["camera"], "passport_id": "min_id"}
INTERVIEW = ["Will cameras sell?", "12% growth", "2027-01-01", "world", "Camera", "canon.com", "camera sales", "Canon, Nikon", "CX", "lottery",
             "camera, lens", "en", "main", "add", "bg", "up", "down", "stats", "past", "д"]


def frozen():
    stack = ExitStack()
    now, iso = (lambda: FROZEN), (lambda: FROZEN.isoformat())
    patches = [(v20, "utc_now", now), (v20, "iso_now", iso), (v20, "request_json", netstubs.fake_json), (v20, "request_text", netstubs.fake_text),
               (v20, "decode_gnews_online", netstubs.fake_decode), (common, "utc_now", now), (common, "iso_now", iso)]
    for module in (new_main, passport_module, reports, analysis, gdelt, google_news, federal_register, rss, wikipedia):
        if hasattr(module, "utc_now"):
            patches.append((module, "utc_now", now))
        if hasattr(module, "iso_now"):
            patches.append((module, "iso_now", iso))
    for module in (gdelt, wikipedia, federal_register, launch_library, prediction_markets):
        patches.append((module, "request_json", netstubs.fake_json))
    for module in (rss, bing, pages, google_news, fulltext):
        patches.append((module, "request_text", netstubs.fake_text))
    patches.append((fulltext, "decode_gnews_online", netstubs.fake_decode))
    for module, name, value in patches:
        stack.enter_context(mock.patch.object(module, name, value))
    stack.enter_context(mock.patch.object(time, "sleep", lambda s: None))
    stack.enter_context(mock.patch.object(time, "time", lambda: 1000.0))
    return stack


def dump_db(path):
    if not path.exists():
        return None
    with contextlib.closing(sqlite3.connect(path)) as db:
        return {t: sorted(db.execute(f"SELECT * FROM {t}"), key=lambda r: tuple(str(x) for x in r)) for t in TABLES}


def run_version(label, tmp, argv, passport=None, answers=None, base_files=None, ddgs=True):
    """Один запуск main у v20 (label='v20') или у нового main (label='new') в своей папке; возвращает всё, что он оставил."""
    root = Path(tmp) / label
    root.mkdir(parents=True, exist_ok=True)
    for name, text in (base_files or {}).items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    args = list(argv)
    if passport is not None:
        path = root / "passport_in.json"
        path.write_text(json.dumps(passport), encoding="utf-8")
        args += ["--passport-file", str(path)]
    args = [a.replace("<ROOT>", str(root)) for a in args]
    netstubs.install_ddgs(ddgs)
    queue = list(answers or [])

    def fake_input(prompt=""):
        print(prompt, end="")
        return queue.pop(0)

    buffer = io.StringIO()
    outcome = "ok"
    with frozen(), mock.patch.object(builtins, "input", fake_input), contextlib.redirect_stdout(buffer):
        if label == "v20":
            with ExitStack() as stack:
                for name, value in (("DATA_DIR", root / "data"), ("REPORT_DIR", root / "reports"), ("PASSPORT_DIR", root / "data" / "passports"),
                                    ("DB_FILE", root / "data" / "trends_v17.db"), ("BASE_DIR", root), ("RUN_ID", ""), ("DIGEST_LIMIT", 80),
                                    ("GNEWS_INTERVAL_DAYS", 7), ("WIKI_USER_AGENT", v20.WIKI_USER_AGENT)):
                    stack.enter_context(mock.patch.object(v20, name, value))
                with mock.patch.object(sys, "argv", ["v20"] + args):
                    try:
                        v20.main()
                    except SystemExit as exc:
                        outcome = f"exit: {exc}".replace(str(root), "<ROOT>")
        else:
            with ExitStack() as stack:
                for name, value in (("DATA_DIR", root / "data"), ("REPORT_DIR", root / "reports"), ("PASSPORT_DIR", root / "data" / "passports"),
                                    ("DB_FILE", root / "data" / "trends_v17.db"), ("BASE_DIR", root), ("WIKI_USER_AGENT", common.WIKI_USER_AGENT)):
                    stack.enter_context(mock.patch.object(common, name, value))
                try:
                    new_main.main(args)
                except SystemExit as exc:
                    outcome = f"exit: {exc}".replace(str(root), "<ROOT>")
    text = buffer.getvalue().replace(str(root), "<ROOT>").replace(json.dumps(str(root))[1:-1], "<ROOT>")
    files = {}
    for sub in ("reports", "data/passports"):
        folder = root / sub
        if folder.is_dir():
            for p in sorted(folder.iterdir()):
                files[f"{sub}/{p.name}"] = p.read_text(encoding="utf-8").replace(str(root), "<ROOT>").replace(json.dumps(str(root))[1:-1], "<ROOT>")
    return {"outcome": outcome, "console": text, "files": files, "db": dump_db(root / "data" / "trends_v17.db")}


def compare(name, argv, **kwargs):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        a = run_version("v20", tmp, argv, **kwargs)
        b = run_version("new", tmp, argv, **kwargs)
    check(f"{name}: исход", a["outcome"] == b["outcome"], f"{a['outcome']} / {b['outcome']}")
    if a["console"] != b["console"]:
        import difflib
        diff = "\n".join(list(difflib.unified_diff(a["console"].split("\n"), b["console"].split("\n"), lineterm="", n=0))[:14])
        check(f"{name}: консоль", False, "\n" + diff)
    else:
        check(f"{name}: консоль", True)
    check(f"{name}: набор файлов", sorted(a["files"]) == sorted(b["files"]), f"{sorted(a['files'])} / {sorted(b['files'])}")
    for fname in sorted(set(a["files"]) & set(b["files"])):
        check(f"{name}: {fname.split('/', 1)[0]}/…{fname[-18:]}", a["files"][fname] == b["files"][fname])
    check(f"{name}: база архива", a["db"] == b["db"], "базы различаются")
    return a, b


print("main: сквозные запуски, сверка с v20")
ALL = ["--yes", "--contact", "me@example.com", "--tone", "--ddgs", "--bing", "--resolve-gnews", "--fulltext-top", "12"]
a, b = compare("полный паспорт, все флаги", ALL, passport=FULL_PASSPORT)
check("запуск содержательный: отчёт есть, события есть, база не пуста",
      any(n.endswith("_ai_pack.txt") for n in b["files"]) and b["db"] and all(len(b["db"][t]) > 0 for t in TABLES), str(b["outcome"]))
report = json.loads(next(v for k, v in b["files"].items() if k.endswith(".json") and k.startswith("reports/")))
check("в отчёте есть события, тексты и доп. источники", len(report["events"]) >= 3 and any((e.get("fulltext") or {}).get("status") == "ok" for e in report["events"])
      and report["extra_sources"]["documents"] and report["extra_sources"]["markets"], str(len(report["events"])))
compare("полный паспорт, без флагов", [], passport=FULL_PASSPORT)
compare("полный паспорт, --no-extra, --skip-gdelt", ["--no-extra", "--skip-gdelt", "--contact", "x@y"], passport=FULL_PASSPORT)
compare("--skip-gnews, --wiki, лимиты", ["--skip-gnews", "--wiki", "Canon", "Nikon", "--digest-limit", "3", "--per-theme", "2", "--pack-events", "5",
                                        "--event-window", "1", "--gnews-window-days", "14", "--max-records", "50", "--days", "20", "--contact", "x"], passport=FULL_PASSPORT)
compare("минимальный паспорт, по умолчанию", [], passport=MINIMAL_PASSPORT)
compare("минимальный паспорт, --yes, --fulltext-top 0", ["--yes", "--fulltext-top", "0", "--contact", "me"], passport=MINIMAL_PASSPORT)
compare("окно Google News 14 дней", ["--gnews-window-days", "14", "--days", "30", "--contact", "me", "--no-extra"], passport=MINIMAL_PASSPORT)
compare("--bing без записи в паспорте", ["--bing", "--contact", "me"], passport=dict(MINIMAL_PASSPORT, rss_feeds=["https://feed.example/ok"]))
a, b = compare("рынки прогнозов фильтруются по словам темы", ["--contact", "me", "--no-extra"] if False else ["--contact", "me"],
               passport=dict(MINIMAL_PASSPORT, prediction_markets=["camera"]))
check("нерелевантные рынки отфильтрованы", "Paris" not in b["files"].get(next(k for k in b["files"] if k.endswith("_ai_pack.txt")), "") and
      "rain" not in b["files"][next(k for k in b["files"] if k.endswith(".json") and k.startswith("reports/"))])
compare("--wiki без значений", ["--wiki", "--contact", "me"], passport=MINIMAL_PASSPORT)
compare("ddgs без библиотеки", ["--ddgs", "--contact", "me"], passport=FULL_PASSPORT, ddgs=False)
compare("ручные материалы по умолчанию (manual_texts рядом)", ["--contact", "me"], passport=MINIMAL_PASSPORT,
        base_files={"manual_texts/a.txt": "Camera sales rose 12% to $33M in the quarter. Recall of lens units 5 percent. " * 8})
compare("--manual-dir", ["--contact", "me", "--manual-dir", "<ROOT>/mine"], passport=MINIMAL_PASSPORT,
        base_files={"mine/b.md": "Shipments reached 3 million units for camera makers. Prices fell 5%. " * 8})
compare("опрос с клавиатуры", ["--contact", "me", "--days", "30"], answers=INTERVIEW)
compare("опрос отменён", ["--contact", "me"], answers=INTERVIEW[:-1] + ["н"])
bad_pages = dict(FULL_PASSPORT, official_pages=["not a url", 5])
compare("official_pages без адресов (предупреждение)", ["--contact", "me", "--no-extra"], passport=bad_pages)
compare("collection_days из паспорта", ["--contact", "me"], passport=dict(FULL_PASSPORT, collection_days=45))

print("main: ошибки аргументов и паспорта")
for argv in (["--days", "0"], ["--max-records", "0"], ["--digest-limit", "0"], ["--per-theme", "0"], ["--gnews-window-days", "0"],
             ["--fulltext-top", "-1"], ["--pack-events", "0"], ["--event-window", "-1"]):
    a, b = compare("аргументы " + " ".join(argv), argv, passport=MINIMAL_PASSPORT)
    check("  ошибка аргумента: запуск остановлен до сбора", a["outcome"].startswith("exit") and not a["files"] and not b["files"])
bad = {k: v for k, v in MINIMAL_PASSPORT.items() if k != "verification_source"}
compare("паспорт без обязательного поля", ["--contact", "me"], passport=bad)
compare("файл паспорта не найден", ["--passport-file", "<ROOT>/nope.json", "--contact", "me"])

print("main: сбой основного источника и справка")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    def boom(ctx):
        raise RuntimeError("источник сломан")
    with mock.patch.object(gdelt, "collect", boom):
        res = run_version("new", tmp, ["--contact", "me", "--no-extra"], passport=MINIMAL_PASSPORT)
    check("сбой GDELT: запуск дошёл до отчёта", any(n.endswith("_ai_pack.txt") for n in res["files"]), res["outcome"])
    check("сбой GDELT: предупреждение на экране", "ВНИМАНИЕ: источник gdelt завершился сбоем: RuntimeError: источник сломан" in res["console"])
    data = json.loads(next(v for k, v in res["files"].items() if k.endswith(".json") and k.startswith("reports/")))
    check("сбой GDELT: ошибка в diagnostics отчёта", data["diagnostics"]["gdelt"] == {"error": "RuntimeError: источник сломан"}, str(data["diagnostics"])[:200])
    check("сбой GDELT: остальные источники работают", len(data["events"]) >= 1)
buffer = io.StringIO()
with contextlib.redirect_stdout(buffer):
    try:
        new_main.parse_args(["--help"])
    except SystemExit as exc:
        code = exc.code
check("справка: код 0 и версия в описании", code == 0 and f"Trend Collector {common.VERSION}" in buffer.getvalue() and "--passport-file" in buffer.getvalue())
defaults = new_main.parse_args([])
check("значения по умолчанию", (defaults.max_records, defaults.digest_limit, defaults.per_theme, defaults.gnews_window_days, defaults.fulltext_top,
                                 defaults.pack_events, defaults.event_window, defaults.days) == (250, 80, 12, 7, 40, 80, 3, None))

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
