"""
sources/launch_library.py: Launch Library 2 (расписание космических запусков, открытый API без ключа,
лимит бесплатного доступа небольшой, поэтому запросов два: предстоящие и прошедшие).

Что отдаёт: schedule (строки {date, kind, name, status, mission, description}, отсортированы по дате)
и documents (по одному документу на запуск, kind="schedule"). Записей (records) не создаёт.

Паспорт: launch_library = "слово поиска" или {"search": "...", "limit": 10}. Контракт: collect(ctx) -> SourceResult;
настройка читается из ctx.config["launch_library"]. Неверный limit (не число) вызывает исключение, как в v20:
его перехватывает вызывающий код (запуск источников) и пишет статус «сбой».
"""

import time
import urllib.parse

from common import SourceResult, clean_text, request_json
from textparse import make_document

NAME = "launch_library"
SUPPORTS_AS_OF = True   # только запуски с net <= as_of (запрос «предстоящие» пропускается)

LL2_URL = "https://ll.thespacedevs.com/2.2.0/launch"
LL2_DOC_URL = "https://thespacedevs.com/llapi"
REQUEST_PAUSE = 1.5   # пауза после запроса, секунды


def collect_launch_library(config, as_of=None):
    search = config if isinstance(config, str) else str(config.get("search") or "")
    limit = 10 if isinstance(config, str) else int(config.get("limit", 10))
    schedule, docs, status = [], [], []
    kinds = (("предстоящий", "upcoming", ""), ("прошедший", "previous", "&ordering=-net"))
    if as_of:
        kinds = (("прошедший", "previous", f"&ordering=-net&net__lte={as_of.isoformat()}T23:59:59Z"),)
    for kind, path, extra in kinds:
        url = (f"{LL2_URL}/{path}/?search={urllib.parse.quote(search)}"
               f"&limit={limit}{extra}")
        data, diag = request_json(url, retries=2)
        time.sleep(REQUEST_PAUSE)
        if not data or "results" not in data:
            status.append((f"Launch Library 2 ({kind})", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
            continue
        for item in data["results"]:
            mission = item.get("mission") or {}
            description = clean_text(mission.get("description") or "")
            row = {"date": (item.get("net") or "")[:10], "kind": kind, "name": item.get("name", ""),
                   "status": (item.get("status") or {}).get("name", ""),
                   "mission": mission.get("name", ""), "description": description[:300]}
            schedule.append(row)
            docs.append(make_document(f"LL2 {row['date']}", row["name"], LL2_DOC_URL, row["date"],
                                      f"{row['name']}. {row['status']}. {description}", "schedule"))
        status.append((f"Launch Library 2 ({kind})", f"ok: {len(data['results'])} записей"))
    schedule.sort(key=lambda r: r["date"])
    return schedule, docs, status


def collect(ctx):
    """Контракт источника: настройка из ctx.config["launch_library"]; результат в schedule, documents, status."""
    config = ctx.config.get("launch_library")
    result = SourceResult()
    if not config:
        return result
    result.schedule, result.documents, result.status = collect_launch_library(config, as_of=ctx.as_of)
    return result
