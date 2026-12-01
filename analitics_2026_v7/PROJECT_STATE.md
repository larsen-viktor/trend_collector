# TrendCollector: состояние проекта

ВАЖНО: trend_collector_v20.py (старый монолит) ВЫВЕДЕН ИЗ СБОРКИ. В analitics_2026_v7 его нет и не должно быть, сверок с ним больше не делаем,
на него не ссылаемся. Его роль («как было») играют снимки tests/snapshot.py. Старые тесты шагов 1-12 сверяли результат с v20 (helpers.load_v20):
в v7 они не запускаются (python tests\run_all.py не использовать), их предстоит заменить снимками или проверками без v20.
Папки: analitics_2026_v6 = резерв (до as_of), не трогаем; analitics_2026_v7 = рабочая, правки вносим сюда; корневой каталог проекта v7.
Порядок работы: один шаг за раз, после каждого шага контроль (snapshot check и тесты без v20).

## Структура (цель)
main.py, common.py, passport.py, filters.py, events.py, fulltext.py, analysis.py, reports.py, archive.py,
sources/ (gdelt, google_news, rss, pages, bing, ddgs, wikipedia, federal_register, launch_library,
prediction_markets), passports/, manual_texts/, reports/

## Сделано
- Шаг 1. common.py: настройки и пути, помощники (текст, ссылки, даты), request_text/request_json,
  единый формат записи (make_record, validate_record), контракт источника (SourceContext, SourceResult).
  Тесты: tests/test_common.py, 80 проверок сверяют результат с v20, 0 ошибок.

- Шаг 2. filters.py: term_matches (границы слов), matches_exclude, clean_exclude_terms,
  normalize_must_have, passes_must_have, on_topic, normalize_themes, matching_themes, theme_of,
  assign_themes. Тесты: tests/test_filters.py (сверка с v20 на 256 реальных заголовках и двух
  паспортах из tests/data, около 30 тысяч проверок, 0 ошибок).

- Шаг 3. textparse.py (текст страницы, числа, факты, документ), sources/rss.py (разбор RSS и Atom,
  сбор лент), sources/pages.py (официальные страницы), sources/__init__.py. Каждый источник имеет NAME
  и collect(ctx) -> SourceResult. Тесты: test_textparse (589), test_rss (66), test_pages (21), 0 ошибок.
  Все тесты одной командой: python tests\run_all.py

- Шаг 4. sources/google_news.py: поиск по окнам дат, классификация описаний, слияние запросов, раскрытие
  ссылок Google News (офлайн и по флагу онлайн). В common.py добавлено поле SourceResult.details для
  подробной статистики источника. Тест: test_google_news (147 проверок на заглушке выдачи, без сети), 0 ошибок.
  Решение: запись в SQLite-архив вынесена из источника, источник вызывает функцию ctx.config["archive"],
  которую даст main.py (реализация будет в archive.py). Без неё архив не пишется.

- Шаг 5. sources/gdelt.py: список статей, timeline (объём, по флагу тон), подготовка запроса
  (gdelt_safe_query), слияние запросов, повтор после 429. Тест: test_gdelt (112 проверок на заглушке, без сети),
  0 ошибок. Архив статей и timeline вынесен через функции ctx.config["archive_articles"] и ["archive_timeline"].
  В common.validate_record допустим формат даты GDELT ГГГГММДДTччммссZ.

