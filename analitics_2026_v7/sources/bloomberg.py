"""
sources/bloomberg.py: новости Bloomberg через поиск Google News (site:bloomberg.com).

Зачем через Google News: у Bloomberg пейволл и нестабильная лента, а заголовок и дата в поиске приходят.
Что делает: для каждого запроса темы из ctx.queries (первые MAX_QUERIES) ищет
    (запрос темы) site:bloomberg.com when:Nd
Разбор ленты делает parse_feed из rss.py.

Включение: "bloomberg" в списке "sources" паспорта. Настройки не нужны; необязательно:
  "source_settings": {"bloomberg": {"max_queries": 2}}
Контракт: collect(ctx) -> SourceResult.
"""

import time
import urllib.parse

from datetime import timedelta

from common import ARTICLE_UA, SourceResult, normalize_article_record, request_text
from sources.rss import parse_feed

NAME = "bloomberg"
SUPPORTS_AS_OF = True   # с as_of период задаётся after/before

LABEL = "Bloomberg"
DOMAIN = "bloomberg.com"
SEARCH_URL = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
MAX_QUERIES = 3        # сколько запросов паспорта уходит в поиск
REQUEST_PAUSE = 2.0    # пауза после запроса, секунды


def build_query(query, days, as_of=None):
    """Запрос темы, ограниченный сайтом и периодом. Скобки нужны, чтобы OR внутри запроса не ломал site:.
    С as_of период задаётся датами after/before (полуоткрытое окно, как в google_news), без as_of: when:Nd."""
    if as_of:
        end = as_of + timedelta(days=1)
        start = end - timedelta(days=max(1, int(days)))
        return f"({query}) site:{DOMAIN} after:{start.isoformat()} before:{end.isoformat()}"
    return f"({query}) site:{DOMAIN} when:{max(1, int(days))}d"


def collect_bloomberg(queries, days, exclude_terms, must_have, max_queries=MAX_QUERIES, as_of=None):
    records, status, seen = [], [], set()
    for q in queries[:max_queries]:
        name = f"{LABEL} «{q['label']}»"
        url = SEARCH_URL.format(q=urllib.parse.quote(build_query(q["query"], days, as_of)))
        raw, diag = request_text(url, retries=2, timeout=25, user_agent=ARTICLE_UA)
        time.sleep(REQUEST_PAUSE)
        if not raw:
            status.append((name, f"ошибка: HTTP {diag.get('status')}"))
            continue
        items, stats = parse_feed(raw, LABEL, days, exclude_terms, must_have, NAME)
        if stats.get("error"):
            status.append((name, "ошибка: " + stats["error"]))
            continue
        new = [i for i in items if i["link"] not in seen]
        seen.update(i["link"] for i in new)
        records.extend(new)
        status.append((name, f"ok: записей {stats['items']}, по теме {stats['kept']}, новых {len(new)}"))
    return records, status


def collect(ctx):
    """Контракт источника: запросы из ctx.queries; записи нормализуются в общий формат."""
    result = SourceResult()
    if not ctx.queries:
        return result
    try:
        limit = max(1, int((ctx.config or {}).get("max_queries") or MAX_QUERIES))
    except (TypeError, ValueError):
        limit = MAX_QUERIES
    print(f"\n{LABEL}...")
    raw_records, status = collect_bloomberg(ctx.queries, ctx.days, ctx.exclude_terms, ctx.must_have, limit,
                                                   as_of=ctx.as_of)
    result.records = [normalize_article_record(r, NAME) for r in raw_records]
    result.status = status
    return result
