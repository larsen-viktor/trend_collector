"""
sources/google_news.py: Google News RSS (поиск по неделям, по умолчанию окна 7 дней).

Источник даёт заголовки и ссылки news.google.com. Описание у Google News почти всегда равно заголовку
(статус TITLE_DUPLICATE). Полный текст получают отдельным этапом: старые ссылки раскрываются офлайн
(decode_gnews_offline), новые только по флагу через недокументированный служебный запрос
(decode_gnews_online: может перестать работать, не гонять часто, после первого 429 раскрытие надо
останавливать). Окно, в котором пришло 100 записей, помечается at_limit: хвост окна теряется.

Паспорт: search_queries (label, lang, query, edition). Контракт: collect(ctx) -> SourceResult.
Настройки в ctx.config: interval_days (окно в днях), topic (для архива), archive (функция записи в архив).
Подробная статистика по окнам и запросам лежит в result.details["google_news"].
"""

import base64
import difflib
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from collections import Counter
from datetime import timedelta

from common import (ARTICLE_UA, SourceResult, clean_text, clean_url, fmt_day, iso_now, make_id,
                    normalize_article_record, normalize_title, parse_pubdate, request_text,
                    strip_source_suffix, today_date, utc_now)
from filters import matches_exclude, passes_must_have

NAME = "google_news"
SUPPORTS_AS_OF = True   # окна дат кончаются в as_of (ctx.as_of)

GNEWS_SEARCH_URL = "https://news.google.com/rss/search"
GNEWS_PAUSE = 1.0              # пауза между окнами, секунды
GNEWS_INTERVAL_DAYS = 7        # длина окна в днях (main.py может задать другую через config)
GNEWS_LIMIT_PER_INTERVAL = 100  # столько записей Google News отдаёт максимум: окно на пределе теряет хвост
GNEWS_DECODE_PAUSE = 8         # пауза между раскрытиями ссылок (используется этапом полного текста)
GNEWS_DECODE_MAX = 30          # максимум раскрытий за запуск

LANG_EDITIONS = {
    "en": ("en-US", "US", "US:en"),
    "ru": ("ru", "RU", "RU:ru"),
    "ka": ("ka", "GE", "GE:ka"),
    "uk": ("uk", "UA", "UA:uk"),
    "de": ("de", "DE", "DE:de"),
    "fr": ("fr", "FR", "FR:fr"),
    "es": ("es", "ES", "ES:es"),
    "zh": ("zh-CN", "CN", "CN:zh-Hans"),
}

def date_windows(days, interval_days=None, as_of=None):
    """Разбивает период на непересекающиеся календарные окна."""
    interval_days = interval_days or GNEWS_INTERVAL_DAYS
    end = today_date(as_of) + timedelta(days=1)
    start = end - timedelta(days=days)
    windows = []
    cursor = start
    while cursor < end:
        next_cursor = min(cursor + timedelta(days=interval_days), end)
        windows.append((cursor, next_cursor))
        cursor = next_cursor
    return windows

def classify_description(description, title):
    desc = normalize_title(description)
    head = normalize_title(strip_source_suffix(title, ""))
    if not desc:
        return "EMPTY"
    if not head:
        return "HAS_TEXT"

    # Google иногда добавляет к заголовку пунктуацию/небольшой хвост.
    ratio = difflib.SequenceMatcher(None, desc, head).ratio()
    if desc == head or ratio >= 0.94:
        return "TITLE_DUPLICATE"
    if head in desc or desc in head:
        shorter = min(len(desc), len(head))
        longer = max(len(desc), len(head))
        if longer and shorter / longer >= 0.85:
            return "TITLE_DUPLICATE"
    return "ADDITIONAL_TEXT"

