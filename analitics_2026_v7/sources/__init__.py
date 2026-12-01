"""
sources: по файлу на источник. Каждый файл имеет NAME (равен имени файла) и функцию collect(ctx) -> SourceResult
(контракт в common.py). Этот файл: реестр источников. Он находит файл источника по имени, готовит настройки
источника из паспорта, запускает источник так, чтобы сбой одного не ронял остальные, и собирает общий результат.

Как паспорт выбирает источники
  1. Как в v20 (по умолчанию): источник включается, если в паспорте есть его настройки:
       rss_feeds -> rss, official_pages -> pages, federal_register_queries -> federal_register,
       launch_library -> launch_library, prediction_markets -> prediction_markets,
       site_searches -> ddgs (работает только с флагом --ddgs), bing_news=true или флаг --bing -> bing.
  2. Явный список: "sources": ["rss", "pages", ...]. Тогда запускаются только перечисленные дополнительные
     источники. Имя без файла sources/<имя>.py даёт статус «пропущен», запуск не останавливается.
     Для нового источника, которого нет в таблице выше, настройки берутся из паспорта:
     "source_settings": {"<имя>": {...}} (это и есть ctx.config источника). Так новый источник добавляется
     файлом и строкой в паспорте, без правки кода.
Режим «на дату» (as_of): источник работает в нём, только если в его файле есть SUPPORTS_AS_OF = True и он берёт
дату из ctx.as_of (период кончается в as_of, данных «из будущего» нет). Остальные отключаются, в статусе пишется
«отключено в режиме as_of». Так новый источник по умолчанию безопасен: без флага он в режиме as_of не запустится.
Основные источники gdelt, google_news, wikipedia запускает main.py сам (у них свои настройки и архив);
в список "sources" их можно писать для порядка, реестр их пропускает. Загрузка и безопасный запуск одного
источника (load_source, run_source) годятся и для них.
"""

import importlib
import re
import time

from common import SourceContext, SourceResult

CORE_SOURCES = ("gdelt", "google_news", "wikipedia")
# Дополнительные источники в порядке v20: от него зависит порядок записей и строк статуса.
EXTRA_SOURCES = ("rss", "bing", "ddgs", "pages", "federal_register", "launch_library", "prediction_markets")

# Название источника в строках «имя: N с» и «сбой» (как в v20).
DISPLAY = {"rss": "RSS", "bing": "Bing News", "ddgs": "ddgs", "pages": "Официальные страницы",
           "federal_register": "Federal Register", "launch_library": "Launch Library 2",
           "prediction_markets": "Рынки прогнозов"}
# Заголовок этапа в консоли. У bing и ddgs его печатает сам источник (он знает, запустился ли поиск).
HEADERS = {"rss": "RSS-ленты...", "pages": "Официальные страницы...", "federal_register": "Federal Register...",
           "launch_library": "Launch Library 2...", "prediction_markets": "Рынки прогнозов..."}

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class SourceLoadError(Exception):
    """Файл источника не найден или не соответствует контракту."""


