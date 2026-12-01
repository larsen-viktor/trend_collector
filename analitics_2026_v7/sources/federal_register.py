"""
sources/federal_register.py: Federal Register (официальный журнал правительства США, открытый API без ключа).

Что отдаёт: документы-первоисточники (правила, уведомления, проекты правил) в result.documents, вид
kind="regulator", с полями agency (ведомства) и doc_type (тип документа). Записей (records) не создаёт.
Для каждого запроса берутся 20 новейших документов, опубликованных не раньше чем за max(days, 365) дней;
дубли между запросами убираются по номеру документа.

Паспорт: federal_register_queries = ["слово или фраза", ...] (или словари {"term": "..."}).
Контракт: collect(ctx) -> SourceResult. Запросы читаются из ctx.config["queries"], слова темы для приоритета
фактов берутся из ctx.topic_terms.
"""

import time
import urllib.parse

from datetime import timedelta

from common import SourceResult, period_end, request_json
from textparse import make_document

NAME = "federal_register"
SUPPORTS_AS_OF = True   # publication_date <= as_of

FR_URL = "https://www.federalregister.gov/api/v1/documents.json"
FR_FIELDS = ("title", "abstract", "document_number", "publication_date", "html_url", "type", "agencies")
MIN_DAYS = 365         # окно поиска не короче года: регуляторные документы выходят редко
REQUEST_PAUSE = 1.0    # пауза после запроса, секунды


def collect_federal_register(queries, days, prefer=None, as_of=None):
    docs, status, seen = [], [], set()
    since = (period_end(as_of) - timedelta(days=max(days, MIN_DAYS))).date().isoformat()
    until = as_of.isoformat() if as_of else None
    for query in queries:
        term = query if isinstance(query, str) else str(query.get("term") or "")
        if not term:
            continue
        params = [("conditions[term]", term), ("conditions[publication_date][gte]", since),
                  ("order", "newest"), ("per_page", "20")]
        if until:
            params.insert(2, ("conditions[publication_date][lte]", until))
        params += [("fields[]", f) for f in FR_FIELDS]
        url = FR_URL + "?" + urllib.parse.urlencode(params)
        data, diag = request_json(url, retries=2)
        time.sleep(REQUEST_PAUSE)
        if not data or "results" not in data:
            status.append((f"Federal Register «{term}»", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
            continue
        added = 0
        for item in data["results"]:
            number = item.get("document_number") or item.get("html_url")
            if number in seen:
                continue
            seen.add(number)
            agencies = ", ".join(a.get("name", "") for a in item.get("agencies") or [] if isinstance(a, dict))
            text = f"{item.get('title', '')}. {item.get('abstract') or ''}"
            doc = make_document(f"FR {item.get('publication_date', '')} {number}", item.get("title", ""),
                                item.get("html_url", ""), item.get("publication_date", ""), text, "regulator", prefer)
            doc["agency"] = agencies
            doc["doc_type"] = item.get("type", "")
            docs.append(doc)
            added += 1
        status.append((f"Federal Register «{term}»", f"ok: найдено {len(data['results'])}, новых {added}"))
    return docs, status


def queries_from_config(raw):
    """Запросы из настроек: пустые отбрасываются, как в v20 (строки и словари с term остаются как есть)."""
    return [q for q in raw or [] if q]


def collect(ctx):
    """Контракт источника: запросы из ctx.config["queries"]; результат в documents и status."""
    queries = queries_from_config(ctx.config.get("queries"))
    result = SourceResult()
    if not queries:
        return result
    result.documents, result.status = collect_federal_register(queries, ctx.days, prefer=ctx.topic_terms,
                                                                  as_of=ctx.as_of)
    return result
