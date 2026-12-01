"""
analysis.py: анализ собранного: проверка достаточности данных (required_data) и динамика тем.

Достаточность (check_required_data): для каждого пункта паспорта ищет в полных текстах, заголовках событий и ручных
документах предложение со словами пункта (группы слов как в must_have: внутри группы «или», между группами «и»,
needs_number требует число, годы не считаются). Предложения помечаются эвристикой sentence_tag («отрицание», «план»).
Совпадение слов не доказывает факт: все строки получают пометку «проверить». Если в паспорте есть доверенные домены
(trusted_domains, поле verification_source), засчитываются только их тексты и ручные файлы, остальное остаётся
в отчёте с пометкой «сторонний источник».

Динамика тем (theme_trends): сколько публикаций по месяцам и половинам периода попало в каждую тему (по заголовкам;
публикация может входить в несколько тем). other_theme_terms: частые слова в событиях без темы, подсказка для словаря тем.

Функции выдают данные и готовые строки для отчётов; в сеть не ходят. Поведение совпадает с v20 (tests/test_analysis.py).
"""

import re
import urllib.parse

from collections import Counter
from datetime import timedelta

from common import STOPWORDS, utc_now
from events import EVENT_STOPWORDS, record_day
from filters import OTHER_THEME, normalize_must_have, passes_must_have, term_matches
from textparse import _fix_number_spacing


def normalize_required_data(raw):
    """required_data из паспорта: список {"name", "groups", "needs_number"}.
    groups устроены как must_have: внутри группы «или», между группами «и»."""
    items = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        groups = normalize_must_have(entry.get("groups") or entry.get("any") or [])
        if name and groups:
            items.append({"name": name, "groups": groups,
                          "needs_number": bool(entry.get("needs_number", False)),
                          "completion": bool(entry.get("completion", False))})
    return items


_ANY_NUMBER_RE = re.compile(r"(?<![\d.,])\d[\d.,]*")


def _has_number(text):
    """Есть ли в тексте число (годы 19xx/20xx не считаются)."""
    for match in _ANY_NUMBER_RE.finditer(_fix_number_spacing(text)):
        value = match.group(0).strip(".,")
        if value and not re.fullmatch(r"(19|20)\d\d", value):
            return True
    return False


def _item_ok(item, text):
    if not passes_must_have(item["groups"], text):
        return False
    return (not item["needs_number"]) or _has_number(text)


_NEG_RE = re.compile(
    r"\b(not yet|never|has not|have not|hasn['’]t|haven['’]t|yet to|no\s+\w+\s+yet|"
    r"without first|not been|unproven)\b|ещё не|еще не|никогда не|не был[аои]?\b|не выполн|не проводил",
    re.IGNORECASE)
_PLAN_RE = re.compile(
    r"\b(plan(?:s|ned|ning)?|would|expect(?:s|ed|ing)?|target(?:s|ed|ing)?|aim(?:s|ed)?|"
    r"intend(?:s|ed|ing)?|schedul(?:e|es|ed|ing)|hope(?:s|d|ing)?|could|might|goal|upcoming)\b|"
    # Will / may считаются планом только в типичных конструкциях с последующим глаголом.
    r"\b(?:will|may)\s+(?:be|become|build|buy|complete|deliver|develop|expand|fall|finish|"
    r"grow|increase|launch|open|reach|release|remain|rise|start|submit|win|occur|happen)\b|"
    r"планир\w*|ожида\w*|намечен\w*|цель|собирается|собираются|предстоит",
    re.IGNORECASE)


def sentence_tag(sentence):
    """Пометка предложения: «отрицание» (not yet, never), «план» (plans, will, expected) или пусто.
    Эвристика по словам: понимать смысл она не может."""
    if _NEG_RE.search(sentence or ""):
        return "отрицание"
    if _PLAN_RE.search(sentence or ""):
        return "план"
    return ""


def _best_match(item, text, sentence_level):
    """Лучшее предложение для пункта: сначала без пометок, иначе первое с пометкой.
    Возвращает (предложение, пометка) или None."""
    parts = re.split(r"(?<=[.!?])\s+|\n", text or "") if sentence_level else [text or ""]
    tagged = None
    for part in parts:
        if not _item_ok(item, part):
            continue
        clean = re.sub(r"\s+", " ", part).strip()[:240]
        tag = sentence_tag(clean)
        if not tag:
            return clean, ""
        tagged = tagged or (clean, tag)
    return tagged


def _doc_id(doc):
    return doc.get("label") or ("файл " + doc["name"])


def trusted_domains(passport):
    """Домены из поля verification_source паспорта (v19). Берутся только токены,
    похожие на домен (с точкой). Если таких нет, фильтр достаточности не включается."""
    passport = passport or {}
    explicit = passport.get("trusted_domains") or []
    if isinstance(explicit, str):
        explicit = [x.strip() for x in re.split(r"[,;\s]+", explicit) if x.strip()]
    raw = " ".join(str(x) for x in explicit) if explicit else str(passport.get("verification_source") or "")
    out = []
    for part in re.split(r"[,\s;]+", raw):
        part = part.strip().strip(".,;()")
        if not part:
            continue
        host = urllib.parse.urlsplit(part if "://" in part else "//" + part).netloc.lower()
        host = host.split(":")[0].removeprefix("www.")
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) and host not in out:
            out.append(host)
    return out


