"""
Тесты sources/pages.py. Запуск из папки TrendCollector:  python tests\\test_pages.py
Сверяют сбор официальных страниц (через локальный сервер) с trend_collector_v20.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import Checker, load_v20, no_sleep, serve  # noqa: E402
import common  # noqa: E402
from sources import pages  # noqa: E402

v20 = load_v20()
t = Checker()
no_sleep()
pages.REQUEST_PAUSE = 0

BODY = ("The 2026 shortlist has six books, 450 pages on average, and a $2,000 prize. "
        "The winner will be announced in August. 12,000 copies were sold. " * 6)
PAGE_OK = f"<html><head><title>Awards 2026 &amp; Shortlist</title></head><body><nav>menu</nav><p>{BODY}</p></body></html>"
PAGE_NO_TITLE = f"<html><body><p>{BODY}</p></body></html>"
PAGE_SHORT = "<html><head><title>Short</title></head><body><p>Too short.</p></body></html>"
PAGE_JS = "<html><head><title>App</title></head><body><div id='root'></div><script>render()</script></body></html>"
PAGE_LIST = "<html><head><title>Finalists</title></head><body><ul>" + "".join(f"<li>Book {i} - Author {i}</li>" for i in range(30)) + "</ul></body></html>"
PAGE_CP = ("<html><head><title>Привет</title></head><body><p>" + "Это страница в кодировке cp1251 с числами: 450 страниц и 12 000 экземпляров. " * 8 + "</p></body></html>").encode("cp1251")
base, stop = serve({
    "/ok": (200, "text/html; charset=utf-8", PAGE_OK.encode("utf-8")),
    "/notitle": (200, "text/html; charset=utf-8", PAGE_NO_TITLE.encode("utf-8")),
    "/short": (200, "text/html", PAGE_SHORT.encode("utf-8")),
    "/js": (200, "text/html", PAGE_JS.encode("utf-8")),
    "/list": (200, "text/html", PAGE_LIST.encode("utf-8")),
    "/cp": (200, "text/html; charset=windows-1251", PAGE_CP),
    "/forbidden": (403, "text/plain", b"no"),
})
pagelist = [{"url": base + "/ok", "label": "Премия"}, {"url": base + "/notitle", "label": ""}, {"url": base + "/short", "label": "S"},
            {"url": base + "/js", "label": "J"}, {"url": base + "/list", "label": "L"}, {"url": base + "/cp", "label": "CP"},
            {"url": base + "/forbidden", "label": "F"}, {"url": base + "/missing", "label": "M"}]

print("== collect_official_pages (то же, что v20)")
for prefer in (None, ["shortlist"], ["Winner", "copies"]):
    got = pages.collect_official_pages(pagelist, prefer=prefer)
    exp = v20.collect_official_pages(pagelist, prefer=prefer)
    t.check(f"документы prefer={prefer}", got[0], exp[0])
    t.check(f"статусы prefer={prefer}", got[1], exp[1])
docs, status = pages.collect_official_pages(pagelist)
t.check("статусов 8, документов 3 (ok, notitle, cp)", (len(status), len(docs)), (8, 3))
t.check("метка из паспорта и запасная метка из домена", [d["label"] for d in docs], ["Премия", "страница 127.0.0.1:" + base.rsplit(":", 1)[1], "CP"])
t.check("название страницы берётся из <title>, &amp; раскрыт", docs[0]["name"], "Awards 2026 & Shortlist")
t.check("страница без <title>: название это домен", docs[1]["name"].startswith("127.0.0.1"), True)
t.check("cp1251 читается", docs[2]["name"], "Привет")
t.check("факты и числа найдены", (len(docs[0]["facts"]) > 0, "$2,000" in docs[0]["numbers"]), (True, True))
t.check("короткая страница: статус про отсутствие текста", "текста нет" in status[2][1], True)
t.check("страница на скриптах: статус про отсутствие текста", "текста нет" in status[3][1], True)
t.check("список из <li> даёт «текста нет» (ограничение парсера)", "текста нет" in status[4][1], True)
t.check("403 и 404 это ошибки", (status[6][1].startswith("ошибка"), status[7][1].startswith("ошибка")), (True, True))
t.check("строка-адрес вместо словаря", [d["kind"] for d in pages.collect_official_pages([base + "/ok"])[0]], ["official"])

print("== collect (контракт источника)")
ctx = common.SourceContext(topic_terms=["shortlist"], config={"pages": pagelist})
result = pages.collect(ctx)
exp_docs, exp_status = v20.collect_official_pages(pagelist, prefer=["shortlist"])
t.check("collect: documents и status как у v20", (result.documents, result.status), (exp_docs, exp_status))
t.check("collect: records пустые", result.records, [])
t.check("collect: без страниц пустой результат", pages.collect(common.SourceContext(config={})).documents, [])
t.check("pages_from_config: мусор отброшен", [p["url"] for p in pages.pages_from_config(["http://a.org", 5, {"url": "x"}, {"url": "https://b.org", "label": " B "}])],
        ["http://a.org", "https://b.org"])
stop()
t.finish()
