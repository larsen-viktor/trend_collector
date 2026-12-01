"""
tests/test_fulltext.py: fulltext.py сверяется с trend_collector_v20.py на заглушках сети (без сети, без пауз).
Сотни случайных (воспроизводимых) наборов событий: текст из ленты, прямые ссылки (хорошая, чужая по теме, короткая,
недоступная, PDF), ссылки Google News (старые раскрываются офлайн, новые онлайн: успех, 429, сбой), лимиты раскрытий,
приоритет событий, top_n, слова темы. Сравниваются события после обработки, сводка, журнал отказов, порядок запросов
и паузы. Отдельно: цитаты (extract_quotes) и ручные материалы (load_manual_docs).
"""

import base64
import copy
import importlib.util
import random
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fulltext
import textparse
from sources import google_news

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


QUOTE = "“The camera market will recover faster than anyone expected this year”"
GOOD = ("<html><body><p>" + "Camera shipments rose 12% to 3 million units in the quarter, the lens maker said. " * 5 + "</p><p>"
        + "Analysts told reporters that " + QUOTE + " and added more detail about prices of $499 and other things. " * 2 + "</p></body></html>")
OFF = "<html><body><p>" + "Football season results and weather forecasts for the weekend in the northern region. " * 6 + "</p></body></html>"
SHORT = "<html><body><p>tiny</p></body></html>"
DEAD = None


def b64link(url):
    raw = b"\x08\x13\x22\x1c" + url.encode() + b"\xd2\x01\x00"
    return "https://news.google.com/rss/articles/" + base64.urlsafe_b64encode(raw).decode().rstrip("=") + "?oc=5"


def gnew(token):
    return "https://news.google.com/rss/articles/AU_yqL" + token + "?oc=5"


# ---------------- заглушки ----------------

class World:
    """Одинаковый мир для v20 и нового модуля: журналы обращений пишутся отдельно для каждого запуска."""
    def __init__(self):
        self.fetched, self.online, self.sleeps = [], [], []

    def request_text(self, url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
        self.fetched.append((url, retries, timeout, user_agent))
        path = url.lower().split("?")[0]
        if "/dead" in path:
            return None, {"status": 404, "error": "HTTP Error 404 " * 8}
        if "/nostatus" in path:
            return None, {"status": None, "error": None}
        if "/off" in path:
            return OFF, {"status": 200, "error": None}
        if "/short" in path:
            return SHORT, {"status": 200, "error": None}
        return GOOD, {"status": 200, "error": None}

    def decode_online(self, link):
        self.online.append(link)
        token = link.split("AU_yqL")[-1].split("?")[0]
        if token.endswith("k"):
            return None, {"status": 429, "error": "Too Many Requests"}
        if token.endswith("f"):
            return None, {"status": 500, "error": "x" * 200}
        if token.endswith("n"):
            return None, None
        return f"https://resolved.example/{token}/ok", {"status": 200, "error": None}


def attach(module, events, top_n, resolve, terms, max_decode):
    world = World()
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(module, "request_text", world.request_text))
        stack.enter_context(mock.patch.object(module, "decode_gnews_online", world.decode_online))
        stack.enter_context(mock.patch.object(module, "GNEWS_DECODE_MAX", max_decode))
        stack.enter_context(mock.patch.object(time, "sleep", world.sleeps.append))
        summary, log = module.attach_fulltext(events, top_n, resolve_gnews=resolve, topic_terms=terms)
    return events, summary, log, world


