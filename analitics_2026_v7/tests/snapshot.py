"""
tests/snapshot.py: эталонные снимки сборки без v20. Запускает main.main на заглушках сети (tests/netstubs.py) при
замороженном времени и сохраняет консоль и четыре файла отчёта. Потом сравнивает новый запуск со снимком.

  python tests\\snapshot.py save     сохранить снимки (tests\\data\\snapshot\\<сценарий>\\...). Делать на ПРОВЕРЕННОМ коде,
                                    до правок: снимок это эталон «как было».
  python tests\\snapshot.py check    сравнить текущий код со снимками; различия печатаются, код возврата 1
  Необязательно: имена сценариев (photo, sf) после команды.

Время заморожено (28.11.2026 12:00 UTC), PYTHONHASHSEED=0 (скрипт перезапускает себя), пути во временной папке и
длительности («этап занял N с») нормализуются. Файлы отчёта и база пишутся во временную папку, проект не засоряется.
run_scenario(...) использует и tests/test_asof.py.
"""

import contextlib
import difflib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

SNAP_DIR = HERE / "data" / "snapshot"
FROZEN = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

# сценарии без as_of: (файл паспорта в tests/data, аргументы main)
SCENARIOS = {
    "photo": ("photo_passport.json", ["--days", "30", "--yes", "--contact", "t@example.com", "--resolve-gnews",
                                      "--fulltext-top", "6", "--bing", "--ddgs"]),
    "sf": ("sf_passport.json", ["--days", "30", "--yes", "--contact", "t@example.com", "--fulltext-top", "4"]),
}

_state = {}


def _setup():
    """Один раз: заморозить время, перенаправить пути, подменить сеть. До импорта остальных модулей проекта."""
    if _state:
        return _state
    import common
    originals = {"request_json": common.request_json, "request_text": common.request_text}
    tmp = Path(tempfile.mkdtemp(prefix="trend_snapshot_"))
    common.utc_now = lambda: FROZEN
    common.DATA_DIR = tmp / "data"
    common.REPORT_DIR = tmp / "reports"
    common.PASSPORT_DIR = tmp / "passports"
    common.DB_FILE = common.DATA_DIR / "trends_v17.db"
    for folder in (common.DATA_DIR, common.REPORT_DIR, common.PASSPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    import netstubs
    from helpers import no_sleep
    import main
    import sources
    for source in ("rss", "bing", "ddgs", "pages", "federal_register", "launch_library", "prediction_markets",
                   "gdelt", "google_news", "wikipedia", "bloomberg", "thenextweb"):
        try:
            sources.load_source(source)
        except sources.SourceLoadError:
            pass
    import fulltext
    for module in list(sys.modules.values()):
        if module is None:
            continue
        if getattr(module, "request_json", None) is originals["request_json"]:
            module.request_json = netstubs.fake_json
        if getattr(module, "request_text", None) is originals["request_text"]:
            module.request_text = netstubs.fake_text
    common.request_json, common.request_text = netstubs.fake_json, netstubs.fake_text
    fulltext.decode_gnews_online = netstubs.fake_decode
    no_sleep()
    _state.update(tmp=tmp, common=common, main=main, netstubs=netstubs)
    return _state


def _normalize(text, tmp):
    for variant in (str(tmp).replace("\\", "\\\\"), str(tmp), tmp.as_posix()):
        text = text.replace(variant, "<TMP>")
    text = re.sub(r"(занял|заняло) \d+ с", r"\1 N с", text)
    text = re.sub(r"(?m): \d+ с$", ": N с", text)
    text = re.sub(r"Заняло \d+ мин \d+ с", "Заняло N", text)
    return text


def _clear(folder):
    for path in folder.glob("*"):
        if path.is_file():
            path.unlink()


def run_scenario(passport_path, args):
    """Запускает main.main на заглушках. Возвращает словарь {имя: текст} и список имён файлов отчёта."""
    state = _setup()
    common, tmp = state["common"], state["tmp"]
    state["netstubs"].install_ddgs(True)
    _clear(common.REPORT_DIR)
    _clear(common.PASSPORT_DIR)
    if common.DB_FILE.exists():
        common.DB_FILE.unlink()
    buf = io.StringIO()
    exit_text = ""
    with contextlib.redirect_stdout(buf):
        try:
            state["main"].main(["--passport-file", str(passport_path)] + list(args))
        except SystemExit as exc:
            exit_text = f"SystemExit: {exc}"
    out = {"console.txt": _normalize(buf.getvalue() + exit_text, tmp)}
    names = sorted(p.name for p in common.REPORT_DIR.glob("*"))
    for path in common.REPORT_DIR.glob("*"):
        if path.name.endswith("_ai_pack.txt"):
            key = "ai_pack.txt"
        elif path.name.endswith("_digest.txt"):
            key = "digest.txt"
        elif path.name.endswith("_dropped_off_topic.txt"):
            key = "dropped_off_topic.txt"
        elif path.name.endswith(".json"):
            key = "report.json"
        else:
            continue
        out[key] = _normalize(path.read_text(encoding="utf-8"), tmp)
    out["files.txt"] = "\n".join(_normalize(n, tmp) for n in names)
    return out, names


def _scenario_outputs(name):
    passport, args = SCENARIOS[name]
    out, _ = run_scenario(HERE / "data" / passport, args)
    return out


def _reexec_with_hashseed():
    if os.environ.get("PYTHONHASHSEED") != "0":
        env = dict(os.environ, PYTHONHASHSEED="0")
        sys.exit(subprocess.run([sys.executable] + sys.argv, env=env).returncode)


def cmd_save(names):
    for name in names:
        out = _scenario_outputs(name)
        folder = SNAP_DIR / name
        folder.mkdir(parents=True, exist_ok=True)
        for key, text in out.items():
            (folder / key).write_text(text, encoding="utf-8", newline="\n")
        print(f"снимок {name}: {len(out)} файлов в {folder}")
    return 0


def cmd_check(names):
    failed = 0
    for name in names:
        folder = SNAP_DIR / name
        if not folder.is_dir():
            print(f"{name}: снимка нет (сначала save)")
            failed += 1
            continue
        out = _scenario_outputs(name)
        for key, text in out.items():
            saved_path = folder / key
            if not saved_path.exists():
                print(f"{name}/{key}: в снимке нет файла")
                failed += 1
                continue
            saved = saved_path.read_text(encoding="utf-8")
            if saved.replace("\r\n", "\n") == text.replace("\r\n", "\n"):
                continue
            failed += 1
            diff = list(difflib.unified_diff(saved.splitlines(), text.splitlines(), "снимок", "сейчас", lineterm="", n=0))
            print(f"{name}/{key}: РАЗЛИЧИЯ ({len(diff)} строк diff), первые:")
            for line in diff[:14]:
                print("   " + line[:200])
        for path in folder.glob("*"):
            if path.name not in out:
                print(f"{name}/{path.name}: файл есть в снимке, но не создан сейчас")
                failed += 1
    print(f"\nСнимки: расхождений {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    _reexec_with_hashseed()
    if len(sys.argv) < 2 or sys.argv[1] not in ("save", "check"):
        raise SystemExit(__doc__)
    chosen = sys.argv[2:] or list(SCENARIOS)
    unknown = [n for n in chosen if n not in SCENARIOS]
    if unknown:
        raise SystemExit(f"неизвестные сценарии: {unknown}; есть: {list(SCENARIOS)}")
    sys.exit((cmd_save if sys.argv[1] == "save" else cmd_check)(chosen))
