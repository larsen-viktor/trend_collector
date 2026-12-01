"""
main.py: запуск сборщика: аргументы командной строки, паспорт, основные источники (GDELT, Google News, Wikipedia),
дополнительные источники из паспорта (реестр sources), архив и отчёты.

Порядок: проверка аргументов -> паспорт (файл или опрос) -> запросы, слова, темы, период, номер запуска -> база ->
основные источники по порядку reports.SOURCE_REGISTRY -> дополнительные источники (sources.collect_extra) ->
reports.create_reports (события, полные тексты, достаточность данных, четыре файла отчёта).

Запуск: python main.py --passport-file passports/xxx.json --days 90 --yes --contact you@example.com
(без --passport-file паспорт спрашивается с клавиатуры). Основные ключи: --skip-gdelt, --skip-gnews, --wiki НАЗВАНИЯ,
--tone, --bing, --ddgs, --no-extra, --resolve-gnews, --fulltext-top N, --manual-dir ПАПКА; полный список: --help.

Отличие от v20: сбой основного источника (исключение внутри него) не обрывает запуск: на экран выводится «ВНИМАНИЕ»,
ошибка записывается в diagnostics отчёта (ключ источника, поле error), остальные источники работают. Остальное как в v20.
Поведение совпадает с v20 (tests/test_main.py сверяет весь запуск на заглушках сети).
"""

import argparse
import hashlib
import time

import archive
import common
import sources
from analysis import normalize_required_data
from asof import apply_as_of, cut_lines, validate_as_of
from common import VERSION, SourceContext, parse_as_of, set_wiki_user_agent, today_date, utc_now
from filters import clean_exclude_terms, normalize_must_have, normalize_themes
from passport import build_passport_query, collect_forecast_passport, normalize_search_queries
from reports import SOURCE_REGISTRY, create_reports
from sources.wikipedia import search_wikipedia


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=f"Trend Collector {VERSION}: сбор открытых данных для вероятностного прогнозирования"
    )
    parser.add_argument("--days", type=int, default=None, help="Период сбора в днях; по умолчанию 90")
    parser.add_argument("--max-records", type=int, default=250, help="Максимум статей GDELT (не более 250)")
    parser.add_argument("--wiki", nargs="*", help="Названия статей Wikipedia для Pageviews")
    parser.add_argument("--yes", action="store_true", help="Автоматически взять первые 3 статьи Wikipedia")
    parser.add_argument("--skip-gnews", action="store_true")
    parser.add_argument("--skip-gdelt", action="store_true")
    parser.add_argument("--tone", action="store_true", help="Дополнительно запросить GDELT timelinetone")
    parser.add_argument("--contact", default="", help="Контакт в User-Agent для Wikimedia")
    parser.add_argument("--digest-limit", type=int, default=80,
                        help="Сколько записей каждого источника выводить в текстовую выжимку (по умолчанию 80)")
    parser.add_argument("--per-theme", type=int, default=12,
                        help="Сколько событий на тему показывать в пакете для ИИ (по умолчанию 12)")
    parser.add_argument("--gnews-window-days", type=int, default=7,
                        help="Длина окна Google News в днях (по умолчанию 7; 14 вдвое быстрее, но при 100+ записях в окне часть теряется)")
    parser.add_argument("--no-extra", action="store_true",
                        help="Не запускать дополнительные источники (RSS, Federal Register, Launch Library, рынки прогнозов, страницы)")
    parser.add_argument("--bing", action="store_true",
                        help="Включить Bing News RSS (по умолчанию выключен: сначала проверь, что в ссылках есть адрес статьи)")
    parser.add_argument("--ddgs", action="store_true",
                        help="Включить поиск ddgs по site_searches из паспорта (нужна библиотека ddgs)")
    parser.add_argument("--manual-dir", default=None,
                        help="Папка с файлами .txt/.md, добавленными вручную (по умолчанию manual_texts рядом со скриптом, если она есть)")
    parser.add_argument("--fulltext-top", type=int, default=40,
                        help="Для скольких крупнейших событий пытаться получить полный текст (0 = не получать)")
    parser.add_argument("--resolve-gnews", action="store_true",
                        help="Пытаться раскрывать ссылки Google News служебным запросом (не документирован, может не работать)")
    parser.add_argument("--pack-events", type=int, default=80,
                        help="Сколько событий включать в пакет для ИИ (по умолчанию 80)")
    parser.add_argument("--event-window", type=int, default=3,
                        help="Окно в днях для склейки публикаций в событие (по умолчанию 3)")
    parser.add_argument("--as-of", default=None, metavar="ГГГГ-ММ-ДД",
                        help="Режим «на дату»: собрать данные так, будто сегодня эта дата (главнее поля as_of паспорта); "
                             "всё позже отсекается, архив не пишется, полные тексты выключены")
    parser.add_argument("--as-of-fulltext", action="store_true",
                        help="В режиме --as-of всё же получать полные тексты (статьи могли быть изменены позже; пометка в отчёте)")
    parser.add_argument("--passport-file", default=None,
                        help="Путь к готовому JSON-паспорту (пропускает интерактивный опрос)")
    return parser.parse_args(argv)