def make_events(seed):
    rng = random.Random(seed)
    events = []
    for i in range(rng.randint(1, 9)):
        refs = []
        for j in range(rng.randint(1, 6)):
            kind = rng.choice(["ok", "off", "short", "dead", "pdf", "nostatus", "old_ok", "old_dead", "new", "new", "new_k", "new_f",
                               "new_n", "feed", "feed_short"])
            source = rng.choice(["Reuters", "BBC", "Интерфакс", "dpreview"])
            tag = f"{seed}-{i}-{j}"
            if kind in ("ok", "off", "short", "dead", "nostatus"):
                url = f"https://{source.lower()}.example/{kind}/{tag}"
            elif kind == "pdf":
                url = f"https://{source.lower()}.example/files/{tag}.PDF?x=1"
            elif kind == "old_ok":
                url = b64link(f"https://{source.lower()}.example/ok/{tag}")
            elif kind == "old_dead":
                url = b64link(f"https://{source.lower()}.example/dead/{tag}")
            elif kind.startswith("new"):
                url = gnew(tag.replace("-", "") + (kind[-1] if len(kind) > 3 else "x"))
            else:
                url = f"https://{source.lower()}.example/feed/{tag}"
            ref = {"source": source, "day": "2026-11-05", "title": f"t{tag}", "url": url, "record_id": f"r{tag}"}
            if kind == "feed":
                ref["full_text"] = "Camera maker said sales rose 12% in the quarter. " * 10
            elif kind == "feed_short":
                ref["full_text"] = "Short feed text."
            refs.append(ref)
        events.append({"event_id": f"E{i + 1:02d}", "theme": rng.choice(["Камеры", "Объективы", "Прочее", "Все события", None]),
                       "refs": refs, "fulltext": None})
    return events


check("новые ссылки Google News не раскрываются офлайн", google_news.decode_gnews_offline(gnew("abc")) is None)
check("старые раскрываются офлайн", google_news.decode_gnews_offline(b64link("https://a.example/ok/1")) == "https://a.example/ok/1")

print("fulltext: сверка с v20 на случайных наборах событий")
variants = ok_events = failed_events = blocked_logs = online_calls = 0
for seed in range(150):
    rng = random.Random(seed * 7 + 1)
    events = make_events(seed)
    top_n = rng.choice([0, 1, 2, 3, 50])
    resolve = rng.random() < 0.7
    terms = rng.choice([None, ["camera"], ["lens"], ["camera", "lens"]])
    max_decode = rng.choice([1, 2, 3, 30])
    a = attach(v20, copy.deepcopy(events), top_n, resolve, terms, max_decode)
    b = attach(fulltext, copy.deepcopy(events), top_n, resolve, terms, max_decode)
    label = f"набор {seed} (top_n={top_n}, resolve={resolve}, terms={terms}, max={max_decode})"
    check(label + ": события", a[0] == b[0])
    check(label + ": сводка", a[1] == b[1], f"{a[1]} != {b[1]}")
    check(label + ": журнал отказов", a[2] == b[2])
    check(label + ": запросы статей", a[3].fetched == b[3].fetched)
    check(label + ": онлайн-раскрытия", a[3].online == b[3].online)
    check(label + ": паузы", a[3].sleeps == b[3].sleeps)
    ok_events += b[1]["ok"]
    failed_events += b[1]["failed"]
    blocked_logs += any("gnews_online_stopped" in line for line in b[2])
    online_calls += len(b[3].online)
check("наборы содержательные: есть успехи и отказы", ok_events > 100 and failed_events > 50, f"{ok_events}/{failed_events}")
check("наборы содержательные: был 429 и остановка раскрытия", blocked_logs > 5, str(blocked_logs))
check("наборы содержательные: были онлайн-раскрытия", online_calls > 50, str(online_calls))