def domain_trusted(url, domains):
    host = urllib.parse.urlsplit(url or "").netloc.lower().split(":")[0].removeprefix("www.")
    return bool(host) and any(host == d or host.endswith("." + d) for d in domains)


def check_required_data(items, events, docs, trusted=None):
    """Для каждого пункта: совпадение слов в полном тексте / в заголовках / не найдено,
    с предложением-доказательством и пометкой. Совпадение слов не доказывает факт.
    Для пунктов с "completion": true, если все найденные предложения с пометкой
    «отрицание» или «план», статус «только планы или отрицание».
    v19: если задан список trusted (домены из verification_source), пункт засчитывается
    только по текстам с этих доменов (и по ручным файлам); совпадения в остальных
    источниках остаются в отчёте с пометкой «сторонний источник» и не засчитываются."""
    trusted = list(trusted or [])
    rows = []
    for item in items:
        in_text, in_titles = [], []
        for event in events:
            titles = " ".join([event["title"]] + list(event.get("other_titles") or []))
            full = event.get("fulltext") or {}
            full_text = full.get("text", "") if full.get("status") == "ok" else ""
            if full_text:
                found = _best_match(item, full_text, True)
                if found:
                    in_text.append({"id": event["event_id"], "where": "текст", "sentence": found[0], "tag": found[1],
                                    "trusted": (not trusted) or domain_trusted(full.get("url"), trusted)})
            found = _best_match(item, titles, False)
            if found:
                title_ok = (not trusted) or any(domain_trusted(r.get("url"), trusted)
                                                for r in event.get("refs") or [])
                in_titles.append({"id": event["event_id"], "where": "заголовок", "sentence": found[0], "tag": found[1],
                                  "trusted": title_ok})
        for doc in docs:
            found = _best_match(item, doc["text"], True)
            if found:
                doc_ok = (not trusted) or (not doc.get("url")) or domain_trusted(doc.get("url"), trusted)
                in_text.append({"id": _doc_id(doc), "where": "документ", "sentence": found[0], "tag": found[1],
                                "trusted": doc_ok})

        def sort_key(entry):
            return (not entry["trusted"], entry["tag"] != "")

        in_text.sort(key=sort_key)
        in_titles.sort(key=sort_key)
        good_text = [e for e in in_text if e["trusted"]]
        good_titles = [e for e in in_titles if e["trusted"]]
        completion = item.get("completion", False)
        if good_text:
            all_tagged = completion and all(e["tag"] for e in good_text)
            status = ("только планы или отрицание в тексте (проверить)" if all_tagged
                      else "совпадение слов в полном тексте (проверить)")
        elif good_titles:
            all_tagged = completion and all(e["tag"] for e in good_titles)
            status = ("только планы или отрицание в заголовках (проверить)" if all_tagged
                      else "совпадение слов только в заголовках (проверить)")
        elif in_text or in_titles:
            status = "найдено только в сторонних источниках, не засчитано (проверить)"
        else:
            status = "не найдено"
        best = good_text or good_titles or in_text or in_titles
        rows.append({"name": item["name"], "status": status, "evidence": best[:3],
                     "counted": bool(good_text or good_titles),
                     "in_text": [e["id"] for e in in_text][:10],
                     "in_titles": [e["id"] for e in in_titles][:10],
                     "ids": [e["id"] for e in best][:10]})
    return rows


def sufficiency_lines(rows):
    lines = []
    for row in rows:
        ids = row.get("ids") or []
        suffix = f" [{', '.join(ids[:6])}]" if ids else ""
        lines.append(f"- {row['name']}: {row['status']}{suffix}")
        for ev in (row.get("evidence") or [])[:2]:
            marks = [m for m in (ev.get("tag"), "сторонний источник" if ev.get("trusted") is False else "") if m]
            tag = ", " + ", ".join(marks) if marks else ""
            lines.append(f"    {ev['id']} ({ev['where']}{tag}): «{ev['sentence'][:200]}»")
    return lines


# ---------------- ДИНАМИКА ТЕМ И СЛОВАРЬ ТЕМ (v19) ----------------

THEME_TREND_MIN = 5   # меньше публикаций за период у темы: пометка «мало данных»
OTHER_TERMS_TOP = 25
OTHER_PAIRS_TOP = 15


