"""
common.py: общее для всех частей сборщика (папка TrendCollector).

Что здесь есть
1. Настройки и пути (BASE_DIR, DATA_DIR, REPORT_DIR, PASSPORT_DIR, DB_FILE), версия и User-Agent.
2. Мелкие помощники: время, чистка текста и ссылок, нормализация заголовков, разбор дат.
3. Сетевые запросы request_text и request_json (повторы только на 429 и 5xx, кодировка из заголовка,
   лимит чтения 5 МБ).
4. ЕДИНЫЙ ФОРМАТ ЗАПИСИ, который возвращает любой источник (см. раздел «Формат записи»).
5. Контракт источника: SourceContext (что источник получает) и SourceResult (что он возвращает).

Поведение функций из пунктов 2-4 совпадает с v20 (trend_collector_v20.py); это проверяют тесты
tests/test_common.py, которые сравнивают результаты с v20 на одних и тех же входных данных.
"""

import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


# ---------------- НАСТРОЙКИ ----------------

VERSION = "20.0"
SCHEMA_VERSION = "1.0"

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORT_DIR = BASE_DIR / "reports"
PASSPORT_DIR = DATA_DIR / "passports"
DB_FILE = DATA_DIR / "trends_v17.db"  # имя сохранено ради совместимости с существующим архивом

USER_AGENT = f"TrendCollector/{VERSION}"
ARTICLE_UA = f"Mozilla/5.0 (compatible; TrendCollector/{VERSION}; research use)"
WIKI_USER_AGENT = USER_AGENT        # main.py меняет через set_wiki_user_agent(contact)
MAX_READ_BYTES = 5 * 1024 * 1024

TRACKING_PARAMS = {"fbclid", "gclid", "ref", "ref_src", "mc_cid", "mc_eid"}

STOPWORDS = {
    "that", "this", "with", "from", "have", "will", "your", "what", "about",
    "into", "more", "than", "their", "they", "been", "were", "when", "which",
    "after", "also", "news", "says", "said", "over", "year", "years",
    "from", "that", "then", "than", "there", "here", "could", "would",
}


def set_wiki_user_agent(contact):
    """Для запросов к Wikipedia нужен User-Agent с контактом (--contact)."""
    global WIKI_USER_AGENT
    WIKI_USER_AGENT = f"TrendCollector/{VERSION} ({contact})"


# ---------------- ВРЕМЯ И ТЕКСТ ----------------

def utc_now():
    return datetime.now(timezone.utc)


def iso_now():
    return utc_now().isoformat()


def parse_as_of(value):
    """Дата режима as_of: ГГГГ-ММ-ДД -> date; пусто -> None; неверный формат -> ValueError."""
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()


def period_end(as_of=None):
    """Конец периода сбора: сейчас (as_of не задан) или конец дня as_of, но не позже «сейчас»."""
    now = utc_now()
    if as_of is None:
        return now
    end = datetime(as_of.year, as_of.month, as_of.day, 23, 59, 59, tzinfo=timezone.utc)
    return min(end, now)


def today_date(as_of=None):
    """«Сегодня» для границ периода: as_of или текущая дата UTC."""
    return period_end(as_of).date()


def clean_text(value):
    """HTML entities, теги и лишние пробелы."""
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalize_title(title):
    value = clean_text(title).lower()
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def strip_source_suffix(title, source):
    title = (title or "").strip()
    source = (source or "").strip()
    if not source:
        return title
    # Google News чаще использует " - Source", но встречаются разные тире.
    pattern = r"\s+[-–—]\s+" + re.escape(source) + r"\s*$"
    return re.sub(pattern, "", title, flags=re.IGNORECASE).strip()


def clean_url(url):
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url.strip())
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    pairs = [
        (k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    query = urllib.parse.urlencode(sorted(pairs))
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), host, parsed.path.rstrip("/"), query, "")
    )


def make_id(url, title):
    value = clean_url(url) or normalize_title(title)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def fmt_day(value):
    if not value:
        return "?"
    value = str(value)
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) >= 8 else value


def safe_filename(value):
    return re.sub(r"[^\w-]+", "_", value.lower(), flags=re.UNICODE).strip("_") or "topic"


# ---------------- ДАТЫ ----------------

def parse_pubdate(value):
    """RFC 822 (RSS) -> ГГГГММДДччммсс в UTC или пустая строка."""
    try:
        parsed = parsedate_to_datetime(value or "")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")
    except Exception:
        return ""