def check_args(args):
    if args.days is not None and args.days < 1:
        raise SystemExit("--days должен быть не меньше 1")
    if args.max_records < 1:
        raise SystemExit("--max-records должен быть не меньше 1")
    if args.digest_limit < 1:
        raise SystemExit("--digest-limit должен быть не меньше 1")
    if args.per_theme < 1 or args.gnews_window_days < 1:
        raise SystemExit("--per-theme и --gnews-window-days должны быть не меньше 1")
    if args.fulltext_top < 0 or args.pack_events < 1 or args.event_window < 0:
        raise SystemExit("--fulltext-top >= 0, --pack-events >= 1, --event-window >= 0")
    if args.as_of is not None:
        try:
            if parse_as_of(args.as_of) is None:
                raise ValueError
        except ValueError:
            raise SystemExit("--as-of: нужна дата в виде ГГГГ-ММ-ДД")


def run_core_source(source_id, ctx):
    """Запускает основной источник. Сбой не обрывает запуск: предупреждение на экране и ошибка в diagnostics."""
    try:
        return sources.load_source(source_id).collect(ctx), None
    except Exception as exc:
        print(f"\nВНИМАНИЕ: источник {source_id} завершился сбоем: {type(exc).__name__}: {exc}")
        return None, f"{type(exc).__name__}: {exc}"


