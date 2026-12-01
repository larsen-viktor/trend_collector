"""
sources/gdelt.py: GDELT DOC 2.0 (список статей и динамика упоминаний).

Что отдаёт: заголовки и ссылки статей (ArtList) и временной ряд объёма публикаций (timelinevol,
по флагу ещё timelinetone). GDELT не принимает слова короче 3 знаков: gdelt_safe_query убирает их и
предупреждает в консоли (запрос становится шире). Лимиты строгие: между запросами пауза, на 429 одна
повторная попытка через 30 секунд; метка gdelt=false в запросе паспорта исключает запрос из GDELT.

Паспорт: search_queries (label, lang, query, gdelt, gdelt_sourcelang). Контракт: collect(ctx) -> SourceResult.
Настройки в ctx.config: topic, max_records (до 250), tone (True: ещё и тон), archive_articles и
archive_timeline (функции записи в архив; без них архив не пишется).
Полный результат в v20-виде (gdelt, timeline, diagnostics) лежит в result.details["gdelt"].
"""

import re
import time
import urllib.parse

from datetime import timedelta

from common import (SourceResult, clean_url, fmt_day, iso_now, normalize_article_record, normalize_title,
                    period_end, request_json, utc_now)
from filters import matches_exclude, passes_must_have

NAME = "gdelt"
SUPPORTS_AS_OF = True   # режим «на дату»: период кончается в as_of (ctx.as_of)

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_PAUSE = 15         # пауза перед запросом timeline, секунды
GDELT_RETRIES = 4
GDELT_QUERY_PAUSE = 12   # пауза между запросами GDELT, секунды

def gdelt_dates(days, as_of=None):
    now = period_end(as_of)
    start = now - timedelta(days=days)
    return start.strftime("%Y%m%d%H%M%S"), now.strftime("%Y%m%d%H%M%S")

def collect_gdelt_articles(topic, query, days, max_records, exclude_terms=None, must_have=None, label="", archive=None, as_of=None):
    print("\nGDELT: список статей...")
    start, end = gdelt_dates(days, as_of)
    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": min(max(1, max_records), 250),
        "sort": "DateDesc",
        "startdatetime": start,
        "enddatetime": end,
    }
    url = GDELT_URL + "?" + urllib.parse.urlencode(params)
    data, diag = request_json(url, retries=GDELT_RETRIES)

    result = {
        "records": [],
        "diagnostic": diag,
        "received": 0,
        "archive_inserted": 0,
        "excluded": 0,
        "excluded_by_term": {},
        "off_topic": 0,
        "off_topic_titles": [],
    }
    if not data:
        print("  GDELT ArtList: данных нет; см. диагностику в JSON.")
        return result

    rows = data.get("articles", []) or []
    result["received"] = len(rows)
    collected = iso_now()

    for item in rows:
        title = (item.get("title") or "").strip()
        url_original = (item.get("url") or "").strip()
        if not title or not url_original:
            continue

        hit = matches_exclude(exclude_terms, title, item.get("domain", ""))
        if hit:
            result["excluded"] += 1
            result["excluded_by_term"][hit] = result["excluded_by_term"].get(hit, 0) + 1
            continue
        if not passes_must_have(must_have, title, item.get("domain", ""), url_original):
            result["off_topic"] += 1
            if len(result["off_topic_titles"]) < 200:
                result["off_topic_titles"].append(
                    f"{fmt_day(item.get('seendate', ''))} | {item.get('domain', '')} | {title}")
            continue

        record = {
            "title": title,
            "title_norm": normalize_title(title),
            "url": url_original,
            "domain": item.get("domain", ""),
            "seen": item.get("seendate", ""),
            "language": item.get("language", ""),
            "country": item.get("sourcecountry", ""),
            "source": "GDELT",
            "query_label": label,
        }
        result["records"].append(record)
    # Запись в архив вынесена из источника: archive(records, topic, query, collected) даёт main.py
    # (id записи = make_id(url, title)); без неё архив не пишется.
    result["archive_inserted"] = archive(result["records"], topic, query, collected) if archive else 0
    print(f"  получено {result['received']}, исключено по exclude_terms {result['excluded']}, не по теме {result['off_topic']}, "
          f"пригодных записей {len(result['records'])}, новых в архиве {result['archive_inserted']}")
    return result