def collect_google_news(topic, query, days, exclude_terms=None, must_have=None,
                        lang="en", label="", edition=None, interval_days=None, archive=None, as_of=None):
    interval_days = interval_days or GNEWS_INTERVAL_DAYS
    print(f"\nGoogle News RSS: поиск по временным интервалам [{label or 'основной'}, {lang}]...")
    hl, gl, ceid = edition or LANG_EDITIONS.get(lang, LANG_EDITIONS["en"])
    all_records = {}
    diagnostics = []
    window_stats = []
    collected = iso_now()
    excluded = 0
    excluded_by_term = {}
    off_topic = 0
    off_topic_titles = []

    windows = date_windows(days, interval_days, as_of)
    for index, (start, end) in enumerate(windows, 1):
        # after/before задаются календарными датами; передаём полуоткрытое окно.
        query_window = f"{query} after:{start.isoformat()} before:{end.isoformat()}"
        params = {
            "q": query_window,
            "hl": hl,
            "gl": gl,
            "ceid": ceid,
        }
        url = GNEWS_SEARCH_URL + "?" + urllib.parse.urlencode(params)
        print(f"  окно {index}/{len(windows)}: {start} — {end - timedelta(days=1)}")
        raw, diag = request_text(url, retries=3)
        diag["window_start"] = start.isoformat()
        diag["window_end_exclusive"] = end.isoformat()
        diagnostics.append(diag)

        if not raw:
            window_stats.append({
                "start": start.isoformat(), "end_exclusive": end.isoformat(),
                "received": 0, "at_limit": False, "error": diag.get("error"),
            })
            time.sleep(GNEWS_PAUSE)
            continue

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            diag["error"] = f"RSS parse error: {exc}"
            window_stats.append({
                "start": start.isoformat(), "end_exclusive": end.isoformat(),
                "received": 0, "at_limit": False, "error": str(exc),
            })
            time.sleep(GNEWS_PAUSE)
            continue

        items = root.findall("./channel/item")
        at_limit = len(items) >= GNEWS_LIMIT_PER_INTERVAL
        window_stats.append({
            "start": start.isoformat(),
            "end_exclusive": end.isoformat(),
            "received": len(items),
            "at_limit": at_limit,
            "error": None,
        })

        for item in items:
            title = clean_text(item.findtext("title"))
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue

            source_el = item.find("source")
            source = clean_text(source_el.text if source_el is not None else "")
            description = clean_text(item.findtext("description"))
            hit = matches_exclude(exclude_terms, title, description, source)
            if hit:
                excluded += 1
                excluded_by_term[hit] = excluded_by_term.get(hit, 0) + 1
                continue
            if not passes_must_have(must_have, title, description, source):
                off_topic += 1
                if len(off_topic_titles) < 200:
                    off_topic_titles.append(f"{fmt_day(parse_pubdate(item.findtext('pubDate')))} | {source} | {title}")
                continue
            published = parse_pubdate(item.findtext("pubDate"))
            normalized_title = normalize_title(strip_source_suffix(title, source))
            record_id = make_id(link, title)

            record = {
                "id": record_id,
                "title": title,
                "title_norm": normalized_title,
                "link": link,
                "clean_link": clean_url(link),
                "source": source,
                "published": published,
                "description": description,
                "description_status": classify_description(description, title),
                "window_start": start.isoformat(),
                "window_end_exclusive": end.isoformat(),
                "query_label": label,
            }

            # Если одна публикация попала в соседние/повторные выдачи,
            # оставляем запись с наиболее длинным описанием.
            key = record["clean_link"] or record_id
            previous = all_records.get(key)
            if previous is None or len(description) > len(previous["description"]):
                all_records[key] = record

        time.sleep(GNEWS_PAUSE)

    records = sorted(
        all_records.values(),
        key=lambda x: x["published"] or "",
        reverse=True,
    )

    # Запись в архив вынесена из источника: её делает функция archive(records, topic, query, collected),
    # которую передаёт main.py (без неё архив не пишется, inserted = 0).
    inserted = archive(records, topic, query, collected) if archive else 0

    counts = Counter(r["description_status"] for r in records)
    print(f"  исключено по exclude_terms (с повторами по окнам): {excluded}")
    print(f"  отсеяно как не по теме must_have (с повторами по окнам): {off_topic}")
    print(f"  уникальных публикаций в текущем сборе: {len(records)}")
    print(f"  описания: дополнительные {counts['ADDITIONAL_TEXT']}, "
          f"повтор заголовка {counts['TITLE_DUPLICATE']}, пустые {counts['EMPTY']}")
    print(f"  новых записей в архиве: {inserted}")

    return {
        "records": records,
        "diagnostics": diagnostics,
        "windows": window_stats,
        "unique_records": len(records),
        "excluded": excluded,
        "excluded_by_term": excluded_by_term,
        "off_topic": off_topic,
        "off_topic_titles": off_topic_titles,
        "archive_inserted": inserted,
        "description_counts": dict(counts),
        "any_window_at_limit": any(w["at_limit"] for w in window_stats),
    }

def merge_news_results(results):
    """Объединяет результаты Google News по нескольким запросам."""
    merged = {
        "records": [], "diagnostics": [], "windows": [], "excluded": 0,
        "excluded_by_term": {}, "off_topic": 0, "off_topic_titles": [],
        "archive_inserted": 0, "description_counts": {}, "any_window_at_limit": False,
        "per_query": [],
    }
    by_key = {}
    for label, res in results:
        new_unique = 0
        for rec in res["records"]:
            key = rec.get("clean_link") or rec["id"]
            previous = by_key.get(key)
            if previous is None:
                new_unique += 1
                by_key[key] = rec
            elif len(rec.get("description", "")) > len(previous.get("description", "")):
                by_key[key] = rec
        for diag in res["diagnostics"]:
            diag["query_label"] = label
        merged["diagnostics"].extend(res["diagnostics"])
        merged["windows"].extend(dict(w, query=label) for w in res["windows"])
        for key in ("excluded", "off_topic", "archive_inserted"):
            merged[key] += res[key]
        for term, count in res["excluded_by_term"].items():
            merged["excluded_by_term"][term] = merged["excluded_by_term"].get(term, 0) + count
        for status, count in res["description_counts"].items():
            merged["description_counts"][status] = merged["description_counts"].get(status, 0) + count
        merged["off_topic_titles"].extend(res["off_topic_titles"])
        merged["any_window_at_limit"] = merged["any_window_at_limit"] or res["any_window_at_limit"]
        merged["per_query"].append({
            "label": label, "unique": len(res["records"]), "new_unique": new_unique,
            "windows_at_limit": sum(1 for w in res["windows"] if w.get("at_limit")),
            "windows_failed": sum(1 for w in res["windows"] if w.get("error")),
        })
    merged["records"] = sorted(by_key.values(), key=lambda r: r.get("published") or "", reverse=True)
    merged["unique_records"] = len(merged["records"])
    merged["off_topic_titles"] = merged["off_topic_titles"][:300]
    return merged

