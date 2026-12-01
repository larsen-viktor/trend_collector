"""
sources/bing.py: Bing News (RSS-выдача поиска новостей, без ключа).

Что отдаёт: публикации по поисковым запросам паспорта (первые 3 запроса). Разбор ленты делает parse_feed
из rss.py. Ссылки Bing содержат настоящий адрес статьи в параметре url=, он подставляется вместо ссылки Bing;
источником записи становится домен статьи. Выдача капризная: по умолчанию источник выключен, пока не проверено,
что в ссылках есть прямые адреса (в статусе пишется их число).

Включение: ctx.config["enabled"] (bing_news в паспорте) или ctx.flags["bing"] (флаг --bing). Иначе источник молчит.
Контракт: collect(ctx) -> SourceResult; запросы берутся из ctx.queries (label, query).
"""

import time
import urllib.parse

from common import ARTICLE_UA, SourceResult, normalize_article_record, request_text
from sources.rss import parse_feed

NAME = "bing"

BING_URL = "https://www.bing.com/news/search?q="
MAX_QUERIES = 3        # сколько запросов паспорта уходит в Bing
REQUEST_PAUSE = 2.0    # пауза после запроса, секунды


def bing_real_url(link):
    """Ссылка Bing News содержит настоящий адрес статьи в параметре url=."""
    if "bing.com" in link and "url=" in link:
        values = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("url")
        if values:
            return values[0]
    return link


def collect_bing_news(queries, days, exclude_terms, must_have):
    records, status = [], []
    for q in queries[:MAX_QUERIES]:
        url = BING_URL + urllib.parse.quote(q["query"]) + "&format=rss"
        raw, diag = request_text(url, retries=2, timeout=25, user_agent=ARTICLE_UA)
        time.sleep(REQUEST_PAUSE)
        if not raw:
            status.append((f"Bing News «{q['label']}»", f"ошибка: HTTP {diag.get('status')}"))
            continue
        items, stats = parse_feed(raw, "", days, exclude_terms, must_have, "bing", url_fix=bing_real_url)
        if stats.get("error"):
            status.append((f"Bing News «{q['label']}»", "ошибка: " + stats["error"]))
            continue
        for item in items:
            item["source"] = urllib.parse.urlsplit(item["link"]).netloc.lower().removeprefix("www.") or "bing"
        direct = sum(1 for i in items if "bing.com" not in i["link"])
        records.extend(items)
        status.append((f"Bing News «{q['label']}»",
                       f"ok: записей {stats['items']}, по теме {stats['kept']}, прямых ссылок на статьи {direct}"))
    return records, status


def collect(ctx):
    """Контракт источника: запросы из ctx.queries; записи нормализуются в общий формат."""
    result = SourceResult()
    if not (ctx.config.get("enabled") or ctx.flags.get("bing")) or not ctx.queries:
        return result
    print("\nBing News RSS...")
    raw_records, status = collect_bing_news(ctx.queries, ctx.days, ctx.exclude_terms, ctx.must_have)
    result.records = [normalize_article_record(r, "bing") for r in raw_records]
    result.status = status
    return result