def collect_gdelt_timeline(topic, query, days, tone=False, archive=None, as_of=None):
    start, end = gdelt_dates(days, as_of)
    metrics = ("timelinevol", "timelinetone") if tone else ("timelinevol",)
    all_rows = []
    diagnostics = []

    for metric in metrics:
        print(f"\nGDELT: {metric}...")
        time.sleep(GDELT_PAUSE)
        params = {
            "query": query,
            "mode": metric,
            "format": "json",
            "startdatetime": start,
            "enddatetime": end,
        }
        url = GDELT_URL + "?" + urllib.parse.urlencode(params)
        data, diag = request_json(url, retries=GDELT_RETRIES)
        diag["metric"] = metric
        diagnostics.append(diag)

        if not data:
            print(f"  {metric}: ответа с данными нет (HTTP {diag.get('status')}; "
                  f"{diag.get('error') or 'подробности в JSON'}).")
            continue

        rows = []
        for series in data.get("timeline", []) or []:
            for point in series.get("data", []) or []:
                date = point.get("date")
                value = point.get("value")
                if date is not None and value is not None:
                    rows.append({
                        "metric": metric,
                        "date": str(date),
                        "value": float(value),
                    })

        all_rows.extend(rows)
        if archive:
            archive(topic, query, rows)   # строки {metric, date, value}; main.py пишет их в архив
        print(f"  точек: {len(rows)}")

    return all_rows, diagnostics

def gdelt_safe_query(query):
    """Подготавливает запрос для GDELT и предупреждает об удалённых коротких словах.
    Если после очистки не осталось поисковых терминов, возвращает пустую строку."""
    kept, dropped = [], []
    tokens = re.findall(r'"[^"]*"|[()]|[^\s()]+', query or "")
    for token in tokens:
        bare = re.sub(r"\W", "", token, flags=re.UNICODE)
        if (token.startswith('"') or token.endswith(":") or ":" in token
                or token in ("(", ")") or token.upper() == "OR" or len(bare) >= 3):
            kept.append(token)
        else:
            dropped.append(token)

    # После удаления коротких слов убираем OR, оставшийся без операнда,
    # и пустые скобки: например, «AI funding OR 5G» превращается в «funding».
    cleaned = []
    for i, token in enumerate(kept):
        if token.upper() == "OR":
            prev = cleaned[-1] if cleaned else ""
            nxt = kept[i + 1] if i + 1 < len(kept) else ""
            if not prev or prev in ("(", "OR") or not nxt or nxt in (")", "OR"):
                continue
        cleaned.append(token)
    query_text = " ".join(cleaned)
    previous = None
    while previous != query_text:
        previous = query_text
        query_text = re.sub(r"\(\s*\)", " ", query_text)
        query_text = re.sub(r"\s+", " ", query_text).strip()

    query_text = re.sub(r"\(\s+", "(", query_text)
    query_text = re.sub(r"\s+\)", ")", query_text)
    if dropped:
        print("  ВНИМАНИЕ: GDELT не принимает короткие слова; удалены: " + ", ".join(dropped)
              + ". Запрос стал шире — проверьте результаты.")
    if not any(t not in ("(", ")", "OR") and not t.endswith(":") for t in cleaned):
        if dropped:
            print("  GDELT пропущен: после удаления коротких слов поисковых терминов не осталось.")
        return ""
    return query_text

def merge_gdelt_results(results):
    """Объединяет результаты GDELT по нескольким запросам; дубли по ссылке убираются."""
    merged = {
        "records": [], "diagnostic": results[0][1]["diagnostic"] if results else None,
        "diagnostics_all": [], "received": 0, "archive_inserted": 0, "excluded": 0,
        "excluded_by_term": {}, "off_topic": 0, "off_topic_titles": [], "per_query": [],
    }
    seen = set()
    for label, res in results:
        new_unique = 0
        for rec in res["records"]:
            key = clean_url(rec["url"]) or rec["url"]
            if key in seen:
                continue
            seen.add(key)
            merged["records"].append(rec)
            new_unique += 1
        merged["diagnostics_all"].append({"query": label, "diagnostic": res["diagnostic"]})
        for key in ("received", "archive_inserted", "excluded", "off_topic"):
            merged[key] += res[key]
        for term, count in res["excluded_by_term"].items():
            merged["excluded_by_term"][term] = merged["excluded_by_term"].get(term, 0) + count
        merged["off_topic_titles"].extend(res["off_topic_titles"])
        merged["per_query"].append({"label": label, "received": res["received"],
                                    "kept": len(res["records"]), "new_unique": new_unique})
    merged["off_topic_titles"] = merged["off_topic_titles"][:300]
    return merged

