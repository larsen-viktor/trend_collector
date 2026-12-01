"""
reports.py: отчёты запуска: выжимка (txt), полный JSON, список отсеянного, пакет для ИИ.

make_digest и write_digest строят выжимку по данным GDELT, Google News и Wikipedia; repeated_titles,
similar_title_groups, find_spikes, top_words считают подсказки для неё; build_numeric_series приводит ряды
(GDELT timeline, просмотры Wikipedia) к общему виду. create_reports собирает всё вместе: склеивает публикации
в события, ставит темы, получает полные тексты, проверяет достаточность данных, считает динамику тем и пишет
четыре файла в REPORT_DIR (имя: <тема>_<run_id>...): .json, _digest.txt, _dropped_off_topic.txt, _ai_pack.txt.

Отличия от v20 (на результат не влияют): номер запуска и лимит выжимки передаются явно (run_id, opts["digest_limit"]),
а не через глобальные переменные; при passport=None не падает; записи дополнительных источников принимаются и сырыми
(как в v20), и уже нормализованными (как отдают источники из sources).
Поведение совпадает с v20 (tests/test_reports.py сверяет файлы).
"""

import difflib
import json
import re
import time

from collections import Counter

import common
from analysis import (check_required_data, other_terms_lines, other_theme_terms, sufficiency_lines,
                      theme_trend_lines, theme_trends, trusted_domains)
from ai_pack import write_ai_pack
from asof import as_of_header
from common import (SCHEMA_VERSION, STOPWORDS, VERSION, fmt_day, iso_now, normalize_article_record,
                    normalize_title, safe_filename, utc_now)
from events import build_events
from filters import assign_themes
from fulltext import attach_fulltext, load_manual_docs

DIGEST_LIMIT = 80   # сколько записей показывать в выжимке (opts["digest_limit"] заменяет)

# Источники основного сбора для поля source_registry в JSON (как в v20; дополнительные источники в sources/__init__.py).
SOURCE_REGISTRY = {
    "gdelt": {"kind": "publication_and_timeseries", "enabled_by_default": True},
    "google_news": {"kind": "publication", "enabled_by_default": True},
    "wikipedia": {"kind": "timeseries", "enabled_by_default": False},
}


def repeated_titles(records, limit=15):
    groups = {}
    for r in records:
        key = r.get("title_norm") or normalize_title(r.get("title", ""))
        if key:
            groups.setdefault(key, []).append(r)

    result = []
    for key, group in groups.items():
        if len(group) > 1:
            result.append({
                "count": len(group),
                "title": group[0].get("title", key),
                "sources": sorted({x.get("source") or x.get("domain", "") for x in group if x.get("source") or x.get("domain")}),
                "links": [x.get("link") or x.get("url") for x in group[:10]],
            })
    return sorted(result, key=lambda x: x["count"], reverse=True)[:limit]


def similar_title_groups(records, threshold=0.90, limit=20):
    """
    Находит очень похожие заголовки внутри текущей выборки.
    Это подсказка для ручной проверки, не автоматическое слияние публикаций.
    """
    candidates = []
    seen_pairs = set()
    normalized = [
        (i, normalize_title(r.get("title", "")), r)
        for i, r in enumerate(records) if r.get("title")
    ]

    for pos, (i, title_a, rec_a) in enumerate(normalized):
        if len(title_a) < 20:
            continue
        for j, title_b, rec_b in normalized[pos + 1:]:
            if i == j or len(title_b) < 20:
                continue
            pair = (min(i, j), max(i, j))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            ratio = difflib.SequenceMatcher(None, title_a, title_b).ratio()
            if ratio >= threshold and title_a != title_b:
                candidates.append({
                    "similarity": round(ratio, 3),
                    "title_a": rec_a.get("title", ""),
                    "title_b": rec_b.get("title", ""),
                    "source_a": rec_a.get("source") or rec_a.get("domain", ""),
                    "source_b": rec_b.get("source") or rec_b.get("domain", ""),
                })
    candidates.sort(key=lambda x: x["similarity"], reverse=True)
    return candidates[:limit]


