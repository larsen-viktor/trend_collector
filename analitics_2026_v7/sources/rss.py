"""
sources/rss.py: RSS 2.0 и Atom ленты.

Паспорт: rss_feeds = [{"url": "...", "label": "..."}, ...] (или просто строки-адреса).
RSS отдаёт только последние записи ленты, истории за прошлые периоды в нём нет.
Разбор ленты (parse_feed) используют и другие источники (Bing News).

Контракт источника: collect(ctx) -> SourceResult. Настройки читаются из ctx.config["feeds"].
"""

import time
import xml.etree.ElementTree as ET

from datetime import timedelta

from common import (ARTICLE_UA, SourceResult, clean_text, clean_url, make_id, normalize_article_record,
                    normalize_title, parse_date_any, request_text, utc_now)
from filters import matches_exclude, passes_must_have
from textparse import extract_article_text

NAME = "rss"
FEED_FULLTEXT_MIN = 300   # короткий текст внутри ленты за полный текст статьи не считаем
REQUEST_PAUSE = 1.0       # пауза после запроса к ленте, секунды


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child_text(element, *names):
    for child in element:
        if _local(child.tag).lower() in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _atom_link(element):
    best = ""
    for child in element:
        if _local(child.tag) == "link":
            href = child.attrib.get("href", "")
            if href and child.attrib.get("rel", "alternate") == "alternate":
                return href
            best = best or href
    return best


def parse_feed(xml_text, label, days, exclude_terms, must_have, source_id="rss", url_fix=None):
    """Разбирает RSS 2.0 и Atom. Возвращает (записи, статистика)."""
    stats = {"items": 0, "kept": 0, "excluded": 0, "off_topic": 0, "old": 0, "with_text": 0}
    try:
        root = ET.fromstring(xml_text.lstrip("\ufeff").strip())
    except ET.ParseError as exc:
        return [], {"error": f"не XML: {exc}"}
    channel_title = ""
    for element in root.iter():
        if _local(element.tag) == "title" and (element.text or "").strip():
            channel_title = element.text.strip()
            break
    source_name = label or channel_title or source_id
    limit_day = (utc_now() - timedelta(days=days)).strftime("%Y%m%d")
    records = []
    for entry in root.iter():
        if _local(entry.tag) not in ("item", "entry"):
            continue
        stats["items"] += 1
        title = clean_text(_child_text(entry, "title"))
        link = _child_text(entry, "link") or _atom_link(entry)
        if url_fix:
            link = url_fix(link)
        if not title or not link.startswith("http"):
            continue
        description = clean_text(_child_text(entry, "description", "summary"))
        content_html = _child_text(entry, "encoded", "content")
        published = parse_date_any(_child_text(entry, "pubdate", "updated", "published", "date"))
        if published and published[:8] < limit_day:
            stats["old"] += 1
            continue
        hit = matches_exclude(exclude_terms, title, description)
        if hit:
            stats["excluded"] += 1
            continue
        if not passes_must_have(must_have, title, description, source_name, link):
            stats["off_topic"] += 1
            continue
        full_text = extract_article_text(content_html) if len(content_html) >= FEED_FULLTEXT_MIN else ""
        if full_text:
            stats["with_text"] += 1
        records.append({
            "id": make_id(link, title), "title": title, "title_norm": normalize_title(title),
            "link": link, "clean_link": clean_url(link) or link, "source": source_name,
            "published": published, "description": description[:600],
            "full_text": full_text, "source_id": source_id,
        })
        stats["kept"] += 1
    return records, stats


def collect_rss_feeds(feeds, days, exclude_terms, must_have):
    records, status = [], []
    for feed in feeds:
        url, label = feed["url"], feed.get("label") or ""
        raw, diag = request_text(url, retries=2, timeout=25, user_agent=ARTICLE_UA)
        time.sleep(REQUEST_PAUSE)
        if not raw:
            status.append((f"RSS {url}", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
            continue
        items, stats = parse_feed(raw, label, days, exclude_terms, must_have, "rss")
        if stats.get("error"):
            status.append((f"RSS {url}", "ошибка: " + stats["error"]))
            continue
        records.extend(items)
        status.append((f"RSS {url}",
                       f"ok: записей в ленте {stats['items']}, по теме {stats['kept']} "
                       f"(с полным текстом {stats['with_text']}), старше периода {stats['old']}, "
                       f"не по теме {stats['off_topic']}"))
    return records, status


def feeds_from_config(raw):
    """Список лент из настроек: строки и словари приводятся к {"url", "label"}; не http отбрасываются."""
    feeds = []
    for item in raw or []:
        if isinstance(item, str):
            item = {"url": item}
        if isinstance(item, dict) and str(item.get("url") or "").startswith("http"):
            feeds.append({"url": item["url"].strip(), "label": str(item.get("label") or "").strip()})
    return feeds


def collect(ctx):
    """Контракт источника: ленты из ctx.config["feeds"]; записи нормализуются в общий формат."""
    feeds = feeds_from_config(ctx.config.get("feeds"))
    result = SourceResult()
    if not feeds:
        return result
    raw_records, status = collect_rss_feeds(feeds, ctx.days, ctx.exclude_terms, ctx.must_have)
    result.records = [normalize_article_record(r, r.get("source_id", "rss")) for r in raw_records]
    result.status = status
    return result