print("fulltext: поведение")
events = [
    {"event_id": "E01", "theme": "Прочее", "refs": [{"source": "S", "url": "https://a.example/ok/1", "full_text": ""}], "fulltext": None},
    {"event_id": "E02", "theme": "Камеры", "refs": [{"source": "S", "url": gnew("zzz"), "full_text": ""}], "fulltext": None},
    {"event_id": "E03", "theme": "Камеры", "refs": [{"source": "S", "url": "https://a.example/ok/3", "full_text": ""}], "fulltext": None},
]
ev, summary, log, world = attach(fulltext, events, 1, False, ["camera"], 30)
check("первым берётся именованная тема с прямой ссылкой", ev[2]["fulltext"] and ev[0]["fulltext"] is None and ev[1]["fulltext"] is None)
check("top_n=0 ничего не делает", attach(fulltext, make_events(1), 0, True, None, 30)[1] == Counter())
ev, summary, log, world = attach(fulltext, [dict(events[1], fulltext=None)], 5, False, None, 30)
check("без флага новые ссылки Google News не раскрываются", summary["gnews_flag_off"] == 1 and not world.online and not world.fetched)
check("причина в журнале", log and "gnews_flag_off" in log[0])
ev, summary, log, world = attach(fulltext, [dict(events[1], fulltext=None)], 5, True, None, 30)
check("с флагом раскрывается и скачивается", ev[0]["fulltext"]["status"] == "ok" and ev[0]["fulltext"]["url"].startswith("https://resolved.example/"))
ev = attach(fulltext, [dict(events[2], fulltext=None)], 5, False, ["camera"], 30)[0]
res = ev[0]["fulltext"]
check("результат: факты, числа, цитаты", res["status"] == "ok" and res["facts"] and res["numbers_detail"] and res["quotes"], str(res)[:200])
check("цитата без кавычек не искажена", res["quotes"][0].startswith("The camera market"))
ev = attach(fulltext, [{"event_id": "E01", "theme": None, "refs": [{"source": "S", "url": "https://a.example/off/1", "full_text": ""}],
                        "fulltext": None}], 5, False, ["camera"], 30)[0]
check("текст без слов темы отвергается", ev[0]["fulltext"] == {"status": "failed", "attempts": ["text_off_topic: в тексте нет слов темы"]})
ev = attach(fulltext, [{"event_id": "E01", "theme": None, "refs": [], "fulltext": None}], 5, False, None, 30)[0]
check("без ссылок: no_candidates", ev[0]["fulltext"] == {"status": "failed", "attempts": ["no_candidates"]})
ev = attach(fulltext, [{"event_id": "E01", "theme": None, "refs": [{"source": "S", "url": "https://a.example/files/x.pdf", "full_text": ""}],
                        "fulltext": None}], 5, False, None, 30)
check("PDF пропускается без запроса", ev[0][0]["fulltext"]["attempts"] == ["pdf_skipped"] and not ev[3].fetched)
refs = [{"source": f"S{i}", "url": f"https://s{i}.example/dead/{i}", "full_text": ""} for i in range(8)]
ev, summary, log, world = attach(fulltext, [{"event_id": "E01", "theme": None, "refs": refs, "fulltext": None}], 5, False, None, 30)
check("пробуется не больше 4 ссылок", len(world.fetched) == 4 and summary["fetch_failed"] == 4)
check("текст из ленты берётся без запросов", attach(fulltext, [{"event_id": "E01", "theme": None, "fulltext": None, "refs": [
    {"source": "S", "url": "https://a.example/feed/1", "full_text": "Camera text. " * 40}]}], 5, False, None, 30)[3].fetched == [])
check("паузы перед запросами", attach(fulltext, [{"event_id": "E01", "theme": None, "refs": refs[:1], "fulltext": None}],
                                      5, False, None, 30)[3].sleeps == [fulltext.ARTICLE_PAUSE])

# Лимит онлайн-раскрытий на одно событие: четыре новые ссылки Google News, раскрытие каждой не удаётся без 429
refs4 = [{"source": f"S{i}", "url": gnew(f"limit{i}f"), "full_text": ""} for i in range(4)]
ev4 = [{"event_id": "E01", "theme": None, "refs": refs4, "fulltext": None}]
a, b = attach(v20, copy.deepcopy(ev4), 5, True, None, 30), attach(fulltext, copy.deepcopy(ev4), 5, True, None, 30)
check("2 попытки на событие: как в v20", a[0] == b[0] and a[1] == b[1] and a[2] == b[2] and a[3].online == b[3].online)
check("2 попытки на событие: онлайн дважды", len(b[3].online) == 2, str(b[3].online))
check("2 попытки на событие: остальные пропущены", b[1]["gnews_online_skipped"] == 2 and b[1]["gnews_online_failed"] == 2, str(b[1]))
# Общий предел за запуск: три события по одной новой ссылке, предел 2
ev3 = [{"event_id": f"E0{i}", "theme": None, "refs": [{"source": "S", "url": gnew(f"cap{i}f"), "full_text": ""}], "fulltext": None}
       for i in range(1, 4)]