def theme_trends(records, themes, days, end=None):
    """Считает публикации по темам и месяцам по заголовкам. Публикация может попасть
    в несколько тем (не как у событий, где тема одна). Повторы одного сюжета не склеены.
    Половины периода делятся по дате. Возвращает словарь или None, если тем нет."""
    if not themes:
        return None
    end = end or utc_now().date()
    start = end - timedelta(days=days)
    mid = start + timedelta(days=days / 2)
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    index = {key: i for i, key in enumerate(months)}
    rows = {name: [0] * len(months) for name, _ in themes}
    total = [0] * len(months)
    halves = {name: [0, 0] for name, _ in themes}
    total_halves = [0, 0]
    seen, undated, outside = set(), 0, 0
    for rec in records:
        rid = rec.get("record_id")
        if rid in seen:
            continue
        seen.add(rid)
        day = record_day(rec)
        if not day:
            undated += 1
            continue
        if day < start or day > end:
            outside += 1
            continue
        i = index[day.strftime("%Y-%m")]
        half = 0 if day < mid else 1
        total[i] += 1
        total_halves[half] += 1
        title = (rec.get("title") or "").lower()
        for name, words in themes:
            if any(term_matches(title, w) for w in words):
                rows[name][i] += 1
                halves[name][half] += 1
    return {"period": [start.isoformat(), end.isoformat()], "mid": mid.isoformat(),
            "months": months, "rows": rows, "total": total,
            "halves": halves, "total_halves": total_halves,
            "undated": undated, "outside_period": outside}


def theme_trend_lines(trend):
    if not trend:
        return []
    th = trend["total_halves"]
    lines = ["ДИНАМИКА ТЕМ ПО МЕСЯЦАМ (подсчёт скриптом по заголовкам публикаций; не по текстам)",
             f"Период: {trend['period'][0]} … {trend['period'][1]}; половины делятся по дате {trend['mid']}.",
             "Публикация может входить в несколько тем; повторы одного сюжета не склеены, число публикаций не равно "
             "числу сюжетов. Доля считается от всех собранных публикаций за ту же половину периода.",
             f"Без даты: {trend['undated']}; вне периода: {trend['outside_period']}.",
             "Тема | " + " | ".join(trend["months"]) + " | 1-я половина (шт., доля) | 2-я половина (шт., доля) | пометка"]
    names = list(trend["rows"])
    for name in names:
        a, b = trend["halves"][name]
        share_a = f"{100 * a / th[0]:.1f}%" if th[0] else "-"
        share_b = f"{100 * b / th[1]:.1f}%" if th[1] else "-"
        note = "мало данных" if a + b < THEME_TREND_MIN else ""
        lines.append(f"{name} | " + " | ".join(str(n) for n in trend["rows"][name])
                     + f" | {a}, {share_a} | {b}, {share_b} | {note}")
    lines.append("Всего публикаций | " + " | ".join(str(n) for n in trend["total"]) + f" | {th[0]} | {th[1]} |")
    lines.append("Оговорка: данные собраны Google News окнами по датам, GDELT и RSS. RSS отдаёт только свежие записи, "
                 "поэтому рост в последних месяцах может быть эффектом источников. Для выводов о росте сравнивай доли, "
                 "а не только штуки, и не делай вывода при пометке «мало данных».")
    return lines


def other_theme_terms(events, extra_stop=None, top_words_n=OTHER_TERMS_TOP, top_pairs_n=OTHER_PAIRS_TOP):
    """Частые слова и пары слов в заголовках событий без темы («Прочее»), чтобы видеть, чего
    не хватает в словаре themes. Слово считается один раз на событие. Это подсказка, не факт."""
    stop = set(STOPWORDS) | set(EVENT_STOPWORDS) | {w.lower() for w in (extra_stop or [])}
    words, pairs, count = Counter(), Counter(), 0
    for event in events:
        if event.get("theme") != OTHER_THEME:
            continue
        count += 1
        text = " ".join([event["title"]] + list(event.get("other_titles") or [])).lower()
        seq = [w for w in re.findall(r"[^\W\d_]{3,}", text, flags=re.UNICODE) if w not in stop]
        words.update({w for w in seq if len(w) >= 4})
        pairs.update({" ".join(seq[i:i + 2]) for i in range(len(seq) - 1)})
    return {"events_without_theme": count,
            "words": [(w, n) for w, n in words.most_common(top_words_n) if n >= 2],
            "pairs": [(w, n) for w, n in pairs.most_common(top_pairs_n) if n >= 2]}


def other_terms_lines(terms):
    if not terms or not terms["events_without_theme"]:
        return []
    lines = [f"СЛОВАРЬ ТЕМ: ЧАСТЫЕ СЛОВА В СОБЫТИЯХ БЕЗ ТЕМЫ «{OTHER_THEME}» (служебный блок для настройки паспорта; "
             f"событий без темы: {terms['events_without_theme']}; слово считается один раз на событие)"]
    if terms["words"]:
        lines.append("Слова: " + "; ".join(f"{w} ({n})" for w, n in terms["words"]))
    if terms["pairs"]:
        lines.append("Пары слов: " + "; ".join(f"{w} ({n})" for w, n in terms["pairs"]))
    if not terms["words"] and not terms["pairs"]:
        lines.append("Повторяющихся слов (минимум 2 события) нет.")
    return lines