def find_spikes(points, value_key="value", min_points=7):
    values = [float(p[value_key]) for p in points]
    if len(values) < min_points:
        return []
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    std = variance ** 0.5
    if std == 0:
        return []
    found = [p for p in points if float(p[value_key]) > mean + 2 * std]
    return sorted(found, key=lambda p: float(p[value_key]), reverse=True)[:10]


def top_words(records, limit=20):
    counter = Counter()
    for r in records:
        for word in re.findall(r"[^\W\d_]{4,}", (r.get("title") or "").lower(), flags=re.UNICODE):
            if word not in STOPWORDS:
                counter[word] += 1
    return counter.most_common(limit)


def make_digest(topic, query, gnews_query, days, gdelt, timeline, news, wiki):
    gdelt_records = gdelt["records"]
    news_records = news["records"]

    domains = Counter(r.get("domain", "") for r in gdelt_records if r.get("domain"))
    sources = Counter(r.get("source", "") for r in news_records if r.get("source"))
    news_by_day = Counter(r["published"][:8] for r in news_records if r.get("published"))

    timeline_vol = [r for r in timeline if r["metric"] == "timelinevol"]
    timeline_tone = [r for r in timeline if r["metric"] == "timelinetone"]

    description_counts = Counter(r["description_status"] for r in news_records)
    wiki_totals = {
        title: sum(p["views"] for p in points)
        for title, points in wiki.items()
    }

    return {
        "topic": topic,
        "gdelt_query": query,
        "google_news_query": gnews_query,
        "period_days": days,
        "created_utc": iso_now(),
        "current_run_only": True,
        "gdelt": {
            "received": gdelt["received"],
            "usable_records": len(gdelt_records),
            "archive_inserted": gdelt["archive_inserted"],
            "excluded": gdelt.get("excluded", 0),
            "excluded_by_term": gdelt.get("excluded_by_term", {}),
            "off_topic": gdelt.get("off_topic", 0),
            "sample_date_range": [
                min((r["seen"] for r in gdelt_records if r.get("seen")), default=None),
                max((r["seen"] for r in gdelt_records if r.get("seen")), default=None),
            ],
            "top_domains": domains.most_common(15),
            "repeated_titles": repeated_titles(gdelt_records),
            "similar_title_candidates": similar_title_groups(gdelt_records),
            "top_title_words": top_words(gdelt_records),
            "timeline_volume_points": len(timeline_vol),
            "timeline_tone_points": len(timeline_tone),
            "timeline_volume_spikes": find_spikes(timeline_vol),
        },
        "google_news": {
            "unique_records": len(news_records),
            "archive_inserted": news["archive_inserted"],
            "excluded": news.get("excluded", 0),
            "excluded_by_term": news.get("excluded_by_term", {}),
            "off_topic": news.get("off_topic", 0),
            "sources": len(sources),
            "top_sources": sources.most_common(15),
            "by_day": dict(sorted(news_by_day.items())),
            "description_quality": {
                "additional_text": description_counts["ADDITIONAL_TEXT"],
                "title_duplicate": description_counts["TITLE_DUPLICATE"],
                "empty": description_counts["EMPTY"],
            },
            "repeated_titles": repeated_titles(news_records),
            "similar_title_candidates": similar_title_groups(news_records),
            "windows": news["windows"],
            "any_window_at_limit": news["any_window_at_limit"],
            "coverage_date_range": [
                min(news_by_day) if news_by_day else None,
                max(news_by_day) if news_by_day else None,
            ],
        },
        "wikipedia": {
            "articles": wiki_totals,
            "total_views": sum(wiki_totals.values()),
        },
        "interpretation_limits": [
            "Отчёт содержит только записи текущего запуска; SQLite используется как архив.",
            "GDELT ArtList — ограниченная выборка публикаций, а не полный перечень материалов за период.",
            "GDELT seendate — время обнаружения материала системой GDELT, не обязательно дата публикации.",
            "Google News RSS может ограничивать выдачу и ранжировать результаты; интервалы не гарантируют полноту.",
            "Описание Google News — краткий фрагмент, а не полный текст статьи.",
            "Повторяющиеся и похожие заголовки требуют проверки ссылок; сходство не доказывает перепечатку.",
            "Число публикаций и просмотры Wikipedia не измеряют объём финансирования, число закрытых проектов или инвестиционные потоки.",
            "Скрипт не делает вывод о подтверждении гипотезы: он предоставляет материал для анализа.",
        ],
    }