a, b = attach(v20, copy.deepcopy(ev3), 5, True, None, 2), attach(fulltext, copy.deepcopy(ev3), 5, True, None, 2)
check("предел за запуск: как в v20", a[0] == b[0] and a[1] == b[1] and a[2] == b[2])
check("предел за запуск: два раскрытия, третье отклонено", len(b[3].online) == 2 and b[1]["gnews_online_limit"] == 1, str(b[1]))
# 429 останавливает раскрытие до конца запуска
ev429 = [{"event_id": f"E0{i}", "theme": None, "refs": [{"source": "S", "url": gnew(f"stop{i}k"), "full_text": ""}], "fulltext": None}
         for i in range(1, 4)]
b = attach(fulltext, copy.deepcopy(ev429), 5, True, None, 30)
check("после 429 остальные не раскрываются", len(b[3].online) == 1 and b[1]["gnews_online_stopped"] == 2, str(b[1]))

print("fulltext: цитаты")
texts = [QUOTE, "He said «Это достаточно длинная цитата для проверки работы парсера» ok", 'She said "Quotes with straight marks are also checked by the parser" end',
         "“short”", "“lowercase start of a quote that is long enough to be taken by regex”", "", None,
         "“" + "A" + "b" * 400 + "”", " ".join(f"“Quote number {i} is long enough to pass the length filter easily”" for i in range(6)),
         "“Same quote repeated twice is long enough for the filter”  “Same quote repeated twice is long enough for the filter”"]
for t in texts:
    for limit in (3, 1, 10):
        check(f"extract_quotes {str(t)[:18]!r} limit {limit}", textparse.extract_quotes(t, limit) == v20.extract_quotes(t, limit))
check("QUOTE_RE как в v20", textparse.QUOTE_RE.pattern == v20.QUOTE_RE.pattern)

print("fulltext: ручные материалы")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "a.txt").write_text("Camera sales rose 12% to $33M in the quarter. " * 6, encoding="utf-8")
    (root / "b.md").write_text("# Report\n\nShipments reached 3 million units. Prices fell 5%.\n" * 3, encoding="utf-8")
    (root / "short.txt").write_text("too short", encoding="utf-8")
    (root / "c.pdf").write_text("x" * 500, encoding="utf-8")
    (root / "D.TXT").write_text("Uppercase suffix file with 100 percent of the words needed. " * 3, encoding="utf-8")
    (root / "bad.txt").write_bytes(b"Broken \xff\xfe bytes but long enough to be kept as a document ok. " * 3)
    (root / "long.txt").write_text("Sentence with 5 users here. " * 1000, encoding="utf-8")
    (root / "dir.txt").mkdir()
    check("ручные материалы совпадают с v20", fulltext.load_manual_docs(str(root)) == v20.load_manual_docs(str(root)))
    docs = fulltext.load_manual_docs(root)
    wanted = {"D.TXT", "a.txt", "b.md", "bad.txt", "long.txt"}   # порядок как у сортировки путей системы (Windows не различает регистр)
    check("берутся .txt и .md, без коротких файлов, других расширений и каталогов",
          [d["name"] for d in docs] == [p.name for p in sorted(root.iterdir()) if p.name in wanted], str([d["name"] for d in docs]))
    check("длинный файл обрезан до 12000", max(d["chars"] for d in docs) > 12000 and all(len(d["text"]) <= 12000 for d in docs))
for folder in (None, "", "/no/such/folder", "tests/test_fulltext.py"):
    check(f"папка {folder!r}", fulltext.load_manual_docs(folder) == v20.load_manual_docs(folder) == [])

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