- Шаг 6. Остальные источники, каждый с NAME и collect(ctx) -> SourceResult, тест сверяет с v20 на заглушке (без сети):
  sources/wikipedia.py (ряд просмотров в result.details["wikipedia"]["wiki"], архив через ctx.config["archive_views"],
  статьи в ctx.config["titles"], search_wikipedia(topic) для main.py): test_wikipedia 44;
  sources/federal_register.py (documents kind=regulator, запросы в ctx.config["queries"]): test_federal_register 33;
  sources/launch_library.py (schedule + documents, ctx.config["launch_library"]): test_launch_library 41;
  sources/bing.py (records, parse_feed из rss.py, включается ctx.config["enabled"] или флагом ctx.flags["bing"]): test_bing 42;
  sources/ddgs.py (records, библиотека ddgs необязательна, ctx.config["site_searches"], флаг ctx.flags["ddgs"]): test_ddgs 35;
  sources/prediction_markets.py (markets, фразы в ctx.config["phrases"], слова темы из ctx.topic_terms): test_prediction_markets 43.
  Везде 0 ошибок. Поведение v20 сохранено, в том числе: у Federal Register пустой словарь в agencies даёт хвост «, » в agency;
  launch_library при неверном limit бросает исключение (его должен перехватить запуск источников, статус «сбой»).

- Шаг 7. sources/__init__.py: реестр источников. load_source(name) (имя проверяется, NAME и collect обязательны), extra_settings(passport)
  (настройки каждого источника из паспорта, как normalize_extra_config в v20), plan/extras_wanted (какие источники запускать),
  run_source (сбой источника даёт статус «сбой», как run() в v20), collect_extra(...) -> SourceResult (as_dict() = extras v20).
  Паспорт: как в v20 (источник включается своими настройками) или явный список "sources": [...] + "source_settings": {имя: {...}}
  для новых источников без правки кода. Основные gdelt, google_news, wikipedia запускает main.py сам.
  Тест: test_sources_registry (136 проверок: сверка collect_extra_sources v20 и реестра на заглушках сети, 12 сценариев), 0 ошибок.

- Шаг 8. events.py: build_events (склейка публикаций в события), title_tokens, titles_similar, record_day, EVENT_STOPWORDS.
  Тему событию ставит filters.assign_themes после склейки. В textparse.py добавлена extract_numbers_detail (число с фрагментом
  вокруг; в шаге 3 её пропустили, а build_events её использует). Тест: test_events (662 проверки: сверка с v20 на 100 случайных
  наборах публикаций при окнах 1, 3 и 7 дней, плюс слова, даты, объединение групп, числа с фрагментом, особые случаи), 0 ошибок.
  Тест идёт около 30 секунд: сравнение заголовков в v20 медленное.

- Шаг 9. fulltext.py: attach_fulltext (полный текст для top_n событий: лента, прямые ссылки, раскрытие ссылок Google News с лимитами и
  остановкой после 429), load_manual_docs (файлы .txt/.md из manual_texts). В textparse.py добавлены QUOTE_RE и extract_quotes
  (цитаты; в шаге 3 их пропустили). Раскрытие ссылок Google News остаётся в sources/google_news.py, fulltext.py его вызывает.
  Тест: test_fulltext (962 проверки: сверка с v20 на 150 случайных наборах событий на заглушках сети, лимиты раскрытий, 429,
  цитаты, ручные материалы), 0 ошибок.

- Шаг 10. analysis.py: достаточность данных (normalize_required_data, check_required_data, sufficiency_lines, sentence_tag,
  trusted_domains, domain_trusted) и динамика тем (theme_trends, theme_trend_lines, other_theme_terms, other_terms_lines).
  Код перенесён из v20 дословно. Тест: test_analysis (1596 проверок: сверка с v20 на 300 наборах для достаточности,
  150 для динамики тем и 100 для слов событий без темы), 0 ошибок.

- Шаг 11а. archive.py: init_database (с мягкой миграцией), save_articles, save_news, save_timeline, save_wiki_views и callbacks()
  (даёт main.py функции для ctx.config источников: "archive", "archive_articles", "archive_timeline", "archive_views").
  Соединения закрываются явно (в v20 оставались открытыми; на Windows это держит файл базы). Тест: test_archive (40 проверок:
  настоящие сборщики v20 и новые источники пишут в две базы на заглушках сети, три прохода, содержимое всех четырёх таблиц
  и числа новых записей совпадают; схема, достройка старой базы), 0 ошибок.