def main(argv=None):
    args = parse_args(argv)
    check_args(args)
    started = time.time()

    passport = collect_forecast_passport(from_file=args.passport_file)
    topic = passport["subject"] or passport["forecast_question"]
    query = build_passport_query(passport)
    queries = normalize_search_queries(passport, query)
    if passport.get("search_queries"):
        query = queries[0]["query"]
    gnews_query = query
    required_data = normalize_required_data(passport.get("required_data"))
    manual_default = common.BASE_DIR / "manual_texts"
    manual_dir = args.manual_dir or (str(manual_default) if manual_default.is_dir() else None)
    exclude_terms = clean_exclude_terms(passport.get("exclude_terms"))
    must_have = normalize_must_have(passport.get("must_have"))
    themes = normalize_themes(passport.get("themes"))
    days = args.days if args.days is not None else int(passport.get("collection_days", 90))
    as_of = None
    raw_as_of = args.as_of if args.as_of is not None else passport.get("as_of")
    if raw_as_of not in (None, ""):
        try:
            as_of = parse_as_of(raw_as_of)
            validate_as_of(as_of, passport.get("deadline"), today_date())
        except ValueError as exc:
            raise SystemExit(f"as_of: {exc}")
    run_id = utc_now().strftime("%Y%m%dT%H%M%SZ") + "_" + hashlib.sha1(passport["passport_id"].encode()).hexdigest()[:8]

    if args.contact:
        set_wiki_user_agent(args.contact)
    else:
        print("ВНИМАНИЕ: не указан --contact. Wikimedia рекомендует контакт в User-Agent.")

    if as_of:
        # режим «на дату»: архив SQLite не пишется, прогоны на дату не смешиваются с живыми
        callbacks = {"archive": None, "archive_articles": None, "archive_timeline": None, "archive_views": None}
    else:
        archive.init_database()
        callbacks = archive.callbacks()
    print("\n" + "=" * 58)
    print(f" TREND COLLECTOR {VERSION} — STAGE 1")
    print("=" * 58)
    print(f"Run ID: {run_id}")
    print(f"Тема: {topic}")
    print(f"Поисковых запросов: {len(queries)}")
    for q in queries:
        print(f"  - {q['label']} ({q['lang']}): {q['query']}")
    print(f"Пунктов проверки достаточности данных: {len(required_data)}")
    print(f"Исключаемые термины: {exclude_terms or 'нет'}")
    print(f"Обязательные слова (группы, И между группами): {must_have or 'нет'}")
    print(f"Темы для группировки: {[name for name, _ in themes] or 'нет'}")
    print(f"Период: {days} дней ({'из --days' if args.days is not None else 'из collection_days паспорта'})")
    print("Реестр источников:", ", ".join(SOURCE_REGISTRY))
    if as_of:
        print(f"Режим «на дату»: as_of {as_of.isoformat()}; всё позже отсекается, архив не пишется, "
              f"полные тексты {'включены (флаг --as-of-fulltext)' if args.as_of_fulltext else 'выключены'}")

    diagnostics = {}
    gdelt = {"records": [], "received": 0, "archive_inserted": 0, "diagnostic": None}
    timeline = []
    news = {"records": [], "diagnostics": [], "windows": [], "archive_inserted": 0,
            "description_counts": {}, "any_window_at_limit": False}
    wiki = {}

    wiki_titles = args.wiki
    if wiki_titles is None:
        candidates = search_wikipedia(topic)
        print("\nКандидаты Wikipedia:")
        for i, title in enumerate(candidates, 1):
            print(f"  {i}. {title}")
        if args.yes and candidates:
            wiki_titles = candidates[:3]
            print("Для Pageviews выбраны первые 3 кандидата; проверь их соответствие теме.")
        else:
            wiki_titles = []
            print("Pageviews пропущены. Для сбора укажи --wiki или --yes.")

    source_enabled = {"gdelt": not args.skip_gdelt,
                      "google_news": not args.skip_gnews,
                      "wikipedia": bool(wiki_titles)}
    source_config = {
        "gdelt": {"topic": topic, "max_records": args.max_records, "tone": args.tone,
                  "archive_articles": callbacks["archive_articles"], "archive_timeline": callbacks["archive_timeline"]},
        "google_news": {"topic": topic, "interval_days": args.gnews_window_days, "archive": callbacks["archive"]},
        "wikipedia": {"topic": topic, "titles": wiki_titles, "archive_views": callbacks["archive_views"]},
    }

    for source_id, config in SOURCE_REGISTRY.items():
        if not source_enabled.get(source_id, config["enabled_by_default"]):
            print(f"\n{source_id}: пропущен.")
            continue
        ctx = SourceContext(days=days, queries=queries, exclude_terms=exclude_terms, must_have=must_have,
                            config=source_config[source_id], as_of=as_of)
        stage_started = time.time()
        result, error = run_core_source(source_id, ctx)
        print(f"\n[{source_id}] этап занял {int(time.time() - stage_started)} с")
        if error:
            diagnostics[source_id] = {"error": error}
            continue
        details = result.details
        if source_id == "gdelt" and "gdelt" in details:
            gdelt, timeline = details["gdelt"]["gdelt"], details["gdelt"]["timeline"]
            diagnostics.update(details["gdelt"].get("diagnostics", {}))
        elif source_id == "google_news" and "google_news" in details:
            news = details["google_news"]
            diagnostics["google_news"] = news["diagnostics"]
        elif source_id == "wikipedia" and "wikipedia" in details:
            wiki = details["wikipedia"]["wiki"]
            diagnostics["wikipedia"] = details["wikipedia"]["diagnostics"]

    pages_ok = sources.extra_settings(passport)["pages"]["pages"]
    if passport.get("official_pages") and not pages_ok:
        print("ВНИМАНИЕ: official_pages в паспорте заданы, но ни один адрес не принят "
              "(нужна строка с http или словарь {\"url\": ..., \"label\": ...}).")
    topic_terms = must_have[0] if must_have else []
    extras = {"records": [], "documents": [], "schedule": [], "markets": [], "status": []}
    flags = {"bing": args.bing, "ddgs": args.ddgs}
    if sources.extras_wanted(passport, flags) and not args.no_extra:
        print("\n[дополнительные источники]")
        stage_started = time.time()
        extras = sources.collect_extra(passport, queries, days, exclude_terms, must_have, topic_terms,
                                       flags=flags, as_of=as_of).as_dict()
        print(f"\n[дополнительные источники] этап занял {int(time.time() - stage_started)} с")
        for name, text in extras["status"]:
            print(f"  {name}: {text}")

    as_of_cut = {}
    if as_of:
        gdelt, timeline, news, wiki, extras, as_of_cut = apply_as_of(as_of, gdelt, timeline, news, wiki, extras)
        print()
        for line in cut_lines(as_of, as_of_cut):
            print(line)

    create_reports(topic, query, gnews_query, days, gdelt, timeline, news, wiki,
                   diagnostics, passport=passport, run_id=run_id,
                   opts={"fulltext_top": 0 if as_of and not args.as_of_fulltext else args.fulltext_top,
                         "as_of": as_of, "as_of_cut": as_of_cut, "as_of_fulltext": bool(as_of and args.as_of_fulltext), "resolve_gnews": args.resolve_gnews,
                         "pack_events": args.pack_events, "event_window": args.event_window,
                         "themes": themes, "queries": queries, "required_data": required_data, "per_theme": args.per_theme,
                         "manual_dir": manual_dir, "extra": extras, "topic_terms": topic_terms,
                         "digest_limit": args.digest_limit})
    elapsed = int(time.time() - started)
    print(f"\nСбор завершён. Заняло {elapsed // 60} мин {elapsed % 60} с.")


if __name__ == "__main__":
    main()
