"""
passport.py: паспорт прогноза: опрос с клавиатуры (interview_forecast_passport) или загрузка из JSON
(load_forecast_passport), сохранение в data/passports (collect_forecast_passport), поисковый запрос из паспорта
(build_passport_query) и список поисковых запросов с языками и редакциями Google News (normalize_search_queries).

Паспорт: обязательные поля (PASSPORT_REQUIRED_FIELDS) и необязательные со значениями по умолчанию
(PASSPORT_OPTIONAL_DEFAULTS). Поля источников (rss_feeds, official_pages, federal_register_queries, launch_library,
prediction_markets, site_searches, bing_news) читает реестр sources, слова (exclude_terms, must_have, themes) читает filters.

Отличие от v20 (на результат не влияет): значения по умолчанию копируются (в v20 один и тот же пустой список попадал
в несколько паспортов за один запуск). Поведение остальное совпадает с v20 (tests/test_passport.py).
"""

import copy
import json

from pathlib import Path

import common
from common import iso_now, safe_filename, utc_now
from sources.google_news import LANG_EDITIONS


def ask_value(prompt, required=False, default=""):
    while True:
        suffix = f" [{default}]" if default else ""
        value = input(f"{prompt}{suffix}: ").strip()
        if not value and default:
            value = default
        if value or not required:
            return value
        print("Это обязательное поле. Укажи значение.")


def ask_list(prompt):
    value = ask_value(prompt + " (через запятую; можно оставить пустым)")
    return [item.strip() for item in value.split(",") if item.strip()]


# Поля, обязательные в паспорте (своём или загруженном из файла).
PASSPORT_REQUIRED_FIELDS = [
    "forecast_question", "resolution_criterion", "deadline",
    "geography", "subject", "verification_source",
]
# Необязательные поля и их значения по умолчанию — чтобы загруженный файл
# не обязан был перечислять вообще все ключи.
PASSPORT_OPTIONAL_DEFAULTS = {
    "search_query": "", "entities": [], "aliases": [], "exclude_terms": [],
    "languages": [], "must_have": [], "themes": {}, "search_queries": [], "required_data": [], "rss_feeds": [], "official_pages": [], "federal_register_queries": [], "launch_library": None, "prediction_markets": [], "site_searches": [], "bing_news": False, "evidence_for": [], "evidence_against": [],
    "desired_data": [], "historical_reference_group": "", "collection_days": 90,
    "trusted_domains": [],
    "research_directions": {"main": [], "additional": [], "background": []},
}


def interview_forecast_passport():
    """Интерактивно создаёт паспорт задачи; пустые необязательные поля допустимы."""
    print("\n" + "=" * 64)
    print("ПАСПОРТ ПРОГНОЗА")
    print("Опиши событие, которое нужно спрогнозировать.")
    print("=" * 64)

    passport = {
        "passport_version": "1.0",
        "created_at": iso_now(),
        "forecast_question": ask_value("1. Что именно прогнозируем?", required=True),
        "resolution_criterion": ask_value("2. Какой конкретный результат будет означать, что событие произошло?", required=True),
        "deadline": ask_value("3. К какой дате должен наступить результат? (ГГГГ-ММ-ДД)", required=True),
        "geography": ask_value("4. География прогноза", required=True),
        "subject": ask_value("5. Объект/организация/рынок, о котором идёт речь", required=True),
        "verification_source": ask_value("6. Где можно будет проверить результат? (официальный источник, реестр, отчёт и т.п.)", required=True),
        "search_query": ask_value("7. Поисковый запрос для источников (английский или другой; если пусто — будет сформирован из объекта и вопроса)"),
        "entities": ask_list("Дополнительные названия и связанные организации"),
        "aliases": ask_list("Синонимы и варианты написания"),
        "exclude_terms": ask_list("Что исключить из поиска"),
        "must_have": ask_list("Обязательные слова темы (в заголовке должно быть хотя бы одно)"),
        "languages": ask_list("Языки поиска"),
        "research_directions": {
            "main": ask_list("Главные направления исследования"),
            "additional": ask_list("Дополнительные направления"),
            "background": ask_list("Фоновый контекст"),
        },
        "evidence_for": ask_list("Какие факторы могут говорить в пользу события"),
        "evidence_against": ask_list("Какие факторы могут говорить против события"),
        "desired_data": ask_list("Какие данные нужны (публикации, официальные документы, статистика, финансовые показатели и т.д.)"),
        "historical_reference_group": ask_value("Историческая группа для оценки базовой частоты (необязательно)"),
        "collection_days": 90,
    }

    print("\nПериод первоначального сбора — 90 дней. Его можно будет изменить параметром --days.")
    print("\nПроверь паспорт:")
    print(f"Вопрос: {passport['forecast_question']}")
    print(f"Критерий события: {passport['resolution_criterion']}")
    print(f"Срок: {passport['deadline']}")
    print(f"География: {passport['geography']}; объект: {passport['subject']}")
    print(f"Проверка результата: {passport['verification_source']}")
    if input("Сохранить этот паспорт и начать сбор? [Д/н]: ").strip().lower() in {"н", "n", "no", "нет"}:
        raise SystemExit("Запуск отменён. Паспорт не сохранён.")
    return passport