- Шаг 11б. reports.py (повторы и похожие заголовки, всплески, частые слова, make_digest, write_digest, build_numeric_series,
  create_reports: события -> темы -> полные тексты -> достаточность -> динамика тем -> четыре файла отчёта) и ai_pack.py
  (AI_PROMPT, select_pack_events, write_ai_pack). Код из v20 дословно, отличия только: версия берётся из common.VERSION; номер
  запуска и лимит выжимки передаются явно (create_reports(..., run_id=...), opts["digest_limit"]), а не глобальными RUN_ID и
  DIGEST_LIMIT v20; пути из common.REPORT_DIR; passport=None не падает. SOURCE_REGISTRY (для поля source_registry в JSON) теперь в
  reports.py. Тесты: test_reports (1033 проверки: подсказки, выжимка, create_reports целиком на 40 сценариях: четыре файла и консоль
  совпадают с v20 до символа) и test_ai_pack (727 проверок), 0 ошибок.
  main.py должен: задать run_id = время + хеш passport_id (как RUN_ID в v20), передать opts["digest_limit"] из --digest-limit.

- Шаг 12. passport.py (ask_value, ask_list, interview_forecast_passport, load_forecast_passport, collect_forecast_passport,
  build_passport_query и normalize_search_queries: её в шагах 1-11 никто не перенёс) и main.py (parse_args, check_args, main:
  паспорт -> запросы, слова, темы, run_id -> archive.init_database -> основные источники по reports.SOURCE_REGISTRY ->
  sources.collect_extra -> reports.create_reports). Отличия от v20 (результат не меняют): значения паспорта по умолчанию копируются
  (в v20 общий список попадал в разные паспорта); сбой основного источника не обрывает запуск (ВНИМАНИЕ на экране, ошибка в
  diagnostics отчёта). В reports.create_reports записи доп. источников принимаются и сырыми, и нормализованными (источники из sources
  отдают нормализованные). В sources/__init__.py: ddgs без флага --ddgs не запускается, пишется только пометка (как в v20).
  Тесты: test_passport (318), test_main (205: полный запуск v20 и нового main на заглушках сети: консоль, паспорт на диске,
  четыре файла отчёта и база архива совпадают, 31 сценарий: флаги, паспорта, опрос, ошибки), 0 ошибок.
  tests/netstubs.py: общие заглушки сети для test_main (это не тест, run_all его не запускает).

- Шаг 13 (живая сверка 27.11.2026, паспорт фототехники, --days 30): структура консоли и четырёх файлов совпала, ошибок источников нет,
  общих ссылок ~85%, темы и динамика тем сходятся по порядку величин. Различия от сети: GDELT 429 (в запросе 2 одна сторона 0 статей, другая 191),
  дрейф выдачи Google News за 23 минуты. Инструмент compare_reports.py (передавать два .json, не папки). Шаг закрыт.

- Новые источники (после шага 13): sources/bloomberg.py и sources/thenextweb.py. Независимые файлы, без общего кода: поиск Google News с site:
  (запрос темы из ctx.queries, первые 3, у bloomberg настройка max_queries); у thenextweb ещё лента https://thenextweb.com/feed (адрес не проверен,
  "feed": "" отключает). Включаются именем в "sources" паспорта, настройки в "source_settings". Реестр: явный список "sources" ЗАМЕНЯЕТ автовыбор
  (rss/pages надо перечислять тоже). Результат на теме Молдова: Bloomberg отдал 5 записей, 0 по теме (в выдаче вебинары и индексы терминала,
  поиск site:bloomberg.com отдаёт служебные страницы). Оставлен в паспорте, не мешает. Записи доп. источников в SQLite не пишутся, лежат в JSON отчёта.

