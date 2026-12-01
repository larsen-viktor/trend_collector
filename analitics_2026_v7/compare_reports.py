"""
compare_reports.py: сравнение двух запусков (например, v20 и main.py) без пересылки больших файлов.

Запуск:  python compare_reports.py ПАПКА_A ПАПКА_B
Папка: reports от одного запуска; берётся самый новый набор файлов (.json, _digest.txt, _ai_pack.txt, _dropped_off_topic.txt).
Можно указать и сами .json. Скрипт нормализует то, что всегда различается (Run ID, время, пути), и печатает короткую
сводку: совпадают ли тексты, сколько публикаций и событий в каждом запуске, чем они различаются.
Это не тест: на живой сети два запуска с разницей в минуты могут отличаться на единицы записей. Важны порядок величин
и то, что различия объясняются временем, а не потерей источника или темы.
"""

import json
import re
import sys

from pathlib import Path

SUFFIXES = {"json": ".json", "digest": "_digest.txt", "pack": "_ai_pack.txt", "dropped": "_dropped_off_topic.txt"}
NORMALIZE = [(re.compile(r"\d{8}T\d{6}Z_[0-9a-f]{8}"), "<RUN>"), (re.compile(r"\d{8}T\d{6}Z"), "<TS>"),
             (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[.\d]*(?:Z|[+-]\d{2}:\d{2})?"), "<ISO>"),
             (re.compile(r"[A-Za-z]:(?:\\\\|\\)[^\s\"',]+"), "<PATH>"),
             (re.compile(r"/(?:tmp|home|mnt|Users|var)/[^\s\"',]+"), "<PATH>"), (re.compile(r"этап занял \d+ с"), "этап занял N с"),
             (re.compile(r"Заняло \d+ мин \d+ с"), "Заняло N")]


def find_set(path):
    path = Path(path)
    if path.is_file():
        stem = path.name[:-len(".json")] if path.name.endswith(".json") else path.stem
        folder = path.parent
    else:
        candidates = sorted((p for p in path.glob("*.json")), key=lambda p: p.stat().st_mtime)
        if not candidates:
            raise SystemExit(f"В {path} нет .json отчёта")
        stem, folder = candidates[-1].name[:-len(".json")], path
    return {key: folder / (stem + suffix) for key, suffix in SUFFIXES.items()}


def read(path):
    return path.read_text(encoding="utf-8") if path.exists() else None


def norm(text):
    for pattern, repl in NORMALIZE:
        text = pattern.sub(repl, text)
    return text


def diff_lines(a, b, limit=6):
    a_lines, b_lines = norm(a).split("\n"), norm(b).split("\n")
    only_a = [l for l in a_lines if l not in set(b_lines)]
    only_b = [l for l in b_lines if l not in set(a_lines)]
    return only_a, only_b


def count_by(items, key):
    out = {}
    for item in items:
        out[item.get(key, "?")] = out.get(item.get(key, "?"), 0) + 1
    return dict(sorted(out.items()))


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    sets = [find_set(a) for a in argv]
    print("A:", sets[0]["json"].name)
    print("B:", sets[1]["json"].name)
    texts = [{k: read(p) for k, p in s.items()} for s in sets]
    missing = [(i, k) for i in (0, 1) for k, v in texts[i].items() if v is None]
    if missing:
        print("НЕТ ФАЙЛОВ:", ", ".join(f"{'AB'[i]}:{SUFFIXES[k]}" for i, k in missing))
    print("\n== Тексты после нормализации (Run ID, время, пути убраны) ==")
    for key in ("digest", "pack", "dropped", "json"):
        a, b = texts[0][key], texts[1][key]
        if a is None or b is None:
            continue
        if norm(a) == norm(b):
            print(f"  {SUFFIXES[key]}: ИДЕНТИЧНО")
            continue
        only_a, only_b = diff_lines(a, b)
        print(f"  {SUFFIXES[key]}: различий строк: только в A {len(only_a)}, только в B {len(only_b)}")
        if key != "json":
            for line in only_a[:4]:
                print("     A:", line[:130])
            for line in only_b[:4]:
                print("     B:", line[:130])
    if texts[0]["json"] is None or texts[1]["json"] is None:
        return
    ja, jb = json.loads(texts[0]["json"]), json.loads(texts[1]["json"])
    print("\n== Публикации (normalized_records) ==")
    ra, rb = ja.get("normalized_records", []), jb.get("normalized_records", [])
    print(f"  всего: A {len(ra)}, B {len(rb)}")
    print(f"  по источникам A: {count_by(ra, 'source_id')}")
    print(f"  по источникам B: {count_by(rb, 'source_id')}")
    ua, ub = {r.get("url") for r in ra}, {r.get("url") for r in rb}
    common = len(ua & ub)
    print(f"  общих ссылок: {common}; только в A: {len(ua - ub)}; только в B: {len(ub - ua)}")
    for label, urls, recs in (("A", ua - ub, ra), ("B", ub - ua, rb)):
        for r in [r for r in recs if r.get("url") in urls][:3]:
            print(f"     только в {label}: [{r.get('source_id')}] {str(r.get('title'))[:90]}")
    print("\n== События, темы, тексты ==")
    ea, eb = ja.get("events", []), jb.get("events", [])
    print(f"  событий: A {len(ea)}, B {len(eb)}")
    ta, tb = {e["title"] for e in ea}, {e["title"] for e in eb}
    print(f"  одинаковых заголовков событий: {len(ta & tb)}; только в A: {len(ta - tb)}; только в B: {len(tb - ta)}")
    print(f"  темы A: {count_by(ea, 'theme')}")
    print(f"  темы B: {count_by(eb, 'theme')}")
    print(f"  полные тексты: A {ja.get('fulltext_summary')}  B {jb.get('fulltext_summary')}")
    print(f"  достаточность данных: A {[r.get('status') for r in ja.get('data_sufficiency', [])]}  B {[r.get('status') for r in jb.get('data_sufficiency', [])]}")
    tra, trb = ja.get("theme_trends") or {}, jb.get("theme_trends") or {}
    print(f"  динамика тем (итого по темам) совпадает: {tra.get('total') == trb.get('total')}; публикаций по темам: A {tra.get('total')}, B {trb.get('total')}")
    print("\n== Дополнительные источники ==")
    xa, xb = ja.get("extra_sources", {}), jb.get("extra_sources", {})
    for key in ("documents", "schedule", "markets"):
        print(f"  {key}: A {len(xa.get(key, []))}, B {len(xb.get(key, []))}")
    sa, sb = [norm(json.dumps(s, ensure_ascii=False)) for s in xa.get("status", [])], [norm(json.dumps(s, ensure_ascii=False)) for s in xb.get("status", [])]
    for line in [s for s in sa if s not in sb][:5]:
        print("     статус только в A:", line[:130])
    for line in [s for s in sb if s not in sa][:5]:
        print("     статус только в B:", line[:130])
    print("\n== Динамика и ряды ==")
    print(f"  точек GDELT timeline: A {len(ja.get('gdelt_timeline', []))}, B {len(jb.get('gdelt_timeline', []))}")
    print(f"  записей Google News: A {len(ja.get('google_news', []))}, B {len(jb.get('google_news', []))}; окон: A {len(ja.get('google_news_windows', []))}, B {len(jb.get('google_news_windows', []))}")
    print(f"  статей GDELT: A {len(ja.get('gdelt_articles', []))}, B {len(jb.get('gdelt_articles', []))}")
    print(f"  ошибки основных источников (diagnostics.error): A {[k for k, v in ja.get('diagnostics', {}).items() if isinstance(v, dict) and v.get('error')]}, "
          f"B {[k for k, v in jb.get('diagnostics', {}).items() if isinstance(v, dict) and v.get('error')]}")


if __name__ == "__main__":
    main(sys.argv[1:])