def load_source(name):
    """Модуль источника по имени. Имя проверяется: только строчные латинские буквы, цифры и «_»,
    а модуль обязан иметь NAME, равный имени, и функцию collect."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise SourceLoadError(f"недопустимое имя источника: {name!r}")
    try:
        module = importlib.import_module(f"sources.{name}")
    except ImportError as exc:
        raise SourceLoadError(f"источник не найден (sources/{name}.py): {exc}") from exc
    if getattr(module, "NAME", None) != name or not callable(getattr(module, "collect", None)):
        raise SourceLoadError(f"sources/{name}.py не соответствует контракту (нужны NAME = \"{name}\" и collect(ctx))")
    return module


def _strings(raw):
    return [p.strip() for p in raw or [] if isinstance(p, str) and p.strip()]


def extra_settings(passport):
    """Настройки дополнительных источников из паспорта в виде ctx.config каждого (как normalize_extra_config в v20)."""
    p = passport or {}
    return {
        "rss": {"feeds": load_source("rss").feeds_from_config(p.get("rss_feeds"))},
        "bing": {"enabled": bool(p.get("bing_news"))},
        "ddgs": {"site_searches": _strings(p.get("site_searches"))},
        "pages": {"pages": load_source("pages").pages_from_config(p.get("official_pages"))},
        "federal_register": {"queries": load_source("federal_register").queries_from_config(
            p.get("federal_register_queries"))},
        "launch_library": {"launch_library": p.get("launch_library") or None},
        "prediction_markets": {"phrases": _strings(p.get("prediction_markets"))},
    }


def listed_sources(passport):
    """Явный список источников из паспорта или None (тогда работает выбор по настройкам, как в v20)."""
    raw = (passport or {}).get("sources")
    if not isinstance(raw, list):
        return None
    names = []
    for item in raw:
        if isinstance(item, str) and item.strip() and item.strip() not in names:
            names.append(item.strip())
    return names


def source_active(name, config, flags):
    """Нужно ли запускать источник при таких настройках и флагах (условия v20)."""
    flags = flags or {}
    if name == "bing":
        return bool(config.get("enabled") or flags.get("bing"))
    if name == "rss":
        return bool(config.get("feeds"))
    if name == "ddgs":
        return bool(config.get("site_searches"))   # без флага --ddgs источник сам пишет статус «выключен»
    if name == "pages":
        return bool(config.get("pages"))
    if name == "federal_register":
        return bool(config.get("queries"))
    if name == "launch_library":
        return bool(config.get("launch_library"))
    if name == "prediction_markets":
        return bool(config.get("phrases"))
    return bool(config)


def plan(passport, flags=None):
    """Какие дополнительные источники и с какими настройками запускать: список (имя, config) в порядке запуска."""
    flags = flags or {}
    settings = extra_settings(passport)
    listed = listed_sources(passport)
    if listed is None:
        return [(n, settings[n]) for n in EXTRA_SOURCES if source_active(n, settings[n], flags)]
    chosen = []
    for name in EXTRA_SOURCES + tuple(n for n in listed if n not in EXTRA_SOURCES + CORE_SOURCES):
        if name not in listed:
            continue
        if name in settings:
            config = dict(settings[name])
            if name == "bing":
                config["enabled"] = True
        else:
            config = dict(((passport or {}).get("source_settings") or {}).get(name) or {})
        chosen.append((name, config))
    return chosen


def extras_wanted(passport, flags=None):
    """Нужен ли вообще этап дополнительных источников (условие `wanted` из main v20)."""
    flags = flags or {}
    settings = extra_settings(passport)
    listed = listed_sources(passport)
    if listed is not None:
        return any(n not in CORE_SOURCES for n in listed)
    return (any(source_active(n, settings[n], flags) for n in EXTRA_SOURCES if n != "ddgs")
            or bool(settings["ddgs"]["site_searches"] and flags.get("ddgs")))


def run_source(name, ctx, label=None):
    """Запускает один источник; любой сбой превращается в статус «сбой» (как run() в v20), результат не None."""
    label = label or DISPLAY.get(name, name)
    started = time.time()
    try:
        result = load_source(name).collect(ctx)
        if not isinstance(result, SourceResult):
            raise TypeError("источник вернул не SourceResult")
    except SourceLoadError as exc:
        print(f"  {label}: пропущен ({exc})")
        return SourceResult(status=[(label, f"пропущен: {str(exc)[:120]}")])
    except Exception as exc:
        print(f"  {label}: сбой ({exc})")
        return SourceResult(status=[(label, f"сбой: {str(exc)[:120]}")])
    print(f"  {label}: {int(time.time() - started)} с")
    return result


def collect_extra(passport, queries, days, exclude_terms, must_have, topic_terms, flags=None, as_of=None):
    """Запускает все настроенные дополнительные источники и возвращает общий SourceResult
    (result.as_dict() имеет вид словаря extras из v20)."""
    flags = flags or {}
    total = SourceResult()
    if not extras_wanted(passport, flags):
        return total
    for name, config in plan(passport, flags):
        if as_of is not None:
            try:
                module = load_source(name)
            except SourceLoadError:
                module = None   # файла нет: run_source ниже напишет «пропущен»
            if module is not None and not getattr(module, "SUPPORTS_AS_OF", False):
                total.status.append((DISPLAY.get(name, name), "отключено в режиме as_of"))
                continue
        if name == "ddgs" and not flags.get("ddgs"):
            # как в v20: без флага --ddgs источник не запускается, в статус пишется только пометка (без строки «ddgs: N с»)
            total.status.append(load_source("ddgs").DISABLED_STATUS)
            continue
        if HEADERS.get(name):
            print("\n" + HEADERS[name])
        ctx = SourceContext(days=days, queries=queries, exclude_terms=exclude_terms, must_have=must_have,
                            topic_terms=topic_terms, config=config, flags=flags, as_of=as_of)
        total.extend(run_source(name, ctx))
    return total
