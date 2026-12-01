"""
fulltext.py: полный текст статей для самых важных событий и ручные материалы.

attach_fulltext(events, top_n, ...): для top_n событий ищет текст статьи и кладёт результат в event["fulltext"]
({"status": "ok", url, source, chars, text, facts, numbers_detail, quotes} или {"status": "failed", attempts}).
Порядок обработки: сначала события из именованных тем (не «Прочее»), у которых есть текст в ленте или прямая ссылка,
потом остальные. Для события берётся текст из RSS-ленты, если он есть; иначе до 4 ссылок: прямые раньше ссылок
Google News; PDF пропускаются; страница принимается, только если из неё извлёкся текст со словами темы.
Ссылки Google News: старые раскрываются офлайн, новые только онлайн и только с флагом resolve_gnews:
не больше GNEWS_DECODE_MAX за запуск, не больше 2 попыток на событие, пауза GNEWS_DECODE_PAUSE, после первого
ответа 429 онлайн-раскрытие до конца запуска останавливается (Google блокирует адрес на часы).
Возвращает (сводка по причинам, журнал отказов).

load_manual_docs(folder): файлы .txt и .md из папки manual_texts (то, что скрипт не смог скачать), в пакет и проверку
достаточности данных.

Поведение совпадает с v20; это проверяет tests/test_fulltext.py.
"""

import time

from collections import Counter
from pathlib import Path

from common import ARTICLE_UA, request_text
from filters import ALL_EVENTS_THEME, OTHER_THEME, on_topic
from sources.google_news import (GNEWS_DECODE_MAX, GNEWS_DECODE_PAUSE, _is_429, decode_gnews_offline,
                                 decode_gnews_online, is_google_news_link)
from sources.rss import FEED_FULLTEXT_MIN
from textparse import (extract_article_text, extract_facts, extract_numbers, extract_numbers_detail,
                       extract_quotes)

ARTICLE_PAUSE = 1.0        # пауза перед запросом статьи, секунды
CANDIDATES_PER_EVENT = 4   # сколько ссылок события пробуем
ONLINE_DECODE_PER_EVENT = 2
MANUAL_DOC_MIN_CHARS = 50
MANUAL_DOC_MAX_CHARS = 12000


def _has_direct_url(event):
    return any(not is_google_news_link(r["url"]) for r in event["refs"])


def _feed_ref(event):
    for ref in event["refs"]:
        if len(ref.get("full_text") or "") >= FEED_FULLTEXT_MIN:
            return ref
    return None


def _ok_result(url, source, text, topic_terms):
    return {"status": "ok", "url": url, "source": source, "chars": len(text), "text": text,
            "facts": extract_facts(text, limit=6, prefer=topic_terms),
            "numbers_detail": extract_numbers_detail(text, limit=8),
            "quotes": extract_quotes(text)}


def attach_fulltext(events, top_n, resolve_gnews=False, topic_terms=None):
    """Пытается получить полный текст для top_n событий (подробности в описании модуля).
    Возвращает (сводка, журнал отказов)."""
    summary, log = Counter(), []
    if top_n <= 0:
        return summary, log
    state = {"used": 0, "blocked": False}

    def priority(item):
        index, event = item
        named = event.get("theme") not in (OTHER_THEME, ALL_EVENTS_THEME, None)
        ready = _feed_ref(event) is not None or _has_direct_url(event)
        return (0 if named else 1, 0 if ready else 1, index)

    queue = [event for _, event in sorted(enumerate(events), key=priority)][:top_n]
    for event in queue:
        attempts = []
        result = None
        feed = _feed_ref(event)
        if feed:
            result = _ok_result(feed["url"], feed["source"], feed["full_text"], topic_terms)
        candidates = sorted(event["refs"], key=lambda r: is_google_news_link(r["url"]))
        event_online = 0
        for ref in ([] if result else candidates[:CANDIDATES_PER_EVENT]):
            url = ref["url"]
            if is_google_news_link(url):
                resolved = decode_gnews_offline(url)
                reason = None
                if not resolved:
                    if not resolve_gnews:
                        reason = "gnews_flag_off: флаг --resolve-gnews не задан"
                    elif state["blocked"]:
                        reason = "gnews_online_stopped: Google вернул 429, раскрытие остановлено"
                    elif state["used"] >= GNEWS_DECODE_MAX:
                        reason = f"gnews_online_limit: достигнут предел {GNEWS_DECODE_MAX} раскрытий за запуск"
                    elif event_online >= ONLINE_DECODE_PER_EVENT:
                        reason = "gnews_online_skipped: уже 2 попытки для этого события"
                    else:
                        state["used"] += 1
                        event_online += 1
                        time.sleep(GNEWS_DECODE_PAUSE)
                        resolved, diag = decode_gnews_online(url)
                        if not resolved and _is_429(diag):
                            state["blocked"] = True
                        if not resolved:
                            reason = "gnews_online_failed: " + str((diag or {}).get("error") or "причина неизвестна")[:140]
                if not resolved:
                    attempts.append(reason or "gnews_unresolved")
                    log.append(f"{event['event_id']} [{ref['source']}]: {attempts[-1]}")
                    continue
                url = resolved
            if url.lower().split("?")[0].endswith(".pdf"):
                attempts.append("pdf_skipped")
                continue
            time.sleep(ARTICLE_PAUSE)
            raw, diag = request_text(url, retries=2, timeout=25, user_agent=ARTICLE_UA)
            if not raw:
                attempts.append(f"fetch_failed: HTTP {diag.get('status') or '-'} {str(diag.get('error') or '')[:80]}")
                log.append(f"{event['event_id']} [{ref['source']}] {url[:80]}: {attempts[-1]}")
                continue
            text = extract_article_text(raw)
            if not text:
                attempts.append("no_text_extracted")
                log.append(f"{event['event_id']} [{ref['source']}] {url[:80]}: no_text_extracted")
                continue
            if not on_topic(text, topic_terms):
                attempts.append("text_off_topic: в тексте нет слов темы")
                log.append(f"{event['event_id']} [{ref['source']}] {url[:80]}: text_off_topic")
                continue
            result = _ok_result(url, ref["source"], text, topic_terms)
            break
        if result is None:
            result = {"status": "failed", "attempts": attempts or ["no_candidates"]}
        event["fulltext"] = result
        summary["ok" if result["status"] == "ok" else "failed"] += 1
        for reason in result.get("attempts", []):
            summary[reason.split(":")[0]] += 1
    return summary, log


# ---------------- РУЧНЫЕ МАТЕРИАЛЫ ----------------

def load_manual_docs(folder):
    """Файлы .txt и .md из папки: ключевые документы, которые скрипт не смог скачать
    (отчёты агентств, выдержки из первоисточников). Попадают в пакет и в проверку достаточности."""
    docs = []
    if not folder:
        return docs
    path = Path(folder)
    if not path.is_dir():
        return docs
    for file in sorted(path.iterdir()):
        if file.suffix.lower() not in (".txt", ".md"):
            continue
        try:
            text = file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if len(text) < MANUAL_DOC_MIN_CHARS:
            continue
        docs.append({"name": file.name, "label": "файл " + file.name, "chars": len(text),
                     "text": text[:MANUAL_DOC_MAX_CHARS],
                     "facts": extract_facts(text, limit=8),
                     "numbers": extract_numbers(text, limit=12)})
    return docs
