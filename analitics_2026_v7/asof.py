"""
asof.py: режим «на дату» (as_of). Данные собираются так, будто сегодня as_of; всё позже этой даты убирается.

Что здесь:
  validate_as_of(as_of, deadline, today)  проверка: не в будущем и раньше срока паспорта (ValueError с текстом)
  apply_as_of(as_of, gdelt, timeline, news, wiki, extras)  финальный фильтр перед create_reports. Убирает записи,
      документы, расписание, точки timeline GDELT и ряды Wikipedia позже as_of; записи без даты тоже убираются.
      Входные словари не меняются, возвращаются новые. Рынки прогнозов (у них нет даты) убираются целиком.
  cut_lines(as_of, cut)  строки «отсечено по as_of: N» для консоли и пакета для ИИ
  as_of_header(as_of, cut, fulltext)  шапка пакета для ИИ

Источники ограничивают период сами (окна, конечные даты в запросах), фильтр здесь страхует от остального: ответов,
в которых даты шире запроса, и записей без даты.
"""

import re

from datetime import datetime

from common import parse_date_any

CUT_LABELS = [
    ("gdelt_records", "публикации GDELT"),
    ("google_news_records", "публикации Google News"),
    ("extra_records", "публикации дополнительных источников"),
    ("documents", "документы"),
    ("schedule", "расписание запусков"),
    ("timeline_points", "точки timeline GDELT"),
    ("wiki_points", "точки Wikipedia"),
    ("markets", "рынки прогнозов (нет даты)"),
]


def day8(value):
    """Дата записи как ГГГГММДД или пустая строка. Понимает 20261124T223000Z, 20261124223000, 2026-11-24...
    и даты RFC 822; невозможные даты (20261340) дают пустую строку."""
    text = str(value or "").strip()
    if not text:
        return ""
    if re.match(r"^\d{8}", text):
        day = text[:8]
    elif re.match(r"^\d{4}-\d{2}-\d{2}", text):
        day = text[:10].replace("-", "")
    else:
        day = (parse_date_any(text) or "")[:8]
    try:
        datetime.strptime(day, "%Y%m%d")
    except ValueError:
        return ""
    return day


def validate_as_of(as_of, deadline=None, today=None):
    """Проверка даты as_of. as_of: date; deadline: строка ГГГГ-ММ-ДД из паспорта (нечитаемый срок не проверяется)."""
    if today is not None and as_of > today:
        raise ValueError(f"as_of {as_of} позже сегодняшней даты {today}: данных на будущее нет")
    try:
        deadline_day = datetime.strptime(str(deadline or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return
    if as_of >= deadline_day:
        raise ValueError(f"as_of {as_of} должен быть раньше срока паспорта {deadline_day}")


def _split(items, date_of, limit):
    """(оставленные, сколько убрано всего, из них без даты)."""
    kept, removed, no_date = [], 0, 0
    for item in items or []:
        day = day8(date_of(item))
        if not day:
            no_date += 1
            removed += 1
        elif day > limit:
            removed += 1
        else:
            kept.append(item)
    return kept, removed, no_date


def apply_as_of(as_of, gdelt, timeline, news, wiki, extras):
    """Возвращает (gdelt, timeline, news, wiki, extras, cut). cut: счётчики убранного и «no_date» (из них без даты)."""
    limit = as_of.strftime("%Y%m%d")
    cut = {key: 0 for key, _ in CUT_LABELS}
    no_date = 0

    gdelt = dict(gdelt)
    gdelt["records"], cut["gdelt_records"], n = _split(gdelt.get("records"), lambda r: r.get("seen"), limit)
    no_date += n
    news = dict(news)
    news["records"], cut["google_news_records"], n = _split(news.get("records"), lambda r: r.get("published"), limit)
    no_date += n
    timeline, cut["timeline_points"], n = _split(timeline, lambda r: r.get("date"), limit)
    no_date += n

    wiki_out = {}
    for title, points in (wiki or {}).items():
        wiki_out[title], removed, n = _split(points, lambda p: p.get("date"), limit)
        cut["wiki_points"] += removed
        no_date += n

    extras = dict(extras or {})
    extras["records"], cut["extra_records"], n = _split(
        extras.get("records"), lambda r: r.get("published_at") or r.get("published"), limit)
    no_date += n
    extras["documents"], cut["documents"], n = _split(
        extras.get("documents"), lambda d: d.get("date") or d.get("published"), limit)
    no_date += n
    extras["schedule"], cut["schedule"], n = _split(extras.get("schedule"), lambda r: r.get("date"), limit)
    no_date += n
    cut["markets"] = len(extras.get("markets") or [])
    extras["markets"] = []

    cut["no_date"] = no_date
    cut["total"] = sum(cut[key] for key, _ in CUT_LABELS)
    return gdelt, timeline, news, wiki_out, extras, cut


def cut_lines(as_of, cut):
    """Строки для консоли и пакета: что отсечено по as_of."""
    lines = [f"Отсечено по as_of {as_of.isoformat()}: {cut.get('total', 0)} (из них без даты: {cut.get('no_date', 0)})"]
    for key, label in CUT_LABELS:
        if cut.get(key):
            lines.append(f"  {label}: {cut[key]}")
    return lines


def as_of_header(as_of, cut, fulltext):
    """Шапка пакета для ИИ в режиме as_of."""
    lines = [f"РЕЖИМ «НА ДАТУ»: данные собраны на дату {as_of.isoformat()}; всё позже этой даты отсечено.",
             "Правило: не используй знания о событиях после этой даты, даже если они тебе известны. "
             "Оценивай только по данным ниже.",
             f"Отсечено по as_of: {cut.get('total', 0)} (из них без даты: {cut.get('no_date', 0)})."]
    if fulltext:
        lines.append("ВНИМАНИЕ: полные тексты включены; статьи могли быть изменены после даты as_of "
                     "(правки «из будущего»).")
    else:
        lines.append("Полные тексты статей не загружались (в них могли быть правки после даты as_of).")
    return lines