def write_digest(path, digest, gdelt, timeline, news, wiki, diagnostics, digest_limit=None):
    limit = DIGEST_LIMIT if digest_limit is None else digest_limit
    lines = [
        f"TREND COLLECTOR {VERSION} — ИССЛЕДОВАТЕЛЬСКАЯ ВЫЖИМКА",
        f"ТЕМА: {digest['topic']}",
        f"GDELT QUERY: {digest['gdelt_query']}",
        f"GOOGLE NEWS QUERY: {digest['google_news_query']}",
        f"ПЕРИОД: {digest['period_days']} дней",
        f"СОБРАНО UTC: {digest['created_utc']}",
        "",
        "== КАЧЕСТВО И ОБЪЁМ СБОРА ==",
        f"GDELT: получено {gdelt['received']}, пригодных {len(gdelt['records'])}",
        f"Google News: уникальных публикаций {len(news['records'])}",
        f"Исключено по exclude_terms: GDELT {digest['gdelt']['excluded']} "
        f"{digest['gdelt']['excluded_by_term'] or ''}; "
        f"Google News {digest['google_news']['excluded']} "
        f"{digest['google_news']['excluded_by_term'] or ''}",
        f"Отсеяно как не по теме (must_have): GDELT {digest['gdelt']['off_topic']}; "
        f"Google News {digest['google_news']['off_topic']} (с повторами по окнам)",
    ]

    dc = digest["google_news"]["description_quality"]
    lines += [
        f"Описания Google News: дополнительный текст {dc['additional_text']}; "
        f"повтор заголовка {dc['title_duplicate']}; пустые {dc['empty']}.",
        f"Google News: хотя бы одно временное окно достигло лимита 100: "
        f"{'ДА' if news['any_window_at_limit'] else 'НЕТ'}",
        "",
        "== GOOGLE NEWS: ПУБЛИКАЦИИ ПО ДНЯМ ==",
    ]
    lines += [
        f"{fmt_day(day)}: {count}"
        for day, count in digest["google_news"]["by_day"].items()
    ] or ["нет данных"]

    lines += ["", "== GOOGLE NEWS: ИСТОЧНИКИ =="]
    lines += [
        f"{name}: {count}"
        for name, count in digest["google_news"]["top_sources"]
    ] or ["нет данных"]

    lines += ["", f"== GOOGLE NEWS: СОДЕРЖАНИЕ (ДО {limit} ЗАПИСЕЙ, ВСЕГО {len(news['records'])}) =="]
    for item in news["records"][:limit]:
        lines.append(
            f"{fmt_day(item['published'])} | {item['source']} | "
            f"[{item['description_status']}] {item['title']}"
        )
        if item["description"]:
            lines.append(f"    ОПИСАНИЕ: {item['description']}")
        lines.append(f"    URL: {item['link']}")

    lines += ["", "== GDELT: ДОМЕНЫ =="]
    lines += [
        f"{name}: {count}"
        for name, count in digest["gdelt"]["top_domains"]
    ] or ["нет данных"]

    lines += ["", "== GDELT: ПОВТОРЯЮЩИЕСЯ ЗАГОЛОВКИ =="]
    for item in digest["gdelt"]["repeated_titles"]:
        lines.append(f"{item['count']} раз: {item['title']} | источники: {', '.join(item['sources'])}")
    if not digest["gdelt"]["repeated_titles"]:
        lines.append("нет точных повторов")

    lines += ["", "== GDELT: ПОХОЖИЕ ЗАГОЛОВКИ (КАНДИДАТЫ ДЛЯ ПРОВЕРКИ) =="]
    for item in digest["gdelt"]["similar_title_candidates"]:
        lines.append(
            f"{item['similarity']}: {item['title_a']} || {item['title_b']}"
        )
    if not digest["gdelt"]["similar_title_candidates"]:
        lines.append("нет кандидатов")

    lines += ["", f"== GDELT: СВЕЖИЕ ЗАГОЛОВКИ (ДО {limit}, ВСЕГО {len(gdelt['records'])}) =="]
    for item in gdelt["records"][:limit]:
        lines.append(
            f"{fmt_day(item['seen'])} | {item['domain']} | {item['title']}"
        )
        lines.append(f"    URL: {item['url']}")

    lines += ["", "== GDELT TIMELINE =="]
    for metric in ("timelinevol", "timelinetone"):
        points = [p for p in timeline if p["metric"] == metric]
        lines.append(f"{metric}: {len(points)} точек")
        for point in points[:400]:
            lines.append(f"  {fmt_day(point['date'])}: {point['value']}")
    if not timeline:
        lines.append("нет данных; см. HTTP-диагностику в JSON")

    if wiki:
        lines += ["", "== WIKIPEDIA PAGEVIEWS =="]
        for title, points in wiki.items():
            total = sum(p["views"] for p in points)
            lines.append(f"{title}: {total} просмотров за полученный ряд")

    lines += ["", "== ОГРАНИЧЕНИЯ И ИНТЕРПРЕТАЦИЯ =="]
    lines.extend(f"- {note}" for note in digest["interpretation_limits"])

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def build_numeric_series(timeline, wiki):
    series = []
    grouped = {}
    for point in timeline:
        key = ("gdelt", point.get("metric", "unknown"))
        grouped.setdefault(key, []).append({"date": point.get("date", ""), "value": point.get("value")})
    for (source_id, metric), observations in grouped.items():
        series.append({"series_id": f"{source_id}_{metric}", "source_id": source_id,
                       "metric": metric, "entity": "search_query", "unit": "source_defined",
                       "observations": observations})
    for article, points in wiki.items():
        series.append({"series_id": f"wikipedia_views_{safe_filename(article)}",
                       "source_id": "wikipedia", "metric": "pageviews", "entity": article,
                       "unit": "views_per_day",
                       "observations": [{"date": p.get("date", ""), "value": p.get("views")} for p in points]})
    return series