def load_forecast_passport(path):
    """Загружает паспорт из JSON-файла вместо интерактивного опроса.
    Отсутствующие обязательные поля — ошибка; отсутствующие необязательные
    заполняются значениями по умолчанию."""
    passport_path = Path(path)
    if not passport_path.exists():
        raise SystemExit(f"Файл паспорта не найден: {passport_path}")

    with open(passport_path, "r", encoding="utf-8") as f:
        try:
            passport = json.load(f)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Паспорт не распознан как JSON ({passport_path}): {exc}")

    if not isinstance(passport, dict):
        raise SystemExit("Паспорт должен быть JSON-объектом.")

    missing = [field for field in PASSPORT_REQUIRED_FIELDS
               if not str(passport.get(field, "")).strip()]
    if missing:
        raise SystemExit(
            "В файле паспорта не хватает обязательных полей: " + ", ".join(missing)
        )

    for field, default in PASSPORT_OPTIONAL_DEFAULTS.items():
        passport.setdefault(field, copy.deepcopy(default))

    for field in ("entities", "aliases", "exclude_terms", "languages", "must_have",
                  "search_queries", "required_data", "rss_feeds", "official_pages",
                  "federal_register_queries", "prediction_markets", "site_searches"):
        value = passport.get(field)
        if value is not None and not isinstance(value, list):
            raise SystemExit(f"Поле паспорта '{field}' должно быть списком, сейчас: {type(value).__name__}.")
    days_value = passport.get("collection_days", 90)
    if not isinstance(days_value, int) or isinstance(days_value, bool) or days_value <= 0:
        raise SystemExit("Поле 'collection_days' должно быть целым числом больше нуля.")

    passport.setdefault("passport_version", "1.0")
    passport.setdefault("created_at", iso_now())

    print(f"Паспорт загружен из файла: {passport_path}")
    print(f"Вопрос: {passport['forecast_question']}")
    print(f"Критерий события: {passport['resolution_criterion']}")
    print(f"Срок: {passport['deadline']}")
    print(f"География: {passport['geography']}; объект: {passport['subject']}")
    print(f"Проверка результата: {passport['verification_source']}")
    return passport


def collect_forecast_passport(from_file=None):
    """Единая точка входа: либо грузит паспорт из файла, либо запускает
    интерактивный опрос. В обоих случаях сохраняет (или пересохраняет)
    паспорт в PASSPORT_DIR, присваивая passport_id и passport_file."""
    if from_file:
        passport = load_forecast_passport(from_file)
    else:
        passport = interview_forecast_passport()

    common.PASSPORT_DIR.mkdir(parents=True, exist_ok=True)
    slug = safe_filename(passport.get("subject") or passport.get("forecast_question") or "passport")
    stamp = utc_now().strftime("%Y%m%d_%H%M%S")
    # При повторном запуске одного JSON сохраняем его идентификатор для объединения прогонов.
    passport.setdefault("passport_id", f"{slug}_{stamp}")
    out_path = common.PASSPORT_DIR / f"passport_{passport['passport_id']}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(passport, f, ensure_ascii=False, indent=2)
    passport["passport_file"] = str(out_path)
    print(f"Паспорт сохранён: {out_path}")
    return passport


def build_passport_query(passport):
    explicit = (passport.get("search_query") or "").strip()
    if explicit:
        return explicit
    terms = []
    for value in [passport.get("subject", ""), *passport.get("entities", []), *passport.get("aliases", [])]:
        value = value.strip()
        if value and value not in terms:
            terms.append(value)
    if not terms:
        terms = [passport.get("forecast_question", "")]
    quoted = [f'"{term}"' if " " in term else term for term in terms if term]
    return " OR ".join(quoted) if len(quoted) > 1 else (quoted[0] if quoted else passport["forecast_question"])


def normalize_search_queries(passport, default_query):
    """search_queries из паспорта: список строк или словарей
    {"query", "lang", "label", "edition": {"hl","gl","ceid"}, "gdelt": true/false,
     "gdelt_sourcelang": "russian"}. Если поля нет, используется один основной запрос."""
    items = []
    for raw in passport.get("search_queries") or []:
        if isinstance(raw, str):
            raw = {"query": raw}
        if not isinstance(raw, dict) or not str(raw.get("query") or "").strip():
            continue
        lang = str(raw.get("lang") or "en").lower()
        edition = raw.get("edition")
        if isinstance(edition, dict) and edition.get("hl"):
            edition = (edition.get("hl"), edition.get("gl", "US"), edition.get("ceid", "US:en"))
        else:
            edition = LANG_EDITIONS.get(lang)
        items.append({
            "query": raw["query"].strip(),
            "lang": lang,
            "label": str(raw.get("label") or raw["query"])[:60],
            "edition": edition,
            "gdelt": bool(raw.get("gdelt", True)),
            "gdelt_sourcelang": str(raw.get("gdelt_sourcelang") or "").strip(),
        })
    if not items:
        items = [{"query": default_query, "lang": "en", "label": "основной",
                  "edition": LANG_EDITIONS["en"], "gdelt": True, "gdelt_sourcelang": ""}]
    return items