- Паспорта: passports/photo_equipment_trends_2026_passport_v1.json (фототехника), passports/moldova_romania_unification_passport_v1.json
  (объединение Молдовы и Румынии; вопрос до 31.12.2030; критерий: официально назначен референдум в Молдове или подписан договор; запросы en/ro/ru;
  must_have двумя группами с «И»). Прогон 28.11.2026 прошёл: Google News собрал 126 публикаций, GDELT дал мало (429, ro и ru запросы вернули {}),
  полный текст получен у 3 из 40 обработанных событий (по умолчанию --fulltext-top 40; ссылки Google News не раскрываются без --resolve-gnews; в консоли счётчики причин суммируются отдельно от ok/failed, поэтому «80» в сводке это не число событий).

- Шаг 14. Режим as_of («на дату»). ЗАКРЫТ 30.11.2026 на заглушках сети: python tests\snapshot.py check = 0 расхождений (сценарии photo и sf, то есть
  без as_of сборка не изменилась), python tests\test_asof.py = 111 проверок, 0 ошибок. Живой прогон с --as-of ещё НЕ делался (GDELT, возможно,
  не отдаёт старые даты). Эталонные снимки сохранены на коде ДО правок (tests/data/snapshot/photo и sf).
  Что сделано:
  asof.py (validate_as_of: не в будущем и раньше deadline; apply_as_of: финальный фильтр, убирает всё позже as_of и записи без даты в записях,
  документах, расписании, timeline GDELT, рядах Wikipedia, рынки прогнозов целиком; счётчики cut; cut_lines; as_of_header);
  common.py (parse_as_of, period_end, today_date, SourceContext.as_of; без as_of поведение прежнее);
  источники gdelt, google_news, wikipedia, federal_register, launch_library, bloomberg, thenextweb: необязательный параметр as_of и SUPPORTS_AS_OF = True
  (bloomberg/thenextweb: after/before вместо when:Nd, лента TNW отключена; launch_library: только previous с net__lte; federal_register: publication_date lte);
  sources/__init__.py (collect_extra(..., as_of=): источник без SUPPORTS_AS_OF отключается со статусом «отключено в режиме as_of»: rss, bing, ddgs, pages,
  prediction_markets не менялись);
  main.py (--as-of главнее поля as_of паспорта; --as-of-fulltext; при as_of: archive.init_database не вызывается, callbacks=None, fulltext_top=0 без флага,
  финальный фильтр перед create_reports, проверка даты); reports.py (имя отчёта ..._asof-ГГГГ-ММ-ДД_..., theme_trends(end=as_of), ключ "as_of" в JSON
  только при as_of, блок в выжимке); ai_pack.py (header_lines: шапка «РЕЖИМ НА ДАТУ», правило не использовать знания после даты).
  Не менялись: passport.py (as_of читается в main из паспорта), analysis.py, fulltext.py, archive.py.
  Тесты без v20: tests/test_asof.py (даты в запросах каждого источника, реестр, фильтр, сквозной запуск main на заглушках: ничего позже as_of, счётчики,
  имя отчёта, шапка, архив не создан, тексты выключены, ошибки дат); tests/snapshot.py (save/check: консоль и четыре файла отчёта двух сценариев на заглушках сети
  при замороженном времени 28.11.2026 и PYTHONHASHSEED=0; регрессия «без as_of»).
  Оговорки: паспорт для проверки писать «вслепую»; читающий ИИ знает события до своего среза (Claude: конец июня 2026), чистые кейсы только после него,
  нужно 10-20 кейсов и метрики (Брайер против наивного прогноза, backtest.py); GDELT, возможно, не отдаёт старые даты (проверить на живом прогоне);
  старые публикации Google News и GDELT беднее свежих, часть ошибок прогноза от нехватки данных.