def collect_source_gdelt(context):
    topic, days = context["topic"], context["days"]
    queries = [q for q in context["queries"] if q.get("gdelt", True)]
    if not queries:
        print("GDELT пропущен: для всех поисковых запросов указано gdelt=false.")
        empty = {"records": [], "diagnostic": None, "diagnostics_all": [], "received": 0,
                 "excluded": 0, "excluded_by_term": {}, "off_topic": 0,
                 "off_topic_titles": [], "archive_inserted": 0, "per_query": []}
        return {"gdelt": empty, "timeline": [],
                "diagnostics": {"gdelt_artlist": {}, "gdelt_artlist_by_query": [], "gdelt_timeline": []}}
    results = []
    timeline_query = ""
    for index, q in enumerate(queries):
        if index:
            time.sleep(GDELT_QUERY_PAUSE)
        safe_query = gdelt_safe_query(q["query"])
        if not safe_query:
            continue
        text = safe_query + (f" sourcelang:{q['gdelt_sourcelang']}" if q.get("gdelt_sourcelang") else "")
        if not timeline_query:
            timeline_query = text
        print(f"\n[GDELT, запрос {index + 1}/{len(queries)}: {q['label']} ({q['lang']})] {text}")
        res = collect_gdelt_articles(topic, text, days, context["max_records"],
                                     context.get("exclude_terms"), context.get("must_have"),
                                     label=q["label"], archive=context.get("archive_articles"),
                                     as_of=context.get("as_of"))
        if (res["diagnostic"] or {}).get("status") == 429 and not res["received"]:
            print("  GDELT вернул 429: пауза 30 с и повторная попытка")
            time.sleep(30)
            res = collect_gdelt_articles(topic, text, days, context["max_records"],
                                         context.get("exclude_terms"), context.get("must_have"),
                                         label=q["label"], archive=context.get("archive_articles"),
                                         as_of=context.get("as_of"))
        results.append((q["label"], res))
    merged = merge_gdelt_results(results)
    if timeline_query:
        time.sleep(GDELT_QUERY_PAUSE)
        timeline, timeline_diag = collect_gdelt_timeline(topic, timeline_query, days, context["tone"],
                                                           archive=context.get("archive_timeline"), as_of=context.get("as_of"))
    else:
        print("GDELT: timeline пропущен — нет пригодного поискового запроса.")
        timeline, timeline_diag = [], []
    return {"gdelt": merged, "timeline": timeline,
            "diagnostics": {"gdelt_artlist": merged["diagnostic"],
                            "gdelt_artlist_by_query": merged["diagnostics_all"],
                            "gdelt_timeline": timeline_diag}}


def collect(ctx):
    """Контракт источника. Запросы из ctx.queries (запросы с gdelt=false пропускаются)."""
    config = ctx.config
    context = {"topic": config.get("topic", ""), "days": ctx.days, "queries": ctx.queries,
               "max_records": config.get("max_records", 250), "tone": config.get("tone", False),
               "exclude_terms": ctx.exclude_terms, "must_have": ctx.must_have,
               "archive_articles": config.get("archive_articles"), "archive_timeline": config.get("archive_timeline"),
               "as_of": ctx.as_of}
    full = collect_source_gdelt(context)
    result = SourceResult()
    result.records = [normalize_article_record(r, "gdelt") for r in full["gdelt"]["records"]]
    for item in full["gdelt"]["per_query"]:
        result.status.append((f"GDELT: {item['label']}",
                              f"получено {item['received']}, пригодных {item['kept']}, новых уникальных {item['new_unique']}"))
    result.details["gdelt"] = full
    return result
