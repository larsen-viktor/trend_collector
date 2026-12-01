"""
sources/wikipedia.py: Wikipedia (поиск статей и просмотры страниц, Pageviews).

Что отдаёт: не публикации, а числовой ряд: сколько раз в день открывали выбранные статьи.
Записей (records) источник не создаёт. Ряды лежат в result.details["wikipedia"]["wiki"] в v20-виде
{название статьи: [{"date": ГГГГММДД, "views": int}, ...]}, диагностика запросов в ["diagnostics"].

Статьи для Pageviews выбирает main.py: из --wiki или из кандидатов search_wikipedia(topic) (с флагом --yes
берутся первые 3). Без выбранных статей источник ничего не делает. Последние 2 дня Wikimedia не отдаёт,
поэтому период заканчивается позавчера. Запросы идут с User-Agent с контактом (--contact, см. common.set_wiki_user_agent).

Паспорт и настройки: ctx.config["titles"] (список названий статей), ctx.config["topic"],
ctx.config["archive_views"] (функция записи в архив: archive_views(topic, title, points); без неё архив не пишется).
Контракт: collect(ctx) -> SourceResult.
"""

import time
import urllib.parse

from datetime import timedelta

from common import SourceResult, period_end, request_json, utc_now

NAME = "wikipedia"
SUPPORTS_AS_OF = True   # ряд просмотров обрывается на as_of

WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_PROJECT = "en.wikipedia"
WIKI_PAUSE = 0.5   # пауза после успешного запроса статьи, секунды


def search_wikipedia(topic):
    """Названия до 5 статей Wikipedia, найденных по теме (кандидаты для Pageviews)."""
    params = {
        "action": "query", "list": "search", "srsearch": topic,
        "format": "json", "srlimit": 5,
    }
    url = WIKI_API + "?" + urllib.parse.urlencode(params)
    data, diag = request_json(url, retries=3, contact_wiki=True)
    if not data:
        print(f"Wikipedia search: нет ответа ({diag.get('error')})")
        return []
    return [item["title"] for item in data.get("query", {}).get("search", [])]


def collect_wikipedia(topic, titles, days, archive=None, as_of=None):
    """Просмотры статей по дням. Возвращает ({название: [{date, views}]}, список диагностик).
    archive(topic, title, points): запись в архив; даёт main.py (таблица wiki_views)."""
    print("\nWikipedia Pageviews...")
    now = utc_now()
    anchor = period_end(as_of)   # без as_of это «сейчас»; с as_of: конец дня as_of
    start = (anchor - timedelta(days=days)).strftime("%Y%m%d")
    end = min(anchor, now - timedelta(days=2)).strftime("%Y%m%d")
    result = {}
    diagnostics = []

    for title in titles:
        encoded = urllib.parse.quote(title.replace(" ", "_"), safe="")
        url = (
            "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
            f"{WIKI_PROJECT}/all-access/user/{encoded}/daily/{start}/{end}"
        )
        data, diag = request_json(url, retries=3, contact_wiki=True)
        diag["article"] = title
        diagnostics.append(diag)

        if not data:
            print(f"  {title}: нет данных")
            continue

        points = []
        for item in data.get("items", []):
            points.append({"date": item["timestamp"][:8], "views": int(item["views"])})
        if archive:
            archive(topic, title, points)
        result[title] = points
        print(f"  {title}: {len(points)} дней")
        time.sleep(WIKI_PAUSE)

    return result, diagnostics


def collect(ctx):
    """Контракт источника: статьи из ctx.config["titles"]; ряды в result.details["wikipedia"]."""
    result = SourceResult()
    titles = [t for t in (ctx.config.get("titles") or []) if isinstance(t, str) and t.strip()]
    if not titles:
        return result
    wiki, diagnostics = collect_wikipedia(ctx.config.get("topic", ""), titles, ctx.days,
                                          archive=ctx.config.get("archive_views"), as_of=ctx.as_of)
    for title in titles:
        if title in wiki:
            total = sum(p["views"] for p in wiki[title])
            result.status.append((f"Wikipedia: {title}", f"{len(wiki[title])} дней, просмотров {total}"))
        else:
            result.status.append((f"Wikipedia: {title}", "нет данных"))
    result.details["wikipedia"] = {"wiki": wiki, "diagnostics": diagnostics}
    return result
