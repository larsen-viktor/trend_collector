"""
sources/ddgs.py: DuckDuckGo через библиотеку ddgs (поиск по сайтам, необязательный источник).

Библиотека не входит в проект: pip install ddgs (бесплатно, без ключа). Без неё источник пропускается
со статусом «библиотека не установлена». Поиск капризный (блокировки, пустая выдача), поэтому: первые 5 запросов,
по 10 результатов, пауза 3 с, сбой одного запроса не останавливает остальные. Даты в выдаче нет (published пустая).

Паспорт: site_searches = ["запрос, например site:example.com слово", ...].
Включение: флаг ctx.flags["ddgs"] (--ddgs); без флага при наличии запросов в статус пишется «выключен».
Контракт: collect(ctx) -> SourceResult; запросы из ctx.config["site_searches"].
"""

import time
import urllib.parse

from common import (SourceResult, clean_text, clean_url, make_id, normalize_article_record, normalize_title)
from filters import matches_exclude, passes_must_have

NAME = "ddgs"

MAX_QUERIES = 5
MAX_RESULTS = 10
REQUEST_PAUSE = 3.0   # пауза после запроса (в том числе неудачного), секунды
DISABLED_STATUS = ("ddgs", "выключен (включается флагом --ddgs)")   # запросы есть, флага нет (реестр пишет это без запуска)


def collect_ddgs(queries, exclude_terms, must_have):
    """Необязательно: библиотека ddgs (pip install ddgs). Без неё источник пропускается."""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return [], [("ddgs", "пропущен: библиотека не установлена (pip install ddgs)")]
    records, status = [], []
    for query in queries[:MAX_QUERIES]:
        try:
            with DDGS() as engine:
                results = list(engine.text(query, max_results=MAX_RESULTS))
        except Exception as exc:
            status.append((f"ddgs «{query[:40]}»", f"ошибка: {str(exc)[:100]}"))
            time.sleep(REQUEST_PAUSE)
            continue
        kept = 0
        for item in results:
            title = clean_text(item.get("title", ""))
            link = item.get("href") or item.get("url") or ""
            body = clean_text(item.get("body", ""))
            if not title or not link.startswith("http"):
                continue
            if matches_exclude(exclude_terms, title, body) or not passes_must_have(must_have, title, body, "", link):
                continue
            records.append({"id": make_id(link, title), "title": title, "title_norm": normalize_title(title),
                            "link": link, "clean_link": clean_url(link) or link,
                            "source": urllib.parse.urlsplit(link).netloc.lower().removeprefix("www."),
                            "published": "", "description": body[:600], "full_text": "", "source_id": "ddgs"})
            kept += 1
        status.append((f"ddgs «{query[:40]}»", f"ok: результатов {len(results)}, по теме {kept}"))
        time.sleep(REQUEST_PAUSE)
    return records, status


def collect(ctx):
    """Контракт источника: запросы из ctx.config["site_searches"], запуск по флагу ctx.flags["ddgs"]."""
    queries = [q for q in ctx.config.get("site_searches") or [] if q]
    result = SourceResult()
    if not queries:
        return result
    if not ctx.flags.get("ddgs"):
        result.status.append(DISABLED_STATUS)
        return result
    print("\nddgs...")
    raw_records, status = collect_ddgs(queries, ctx.exclude_terms, ctx.must_have)
    result.records = [normalize_article_record(r, "ddgs") for r in raw_records]
    result.status = status
    return result