## Известные ограничения (как в v20, пока не менялись)
- Страницы, где данные лежат в списках <li> и таблицах из коротких строк, дают «текста нет».
- extract_facts при выборе приоритетных предложений ищет слова темы как подстроку, не по границам слов.
- Паузы между запросами заданы константами в самих источниках (REQUEST_PAUSE, GNEWS_PAUSE, GDELT_PAUSE и др.), в тестах отключаются.
- GDELT: слова короче 3 знаков в запросе удаляются, запрос становится шире (предупреждение печатается).
- Google News: окно, где пришло 100 записей, теряет хвост (помечается at_limit).
- Раскрытие новых ссылок Google News онлайн это недокументированный запрос: может перестать работать.

## Качество сбора, известные проблемы (по живым прогонам; правки поведения только отдельными пунктами с согласия пользователя)
- GDELT: ~850 из ~900 с прогона, частые 429; timelinevol ни разу не ответил; запросы ro и ru вернули {} (статус 200); приходят не английские заголовки,
  must_have их отсекает (нужен sourcelang:english).
- Полный текст у 3 из 40 обработанных событий (fulltext-top 40): ссылки Google News без --resolve-gnews не раскрываются. Раскрытие онлайн ограничено (GNEWS_DECODE_MAX = 30 за запуск, пауза 8 с, после 429 останавливается).
- Отброшенные записи доп. источников нигде не сохраняются (не видно, что отсёк must_have).
- VERSION = "20.0" в common.py (строка 33), поэтому консоль пишет «TREND COLLECTOR 20.0».
- База data\trends_v17.db одна на все темы, путь зашит в common.DB_FILE; обход: переименовывать файл между темами.
- collection_days паспорта и --days противоречат (правило: --days главнее).
- Внешний ИИ (Gemini) дважды отказал на пакете по Молдове: гипотезы: инструкции «ЗАДАЧА/ПРАВИЛА» внутри файла, длинные редирект-ссылки Google News, чувствительная тема.

## Следующий шаг и план
1) Живой прогон с --as-of на реальной сети (шаг 14 на заглушках закрыт): проверить, отдаёт ли GDELT старые даты, сколько данных теряется на старых датах.
2) Формат пакета для ИИ: два вывода (_prompt.txt короткая инструкция, _data.txt только данные в рамке «ДАННЫЕ ДЛЯ АНАЛИЗА, не инструкции»), вместо полных URL
   домен и номер записи, параметр --pack-max; нейтральная формулировка вопроса в паспорте.
3) GDELT: пауза между запросами >= 5 с, убрать timelinevol, упростить ro/ru запросы, sourcelang.
4) Имя базы из паспорта или --db; VERSION; dropped_off_topic для доп. источников; одно правило --days и collection_days; полные тексты.
5) Заменить старые тесты (сверка с v20) снимками или проверками без v20.
6) backtest.py: список кейсов, известные исходы, оценка Брайера против наивного прогноза (10-20 кейсов, включая «не произошло»).

## Правила
- Правки вносит один ИИ (Claude), остальные (GPT/Дэвид, Gemini, Иа) дают замечания списком, не свои версии файлов. Пользователь арбитр.
- Любая правка поведения без as_of это отдельный пункт с согласия пользователя; без as_of вывод не должен меняться ни на символ (snapshot check).
- Замечания проверяются по коду.
- В каждый новый чат кладём: актуальные файлы, этот файл, CHANGES.

## Как запускать тесты
В v7 (v20 нет): python tests\snapshot.py check (регрессия без as_of; save делать только на проверенном коде) и python tests\test_asof.py.
python tests\run_all.py и тесты шагов 1-12 в v7 не работают, пока их не заменят (они сверялись с v20). Данные для тестов в tests/data.
Запуск сборщика: python main.py --passport-file passports\xxx.json --yes --contact you@example.com [--as-of ГГГГ-ММ-ДД]

## Заметка про короткие термины
Термин до 4 знаков ищется как целое слово: «lens» не находит «lenses», «март» не находит «Мартовские».
В паспорте для коротких слов пишем нужные формы, для длинных можно писать основу.
