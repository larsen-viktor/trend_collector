"""
events.py: склейка публикаций в события. Берёт записи общего формата (common.make_record / normalize_article_record)
и объединяет публикации об одном событии: похожие заголовки внутри окна дат.

Это эвристика: сходство заголовков не доказывает, что речь об одном событии, поэтому каждая публикация остаётся
доступной по ссылке в refs. Тему событию ставит filters.assign_themes после склейки (здесь theme = None).

Как сравниваются заголовки (titles_similar): либо совпадает не меньше трёх значимых слов и не меньше половины слов
короткого заголовка, либо оба заголовка не короче 25 знаков и похожи на 85% по difflib. Слова, которые встречаются
больше чем в четверти записей (при выборке от 20 записей), в сравнении не участвуют: «общие» слова темы склеивали бы
всё подряд. Группа не может растянуться дольше max(10, 3 * окно) дней; если запись похожа сразу на несколько
групп, они объединяются в одну.

Поведение совпадает с v20; это проверяет tests/test_events.py.
"""

import difflib
import re

from collections import Counter
from datetime import date as date_cls
from datetime import datetime, timedelta

from common import STOPWORDS, fmt_day, normalize_title, strip_source_suffix
from textparse import FULLTEXT_MAX_CHARS, extract_numbers, extract_numbers_detail


EVENT_STOPWORDS = {
    "the", "and", "for", "are", "was", "has", "have", "not", "but", "its", "his",
    "her", "from", "with", "that", "this", "after", "over", "into", "about",
    "more", "than", "new", "says", "said", "say", "amid", "как", "что", "это",
    "для", "при", "над", "под", "или", "его", "её", "они", "уже", "ещё",
}


def title_tokens(norm_title):
    """Значимые слова нормализованного заголовка: от 3 знаков, без чисел и стоп-слов,
    английское множественное число сводится к единственному («cameras» -> «camera»)."""
    out = set()
    for word in re.findall(r"\w{3,}", norm_title or "", flags=re.UNICODE):
        if word.isdigit() or word in STOPWORDS or word in EVENT_STOPWORDS:
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.add(word)
    return out


def record_day(rec):
    """Дата публикации (date) по первым 8 знакам published_at (ГГГГММДД) или None."""
    value = str(rec.get("published_at") or "")[:8]
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None


def titles_similar(a, b):
    common = a["tokens"] & b["tokens"]
    smaller = min(len(a["tokens"]), len(b["tokens"]))
    if smaller and len(common) >= 3 and len(common) / smaller >= 0.5:
        return True
    if len(a["norm"]) >= 25 and len(b["norm"]) >= 25:
        if difflib.SequenceMatcher(None, a["norm"], b["norm"]).ratio() >= 0.85:
            return True
    return False


def build_events(records, window_days=3):
    """Склеивает публикации об одном событии: похожие заголовки в окне
    window_days. Это эвристика: сходство заголовков не доказывает, что речь
    об одном событии, поэтому каждая запись остаётся доступной по ссылке."""
    seen_ids, items = set(), []
    for rec in records:
        rid = rec["record_id"]
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        norm = (rec.get("metadata") or {}).get("title_normalized") or normalize_title(rec["title"])
        items.append({"rec": rec, "norm": norm, "tokens": title_tokens(norm),
                      "day": record_day(rec)})

    total = len(items)
    if total >= 20:
        doc_freq = Counter()
        for it in items:
            doc_freq.update(it["tokens"])
        too_common = {t for t, c in doc_freq.items() if c / total > 0.25}
        for it in items:
            it["tokens"] -= too_common

    items.sort(key=lambda it: it["day"] or date_cls.min)
    delta = timedelta(days=window_days)
    max_span = timedelta(days=max(10, window_days * 3))
    clusters = []
    for it in items:
        matching = []
        for cl in clusters:
            if it["day"] and cl["min"] and cl["max"]:
                if it["day"] < cl["min"] - delta or it["day"] > cl["max"] + delta:
                    continue
                if max(it["day"], cl["max"]) - min(it["day"], cl["min"]) > max_span:
                    continue
            if any(titles_similar(it, m) for m in cl["members"]):
                matching.append(cl)
        if not matching:
            target = {"members": [], "min": None, "max": None}
            clusters.append(target)
        else:
            # запись похожа на несколько групп сразу: объединяем их в одну
            target = matching[0]
            for other in matching[1:]:
                target["members"].extend(other["members"])
                for key, pick in (("min", min), ("max", max)):
                    values = [v for v in (target[key], other[key]) if v]
                    target[key] = pick(values) if values else None
                clusters.remove(other)
        target["members"].append(it)
        if it["day"]:
            target["min"] = it["day"] if not target["min"] else min(target["min"], it["day"])
            target["max"] = it["day"] if not target["max"] else max(target["max"], it["day"])

    events = []
    for cl in clusters:
        members = sorted(cl["members"], key=lambda m: m["day"] or date_cls.min)
        recs = [m["rec"] for m in members]
        sources = Counter(r.get("source_name") or r.get("domain") or "?" for r in recs)
        first = recs[0]
        title = strip_source_suffix(first["title"], first.get("source_name", "")) or first["title"]
        other_titles = []
        for r in recs[1:]:
            t = strip_source_suffix(r["title"], r.get("source_name", "")) or r["title"]
            if t != title and t not in other_titles:
                other_titles.append(t)
            if len(other_titles) >= 3:
                break
        events.append({
            "date_first": cl["min"].isoformat() if cl["min"] else None,
            "date_last": cl["max"].isoformat() if cl["max"] else None,
            "title": title,
            "records_count": len(recs),
            "sources_count": len(sources),
            "sources": [name for name, _ in sources.most_common(8)],
            "numbers_in_titles": extract_numbers(" . ".join(r["title"] for r in recs)),
            "numbers_detail": extract_numbers_detail(" . ".join(r["title"] for r in recs)),
            "other_titles": other_titles,
            "theme": None,
            "refs": [
                {"source": r.get("source_name", ""), "day": fmt_day(str(r.get("published_at") or "")[:8]),
                 "title": r["title"], "url": r["url"], "record_id": r["record_id"],
                 **({"full_text": r["full_text"][:FULLTEXT_MAX_CHARS]} if r.get("full_text") else {})}
                for r in sorted(recs, key=lambda r: not r.get("full_text"))[:8]
            ],
            "fulltext": None,
        })

    events.sort(key=lambda e: (e["sources_count"], e["records_count"], e["date_last"] or ""),
                reverse=True)
    for index, event in enumerate(events, 1):
        event["event_id"] = f"E{index:02d}"
    return events
