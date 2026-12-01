"""
sources/thenextweb.py: новости The Next Web: поиск Google News (site:thenextweb.com) и прямая RSS-лента.

Что делает:
  1. для каждого запроса темы из ctx.queries (первые MAX_QUERIES) ищет
         (запрос темы) site:thenextweb.com when:Nd
  2. читает ленту сайта (FEED_URL). RSS отдаёт только свежие записи, истории за период в нём нет.
     Адрес ленты не проверен: если лента недоступна, в статусе будет «ошибка», поиск при этом работает.
Разбор делает parse_feed из rss.py. Дубли ссылок внутри источника склеиваются.

Включение: "thenextweb" в списке "sources" паспорта. Необязательно:
  "source_settings": {"thenextweb": {"feed": "https://...", "max_queries": 2}}   ("feed": "" отключает ленту)
Контракт: collect(ctx) -> SourceResult.
"""

import time
import urllib.parse

from datetime import timedelta

from common import ARTICLE_UA, SourceResult, normalize_article_record, request_text
from sources.rss import parse_feed

NAME = "thenextweb"
SUPPORTS_AS_OF = True   # с as_of: поиск по after/before, лента (только свежее) отключается

LABEL = "The Next Web"
DOMAIN = "thenextweb.com"
FEED_URL = "https://thenextweb.com/feed"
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


def collect_thenextweb(queries, days, exclude_terms, must_have, feed_url=FEED_URL, max_queries=MAX_QUERIES,
                       as_of=None):
    records, status, seen = [], [], set()

    def add(items):
        new = [i for i in items if i["link"] not in seen]
        seen.update(i["link"] for i in new)
        records.extend(new)
        return len(new)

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
        status.append((name, f"ok: записей {stats['items']}, по теме {stats['kept']}, новых {add(items)}"))
    if feed_url and not as_of:   # лента отдаёт только свежее: в режиме as_of она дала бы данные из будущего
        name = f"{LABEL} (лента)"
        raw, diag = request_text(feed_url, retries=2, timeout=25, user_agent=ARTICLE_UA)
        time.sleep(REQUEST_PAUSE)
        if not raw:
            status.append((name, f"ошибка: HTTP {diag.get('status')}"))
        else:
            items, stats = parse_feed(raw, LABEL, days, exclude_terms, must_have, NAME)
            if stats.get("error"):
                status.append((name, "ошибка: " + stats["error"]))
            else:
                status.append((name, f"ok: записей в ленте {stats['items']}, по теме {stats['kept']}, "
                                     f"новых {add(items)}"))
    return records, status


def collect(ctx):
    """Контракт источника: запросы из ctx.queries; записи нормализуются в общий формат."""
    result = SourceResult()
    if not ctx.queries:
        return result
    config = ctx.config or {}
    feed_url = str(config["feed"]).strip() if "feed" in config else FEED_URL
    try:
        limit = max(1, int(config.get("max_queries") or MAX_QUERIES))
    except (TypeError, ValueError):
        limit = MAX_QUERIES
    print(f"\n{LABEL}...")
    raw_records, status = collect_thenextweb(ctx.queries, ctx.days, ctx.exclude_terms, ctx.must_have,
                                             feed_url, limit, as_of=ctx.as_of)
    result.records = [normalize_article_record(r, NAME) for r in raw_records]
    result.status = status
    return result