# ---------------- РАСКРЫТИЕ ССЫЛОК GOOGLE NEWS ----------------


def is_google_news_link(url):
    return urllib.parse.urlsplit(url or "").netloc.lower() == "news.google.com"


def gnews_article_id(link):
    return urllib.parse.urlsplit(link).path.rstrip("/").split("/")[-1]


def decode_gnews_offline(link):
    """Старые ссылки Google News содержат обычный URL внутри base64.
    У новых формата (AU_yqL...) внутри только токен, и этот способ не работает."""
    gid = gnews_article_id(link)
    try:
        raw = base64.urlsafe_b64decode(gid + "=" * (-len(gid) % 4))
    except Exception:
        return None
    match = re.search(rb"https?://[\x21-\x7e]+", raw)
    return match.group(0).decode("ascii", errors="ignore") if match else None


def _parse_batchexecute(payload):
    """Достаёт ссылку из ответа batchexecute. Формат не документирован, поэтому сначала
    разбираем JSON построчно (без обрезки хвоста, из-за неё в v15 терялись ответы),
    потом пробуем запасной поиск по тексту."""
    decoder = json.JSONDecoder()
    for line in (payload or "").splitlines():
        line = line.strip()
        if not line.startswith("[["):
            continue
        try:
            parsed, _ = decoder.raw_decode(line)
        except ValueError:
            continue
        for row in parsed:
            if isinstance(row, list) and len(row) > 2 and row[1] == "Fbv4je" and isinstance(row[2], str):
                try:
                    inner = json.loads(row[2])
                except ValueError:
                    continue
                if isinstance(inner, list) and len(inner) > 1 and str(inner[1]).startswith("http"):
                    return inner[1]
    match = re.search(r'garturlres\\*"\s*,\s*\\*"(https?://[^"\\]+)', payload or "")
    if match:
        return match.group(1).replace("\\u003d", "=").replace("\\u0026", "&")
    return None


def _is_429(diag):
    diag = diag or {}
    return diag.get("status") == 429 or "429" in str(diag.get("error") or "")


def decode_gnews_online(link):
    """Необязательный способ для новых ссылок: служебный запрос к Google News
    (batchexecute). Не документирован и может перестать работать в любой момент.
    Включается флагом --resolve-gnews. Возвращает (ссылка или None, диагностика)."""
    gid = gnews_article_id(link)
    page, diag = request_text(f"https://news.google.com/articles/{gid}",
                              retries=2, timeout=25, user_agent=ARTICLE_UA)
    if not page:
        diag["error"] = diag.get("error") or f"страница Google News не получена (HTTP {diag.get('status')})"
        return None, diag
    sig = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sig and ts):
        diag["error"] = "не найдены signature/timestamp на странице Google News"
        return None, diag
    inner = (
        '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
        f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{gid}",{ts.group(1)},"{sig.group(1)}"]'
    )
    body = "f.req=" + urllib.parse.quote(json.dumps([[["Fbv4je", inner]]]))
    request = urllib.request.Request(
        "https://news.google.com/_/DotsSplashUi/data/batchexecute",
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                 "User-Agent": ARTICLE_UA},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            payload = response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        diag["error"] = f"batchexecute: {exc}"
        diag["status"] = getattr(exc, "code", None)
        return None, diag
    url = _parse_batchexecute(payload)
    if url:
        return url, diag
    diag["error"] = "ответ batchexecute без ссылки: " + payload[:120].replace("\n", " ")
    return None, diag


def collect(ctx):
    """Контракт источника. Запросы берутся из ctx.queries (label, lang, query, edition)."""
    config = ctx.config
    results = []
    total = len(ctx.queries)
    for index, q in enumerate(ctx.queries, 1):
        print(f"\n[Google News, запрос {index}/{total}: {q['label']} ({q['lang']})] {q['query']}")
        res = collect_google_news(config.get("topic", ""), q["query"], ctx.days, ctx.exclude_terms, ctx.must_have,
                                  lang=q["lang"], label=q["label"], edition=q.get("edition"),
                                  interval_days=config.get("interval_days"), archive=config.get("archive"),
                                  as_of=ctx.as_of)
        results.append((q["label"], res))
    merged = merge_news_results(results)
    result = SourceResult()
    result.records = [normalize_article_record(r, "google_news") for r in merged["records"]]
    for item in merged["per_query"]:
        result.status.append((f"Google News: {item['label']}",
                              f"{item['unique']} публикаций, окон на пределе {item['windows_at_limit']}, "
                              f"окон с ошибкой {item['windows_failed']}"))
    result.details["google_news"] = merged
    return result