def parse_date_any(raw):
    """RSS (RFC 822) и Atom (ISO 8601) -> ГГГГММДДччммсс или пустая строка.
    Источники приводят дату публикации к этому виду перед созданием записи."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    parsed = parse_pubdate(raw)
    if parsed:
        return parsed
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return moment.strftime("%Y%m%d%H%M%S")
    except ValueError:
        return ""


def record_day(rec):
    """Дата публикации записи как date или None."""
    value = str(rec.get("published_at") or "")[:8]
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None


# ---------------- СЕТЬ ----------------

def request_text(url, retries=3, timeout=35, contact_wiki=False, user_agent=None):
    """Возвращает (текст, диагностика). HTTP-ошибки не теряются.
    Повторы только на 429, 5xx и сетевые сбои; 403 и 404 не повторяются."""
    headers = {"User-Agent": user_agent or (WIKI_USER_AGENT if contact_wiki else USER_AGENT)}
    request = urllib.request.Request(url, headers=headers)
    last_diag = {"url": url, "status": None, "error": None, "body_preview": ""}

    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw_bytes = response.read(MAX_READ_BYTES + 1)
                truncated = len(raw_bytes) > MAX_READ_BYTES
                raw_bytes = raw_bytes[:MAX_READ_BYTES]
                charset = response.headers.get_content_charset() or "utf-8"
                try:
                    raw = raw_bytes.decode(charset, errors="replace")
                except (LookupError, UnicodeError):
                    raw = raw_bytes.decode("utf-8", errors="replace")
                    charset = "utf-8-fallback"
                last_diag = {
                    "url": url,
                    "status": response.status,
                    "error": None,
                    "body_preview": raw[:500].replace("\n", " "),
                    "charset": charset,
                    "truncated": truncated,
                }
                return raw, last_diag

        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            last_diag = {
                "url": url,
                "status": exc.code,
                "error": str(exc),
                "body_preview": body[:500].replace("\n", " "),
            }
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if not retryable:
                print(f"  HTTP {exc.code}; повтор не выполняется (ошибка не временная).")
                break
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                wait = min(120, max(1, int(retry_after))) if retry_after else (20 * (attempt + 1) if exc.code == 429 else 5 * (attempt + 1))
            except (TypeError, ValueError):
                wait = 20 * (attempt + 1) if exc.code == 429 else 5 * (attempt + 1)
            print(f"  HTTP {exc.code}; повтор через {wait} сек.")
        except Exception as exc:
            last_diag = {"url": url, "status": None, "error": str(exc), "body_preview": ""}
            wait = 5
            print(f"  Ошибка запроса: {exc}")

        if attempt < retries - 1:
            time.sleep(wait)

    return None, last_diag


def request_json(url, retries=3, contact_wiki=False):
    raw, diag = request_text(url, retries=retries, contact_wiki=contact_wiki)
    if raw is None:
        return None, diag
    try:
        return json.loads(raw), diag
    except json.JSONDecodeError as exc:
        diag["error"] = f"JSON decode error: {exc}"
        diag["body_preview"] = raw[:500].replace("\n", " ")
        return None, diag


# ---------------- ФОРМАТ ЗАПИСИ ----------------
#
# Любой источник новостей и публикаций возвращает записи (dict) в этом виде:
#
#   record_id      str   уникальный id (sha256 от ссылки или заголовка), см. make_id
#   source_id      str   тип источника: "gdelt", "google_news", "rss", "bing", "ddgs", ...
#   source_name    str   читаемое имя издания или домен
#   record_type    str   всегда "publication"
#   title          str   заголовок (обязателен)
#   text           str   описание или аннотация (может быть пустым)
#   full_text      str   полный текст, если источник его отдал (обычно пусто)
#   url            str   ссылка ("" или http/https)
#   domain         str   домен ссылки
#   published_at   str   ГГГГММДДччммсс (UTC) или ГГГГММДД; "" если даты нет.
#                        GDELT отдаёт ГГГГММДДTччммссZ: так тоже допустимо (первые 8 знаков всегда дата)
#   collected_at   str   ISO-время сбора
#   language       str   код языка или ""
#   country        str   код страны или ""
#   metadata       dict  title_normalized, description_status, query_label, provider_record
#
# Источник не обязан знать этот формат наизусть: он вызывает make_record(...).
# Документы (первоисточники), расписания и рынки прогнозов не публикации; они возвращаются
# в других полях SourceResult (documents, schedule, markets) и в записи не превращаются.

REQUIRED_RECORD_FIELDS = ("record_id", "source_id", "source_name", "record_type", "title", "url",
                          "published_at", "collected_at", "metadata")


def normalize_article_record(record, source_id, collected_at=None):
    """Общий контракт для публикаций из разных источников (поведение как в v20).
    record: словарь источника с ключами title, url|link, published|seen, description, domain,
    source, full_text, language, country, id, title_norm, description_status, query_label."""
    collected_at = collected_at or iso_now()
    is_gdelt = source_id == "gdelt"
    title = record.get("title", "")
    url = record.get("url") or record.get("link") or ""
    published = record.get("published") or record.get("seen") or ""
    domain = record.get("domain") or urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")
    return {
        "record_id": record.get("id") or make_id(url, title),
        "source_id": source_id,
        "source_name": (record.get("source") if not is_gdelt else domain) or source_id,
        "record_type": "publication",
        "title": title,
        "text": record.get("description", ""),
        "full_text": record.get("full_text", ""),
        "url": url,
        "domain": domain,
        "published_at": published,
        "collected_at": collected_at,
        "language": record.get("language", ""),
        "country": record.get("country", ""),
        "metadata": {
            "title_normalized": record.get("title_norm", normalize_title(title)),
            "description_status": record.get("description_status", ""),
            "query_label": record.get("query_label", ""),
            "provider_record": record,
        },
    }


def make_record(source_id, title, url="", published="", description="", source_name="",
                full_text="", language="", country="", query_label="", description_status="",
                record_id=None, domain="", collected_at=None):
    """Явный способ создать запись из полей источника. Возвращает тот же словарь,
    что normalize_article_record. published: ГГГГММДД[ччммсс], для RSS/Atom даты используй parse_date_any."""
    provider = {
        "id": record_id, "title": title, "link": url, "published": published,
        "description": description, "source": source_name, "full_text": full_text,
        "language": language, "country": country, "query_label": query_label,
        "description_status": description_status, "domain": domain,
    }
    return normalize_article_record(provider, source_id, collected_at=collected_at)


def validate_record(record):
    """Возвращает список проблем записи (пустой список = запись корректна). Не бросает исключений."""
    problems = []
    if not isinstance(record, dict):
        return ["запись не словарь"]
    for name in REQUIRED_RECORD_FIELDS:
        if name not in record:
            problems.append(f"нет поля {name}")
    if problems:
        return problems
    if not str(record["title"] or "").strip():
        problems.append("пустой title")
    if not str(record["record_id"] or "").strip():
        problems.append("пустой record_id")
    if not str(record["source_id"] or "").strip():
        problems.append("пустой source_id")
    if record["record_type"] != "publication":
        problems.append("record_type должен быть publication")
    url = str(record["url"] or "")
    if url and not url.startswith(("http://", "https://")):
        problems.append("url не начинается с http")
    published = str(record["published_at"] or "")
    if published and not re.fullmatch(r"\d{8}(\d{6}|T\d{6}Z)?", published):
        problems.append("published_at должен быть ГГГГММДД, ГГГГММДДччммсс или ГГГГММДДTччммссZ (формат GDELT)")
    if not isinstance(record["metadata"], dict):
        problems.append("metadata не словарь")
    return problems


# ---------------- КОНТРАКТ ИСТОЧНИКА ----------------

@dataclass
class SourceContext:
    """Что получает каждый источник от main.py. Источник ничего не читает из паспорта сам."""
    days: int = 90
    queries: list = field(default_factory=list)        # поисковые запросы паспорта (label, lang, query, ...)
    exclude_terms: list = field(default_factory=list)
    must_have: list = field(default_factory=list)      # группы терминов
    topic_terms: list = field(default_factory=list)    # слова темы для проверки текста
    config: dict = field(default_factory=dict)         # настройки именно этого источника из паспорта
    flags: dict = field(default_factory=dict)          # флаги запуска (resolve_gnews, bing, ...)
    as_of: object = None                               # режим «на дату»: date или None (тогда период кончается сегодня)


@dataclass
class SourceResult:
    """Что возвращает каждый источник. Пустые списки допустимы.
    records: публикации в формате записи; documents: первоисточники и страницы;
    schedule: расписания (запуски и т. п.); markets: оценки рынков прогнозов;
    status: пары (название, текст статуса) для блока «Статус источников»;
    details: подробная статистика источника для отчётов (окна, счётчики, диагностика), ключ = имя источника."""
    records: list = field(default_factory=list)
    documents: list = field(default_factory=list)
    schedule: list = field(default_factory=list)
    markets: list = field(default_factory=list)
    status: list = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def extend(self, other):
        self.records += other.records
        self.documents += other.documents
        self.schedule += other.schedule
        self.markets += other.markets
        self.status += other.status
        self.details.update(other.details)
        return self

    def as_dict(self):
        """Тот же вид, что у словаря extras в v20."""
        return {"records": self.records, "documents": self.documents, "schedule": self.schedule,
                "markets": self.markets, "status": self.status}
