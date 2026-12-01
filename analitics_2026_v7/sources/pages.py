"""
sources/pages.py: официальные страницы (шорт-листы премий, пресс-релизы и т.п.).

Паспорт: official_pages = [{"url": "...", "label": "..."}, ...] (или строки-адреса).
Страница читается как текст абзацев; страницы, где данные в списках или таблицах из коротких строк,
или строятся скриптами, дают мало текста или ничего (статус «получена, но текста нет»).

Контракт источника: collect(ctx) -> SourceResult. Страницы читаются из ctx.config["pages"],
слова темы для приоритета фактов берутся из ctx.topic_terms. Результат: documents и status.
"""

import re
import time
import urllib.parse

from common import ARTICLE_UA, SourceResult, clean_text, request_text
from textparse import OFFICIAL_PAGE_MAX_CHARS, extract_article_text, make_document

NAME = "pages"
REQUEST_PAUSE = 1.0   # пауза после запроса страницы, секунды


def collect_official_pages(pages, prefer=None):
    docs, status = [], []
    for page in pages:
        if isinstance(page, str):
            page = {"url": page, "label": ""}
        url, page_label = page["url"], page.get("label") or ""
        raw, diag = request_text(url, retries=2, timeout=30, user_agent=ARTICLE_UA)
        time.sleep(REQUEST_PAUSE)
        host = urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")
        if not raw:
            status.append((f"Страница {url}", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
            continue
        text = extract_article_text(raw, limit=OFFICIAL_PAGE_MAX_CHARS)
        title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
        title = clean_text(title_match.group(1)) if title_match else host
        if not text:
            status.append((f"Страница {url}", "получена, но текста нет (страница строится скриптами или короткая)"))
            continue
        docs.append(make_document(page_label or f"страница {host}", title, url, "", text, "official", prefer))
        status.append((f"Страница {url}", f"ok: {len(text)} знаков"))
    return docs, status


def pages_from_config(raw):
    """Список страниц из настроек: строки и словари приводятся к {"url", "label"}; не http отбрасываются."""
    pages = []
    for item in raw or []:
        if isinstance(item, str):
            item = {"url": item}
        if isinstance(item, dict) and str(item.get("url") or "").startswith("http"):
            pages.append({"url": item["url"].strip(), "label": str(item.get("label") or "").strip()})
    return pages


def collect(ctx):
    """Контракт источника: страницы из ctx.config["pages"]; результат в documents и status."""
    pages = pages_from_config(ctx.config.get("pages"))
    result = SourceResult()
    if not pages:
        return result
    result.documents, result.status = collect_official_pages(pages, prefer=ctx.topic_terms)
    return result