def create_reports(topic, query, gnews_query, days, gdelt, timeline,
                   news, wiki, diagnostics, passport=None, run_id=None, opts=None):
    opts = opts or {}
    digest = make_digest(topic, query, gnews_query, days, gdelt, timeline, news, wiki)
    now = utc_now()
    as_of = opts.get("as_of")           # режим «на дату»: date или None
    as_of_cut = opts.get("as_of_cut") or {}
    as_of_text = f"_asof-{as_of.isoformat()}" if as_of else ""
    stem = f"{safe_filename(topic)}{as_of_text}_{(run_id or now.strftime('%Y%m%d_%H%M%S'))}"

    extras_data = opts.get("extra") or {"records": [], "documents": [], "schedule": [], "markets": [], "status": []}
    normalized_records = [
        normalize_article_record(r, "gdelt") for r in gdelt["records"]
    ] + [
        normalize_article_record(r, "google_news") for r in news["records"]
    ] + [
        # источники из реестра (sources) отдают уже нормализованные записи (есть record_id), v20 отдавал сырые
        r if "record_id" in r else normalize_article_record(r, r.get("source_id", "rss"))
        for r in extras_data["records"]
    ]
    numeric_series = build_numeric_series(timeline, wiki)

    print("\nСобытия: группировка публикаций...")
    events = build_events(normalized_records, window_days=opts.get("event_window", 3))
    theme_list = opts.get("themes") or []
    assign_themes(events, theme_list)
    print(f"  публикаций {len(normalized_records)} -> событий {len(events)}")
    manual_docs = load_manual_docs(opts.get("manual_dir"))
    if manual_docs:
        print(f"  ручные материалы: {len(manual_docs)} файл(ов) из {opts.get('manual_dir')}")
    resolve_gnews = opts.get("resolve_gnews", False)
    if not resolve_gnews:
        print("  ссылки Google News не раскрываются: флаг --resolve-gnews не задан")
    ft_started = time.time()
    fulltext_summary, fulltext_log = attach_fulltext(
        events, opts.get("fulltext_top", 40), resolve_gnews=resolve_gnews,
        topic_terms=opts.get("topic_terms"))
    print(f"  получение полного текста заняло {int(time.time() - ft_started)} с")
    if fulltext_summary:
        print("  полный текст: " + ", ".join(f"{k}: {v}" for k, v in sorted(fulltext_summary.items())))
    for line in list(dict.fromkeys(l.split(": ", 1)[-1] for l in fulltext_log))[:5]:
        print("    причина отказа: " + line)

    trusted = trusted_domains(passport)
    if trusted:
        print("Достаточность данных засчитывается только по текстам с доменов: " + ", ".join(trusted))
    elif (passport or {}).get("trusted_domains"):
        print("ВНИМАНИЕ: trusted_domains заданы, но не удалось распознать домены; фильтр доверенных источников не включён.")
    else:
        print("Доменный фильтр достаточности не включён: в паспорте нет распознанных trusted_domains. verification_source остаётся описанием источника проверки.")
    sufficiency = check_required_data(opts.get("required_data") or [], events,
                                      manual_docs + list(extras_data["documents"]), trusted=trusted)
    trend = theme_trends(normalized_records, theme_list, days, end=as_of)
    stop_terms = set()
    for q in opts.get("queries") or []:
        stop_terms.update(re.findall(r"[^\W\d_]{3,}", str(q.get("query", "")).lower()))
    for term in opts.get("topic_terms") or []:
        stop_terms.update(re.findall(r"[^\W\d_]{3,}", str(term).lower()))
    other_terms = other_theme_terms(events, extra_stop=stop_terms)
    if trend:
        print("\nДинамика тем по месяцам:")
        for line in theme_trend_lines(trend):
            print("  " + line)
    for line in other_terms_lines(other_terms):
        print("  " + line)
    if sufficiency:
        print("\nДостаточность данных для ответа на вопрос:")
        for line in sufficiency_lines(sufficiency):
            print("  " + line)

    query_lines = []
    news_stats = {q["label"]: q for q in news.get("per_query", [])}
    gdelt_stats = {q["label"]: q for q in gdelt.get("per_query", [])}
    for q in opts.get("queries") or []:
        n, g = news_stats.get(q["label"], {}), gdelt_stats.get(q["label"], {})
        query_lines.append(
            f"- {q['label']} ({q['lang']}): {q['query']} | Google News: {n.get('unique', 0)} "
            f"(новых {n.get('new_unique', 0)}), GDELT: {g.get('kept', 0)} (новых {g.get('new_unique', 0)})")
    if query_lines:
        print("\nЗапросы:")
        for line in query_lines:
            print("  " + line)

    report = {
        "version": VERSION,
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id or "",
        "passport": passport or {},
        "source_registry": SOURCE_REGISTRY,
        "normalized_records": normalized_records,
        "events": events,
        "fulltext_summary": dict(fulltext_summary),
        "fulltext_log": fulltext_log,
        "data_sufficiency": sufficiency,
        "trusted_domains": trusted,
        "theme_trends": trend,
        "other_theme_terms": other_terms,
        "queries": query_lines,
        "manual_docs": [{k: v for k, v in d.items() if k != "text"} for d in manual_docs],
        "extra_sources": {
            "documents": [{k: v for k, v in d.items() if k != "text"} for d in extras_data["documents"]],
            "schedule": extras_data["schedule"], "markets": extras_data["markets"],
            "status": extras_data["status"],
        },
        "numeric_series": numeric_series,
        "topic": topic,
        "gdelt_query": query,
        "google_news_query": gnews_query,
        "created": now.isoformat(),
        "digest": digest,
        "gdelt_articles": gdelt["records"],
        "gdelt_timeline": timeline,
        "google_news": news["records"],
        "google_news_windows": news["windows"],
        "wikipedia_views": wiki,
        "diagnostics": diagnostics,
    }
    if as_of:
        report["as_of"] = {"date": as_of.isoformat(), "cut": as_of_cut,
                           "fulltext_enabled": bool(opts.get("as_of_fulltext"))}

    json_path = common.REPORT_DIR / f"{stem}.json"
    text_path = common.REPORT_DIR / f"{stem}_digest.txt"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    write_digest(text_path, digest, gdelt, timeline, news, wiki, diagnostics,
                 digest_limit=opts.get("digest_limit"))
    extra = []
    if as_of:
        extra += ["", "== РЕЖИМ НА ДАТУ (as_of) =="] + as_of_header(as_of, as_of_cut, opts.get("as_of_fulltext"))
    if sufficiency:
        extra += ["", "== ДОСТАТОЧНОСТЬ ДАННЫХ =="] + sufficiency_lines(sufficiency)
    if query_lines:
        extra += ["", "== ЗАПРОСЫ =="] + query_lines
    if extras_data["status"]:
        extra += ["", "== ДОПОЛНИТЕЛЬНЫЕ ИСТОЧНИКИ =="] + [f"- {n}: {t}" for n, t in extras_data["status"]]
    if extra:
        with open(text_path, "a", encoding="utf-8") as f:
            f.write("\n".join(extra) + "\n")

    dropped_path = common.REPORT_DIR / f"{stem}_dropped_off_topic.txt"
    dropped = ["ОТСЕЯНО КАК НЕ ПО ТЕМЕ (must_have). Проверь, не ушло ли нужное; при необходимости расширь must_have.",
               "", "== GDELT =="] + gdelt.get("off_topic_titles", []) + \
              ["", "== GOOGLE NEWS (с повторами по окнам) =="] + news.get("off_topic_titles", [])
    with open(dropped_path, "w", encoding="utf-8") as f:
        f.write("\n".join(dropped) + "\n")

    pack_path = common.REPORT_DIR / f"{stem}_ai_pack.txt"
    write_ai_pack(pack_path, passport or {}, events, topic, days,
                  opts.get("pack_events", 80), fulltext_summary,
                  theme_names=[name for name, _ in theme_list], sufficiency=sufficiency,
                  manual_docs=manual_docs, query_lines=query_lines,
                  per_theme=opts.get("per_theme", 12),
                  must_show={i for row in sufficiency for i in row.get("ids", []) if str(i).startswith("E")},
                  extras=extras_data, trend=trend, other_terms=other_terms, trusted=trusted,
                  header_lines=as_of_header(as_of, as_of_cut, opts.get("as_of_fulltext")) if as_of else None)

    print("\nОтчёты созданы:")
    print(f"JSON: {json_path}")
    print(f"ВЫЖИМКА: {text_path}")
    print(f"ПАКЕТ ДЛЯ ИИ (события + промпт): {pack_path}")
    print(f"ОТСЕЯНО ПО ТЕМЕ (для проверки): {dropped_path}")
    print("Отчёт содержит только текущий запуск; старые записи из SQLite не подмешиваются.")
