"""
ai_pack.py: пакет для ИИ: один текстовый файл, который загружается в нейросеть вместе с вопросом.
В нём: инструкция (AI_PROMPT), паспорт прогноза, достаточность данных, динамика тем, запросы, дополнительные
источники (первоисточники, расписание, рынки прогнозов), события по темам и ручные материалы.

select_pack_events выбирает события: не больше per_theme на тему плюс все события, на которые ссылается блок
достаточности, всего не больше limit. Остальные события остаются в JSON-отчёте. Числа и факты в пакете найдены
скриптом автоматически и помечены «проверять».

Поведение совпадает с v20 (tests/test_ai_pack.py сверяет получившиеся файлы).
"""

import re

from analysis import other_terms_lines, sufficiency_lines, theme_trend_lines
from filters import OTHER_THEME
from sources.google_news import is_google_news_link

OFFICIAL_PACK_CHARS = 3500        # сколько знаков страницы показывать в пакете для ИИ


AI_PROMPT = """ЗАДАЧА
Ты помогаешь сделать смысловую выжимку по автоматически собранным публикациям.
Ниже: паспорт прогноза, блок «достаточность данных», события по темам и (если есть) ручные материалы.
Публикации об одном событии скрипт склеил автоматически; склейка неидеальна, поэтому один сюжет
может быть разбит на несколько событий внутри темы или повторяться на разных языках.

ПРАВИЛА (обязательные)
1. Используй только данные из этого файла. Свои знания о теме не добавляй.
2. Каждое утверждение сопровождай ссылкой на событие в квадратных скобках, например [E03].
3. Помечай тип каждого утверждения: ФАКТ, ЗАЯВЛЕНИЕ (укажи, чьё), МНЕНИЕ, ПРОГНОЗ.
4. Если событие подтверждено только заголовками, пиши «по заголовку» и не додумывай подробности.
5. Не придумывай числа. Числа найдены скриптом автоматически: сверяй их с заголовком события.
6. Если источники противоречат друг другу, покажи оба варианта.
7. Ссылок на статьи в этом файле нет, открывать их не нужно.
8. Блок «достаточность данных» построен на совпадении слов из паспорта и не доказывает факт: скрипт не
   отличает «выполнено» от «планируется». Проверь приведённые предложения: если они говорят о планах,
   ожиданиях или прошлых демонстрациях, а не о выполнении пункта, так и напиши.
   Пункты со статусом «найдено только в сторонних источниках, не засчитано» не считай подтверждёнными:
   пиши «косвенные признаки» или «данных нет».
9. Блок «оценки рынков прогнозов» это мнения участников рынка. Используй их только как ориентир для
   сравнения, не как свидетельство.
10. Первоисточники (документы регуляторов, официальные страницы, расписание запусков) важнее пересказов
    в СМИ. При расхождении покажи оба варианта. Даты в расписании запусков переносятся.
11. Блок «динамика тем по месяцам» посчитан скриптом по заголовкам. Утверждения о росте или падении
    темы основывай на нём (ссылайся как [динамика тем]), сравнивай доли, а не только штуки, и не делай
    вывода при пометке «мало данных». Числа в этом блоке не пересчитывай и не придумывай.
12. Блок «словарь тем: частые слова» служебный: он нужен для настройки паспорта, не используй его
    как факты о теме.

ФОРМАТ ОТВЕТА
1. Хронология по темам: дата, что произошло, метка, ссылка [E..]. Внутри темы объединяй события одного сюжета.
2. Что данные говорят по главному вопросу: по каждому пункту критерия разрешения написать «подтверждено в данных», «косвенные признаки» или «данных нет».
3. Противоречия и неясности.
4. Чего не хватает и какие первоисточники стоит проверить отдельно.
"""


def select_pack_events(events, theme_order, per_theme, must_show, total_limit):
    """Не больше per_theme событий на тему (по рангу), плюс все события, на которые ссылается
    блок достаточности. Возвращает (показанные события, сколько скрыто по каждой теме)."""
    by_theme = {}
    for index, event in enumerate(events):
        by_theme.setdefault(event.get("theme"), []).append((index, event))
    shown = []
    for theme in theme_order:
        group = by_theme.get(theme, [])
        for position, (index, event) in enumerate(group):
            if position < per_theme or event["event_id"] in must_show:
                shown.append((index, event))
    if len(shown) > total_limit:
        shown.sort(key=lambda pair: (pair[1]["event_id"] not in must_show, pair[0]))
        shown = shown[:total_limit]
    shown_ids = {event["event_id"] for _, event in shown}
    hidden = {theme: sum(1 for _, e in by_theme.get(theme, []) if e["event_id"] not in shown_ids)
              for theme in theme_order}
    return [event for _, event in sorted(shown, key=lambda pair: pair[0])], hidden


def _extras_lines(extras):
    """Блоки дополнительных источников: статус, первоисточники, расписание, рынки прогнозов."""
    lines = []
    status = extras.get("status") or []
    if status:
        lines += ["", "=" * 64, "СТАТУС ДОПОЛНИТЕЛЬНЫХ ИСТОЧНИКОВ"]
        lines += [f"- {name}: {text}" for name, text in status]

    docs = [d for d in extras.get("documents") or [] if d.get("kind") in ("regulator", "official")]
    if docs:
        lines += ["", "=" * 64,
                  "ДОКУМЕНТЫ РЕГУЛЯТОРОВ И ОФИЦИАЛЬНЫЕ СТРАНИЦЫ (первоисточники; важнее пересказов в СМИ)"]
        docs.sort(key=lambda d: d.get("date") or "", reverse=True)
        for doc in docs[:25]:
            head = f"- [{doc['label']}] {doc['name']}"
            if doc.get("agency"):
                head += f" ({doc['agency']})"
            lines.append(head)
            lines.append(f"    {doc['url']}")
            if doc["kind"] == "regulator":
                abstract = doc["text"][len(doc["name"]) + 2:].strip()
                if abstract:
                    lines.append(f"    Аннотация: {abstract[:400]}")
            else:
                if doc.get("facts"):
                    lines.append("    Числа и факты (автоизвлечение, проверять):")
                    lines.extend(f"     - {fact}" for fact in doc["facts"][:4])
                lines.append("    Текст страницы: " + re.sub(r"\s+", " ", doc["text"])[:OFFICIAL_PACK_CHARS])

    schedule = extras.get("schedule") or []
    if schedule:
        lines += ["", "=" * 64,
                  "РАСПИСАНИЕ И СТАТУСЫ ЗАПУСКОВ (Launch Library 2; даты в календаре переносятся)"]
        for row in schedule[-24:]:
            lines.append(f"- {row['date']} | {row['kind']} | {row['name']} | статус: {row['status']}")
            if row.get("description"):
                lines.append(f"    {row['description'][:220]}")

    markets = extras.get("markets") or []
    if markets:
        lines += ["", "=" * 64,
                  "ОЦЕНКИ РЫНКОВ ПРОГНОЗОВ (мнения участников рынка, не факты и не свидетельства)"]
        markets = sorted(markets, key=lambda m: float(m.get("volume") or 0), reverse=True)
        for market in markets[:14]:
            probability = market.get("probability")
            p_text = f"{probability * 100:.0f}%" if isinstance(probability, (int, float)) else "н/д"
            tail = f", закрытие {market['close']}" if market.get("close") else ""
            if market.get("volume"):
                tail += f", объём {float(market['volume']):.0f}"
            if market.get("resolved"):
                tail += f", РЫНОК ЗАКРЫТ ({market.get('resolution') or 'итог не указан'})"
            lines.append(f"- {market['source']}: «{market['question']}», вероятность {p_text}{tail}")
    return lines


def write_ai_pack(path, passport, events, topic, days, limit, fulltext_summary,
                  theme_names=None, sufficiency=None, manual_docs=None, query_lines=None,
                  per_theme=12, must_show=None, extras=None, trend=None, other_terms=None,
                  trusted=None, header_lines=None):
    lines = [AI_PROMPT]
    if header_lines:   # режим as_of: дата, на которую собраны данные, и правило про знания «из будущего»
        lines += ["=" * 64] + list(header_lines)
    lines += ["=" * 64, "ПАСПОРТ ПРОГНОЗА"]
    for key in ("forecast_question", "resolution_criterion", "deadline",
                "geography", "subject", "verification_source"):
        lines.append(f"{key}: {passport.get(key, '')}")
    for key in ("evidence_for", "evidence_against"):
        if passport.get(key):
            lines.append(f"{key}: {'; '.join(passport[key])}")
    if passport.get("historical_reference_group"):
        lines.append(f"historical_reference_group: {passport['historical_reference_group']}")

    if sufficiency:
        lines += ["", "=" * 64,
                  "ДОСТАТОЧНОСТЬ ДАННЫХ ДЛЯ ОТВЕТА НА ВОПРОС "
                  "(совпадение слов из паспорта; это не доказательство факта, проверяй предложения)"]
        if trusted:
            lines.append("Засчитываются только тексты с доменов из verification_source: " + ", ".join(trusted)
                         + ". Совпадения в других источниках помечены «сторонний источник» и не засчитаны.")
        lines += sufficiency_lines(sufficiency)
    if trend:
        lines += ["", "=" * 64] + theme_trend_lines(trend)
    if other_terms and other_terms_lines(other_terms):
        lines += ["", "=" * 64] + other_terms_lines(other_terms)

    if query_lines:
        lines += ["", "=" * 64, "ЗАПРОСЫ, ПО КОТОРЫМ СОБРАНЫ ДАННЫЕ"]
        lines += query_lines

    if extras:
        lines += _extras_lines(extras)

    order = list(theme_names or [])
    for extra in (OTHER_THEME, "Все события"):
        if any(e.get("theme") == extra for e in events):
            order.append(extra)
    shown, hidden = select_pack_events(events, order, per_theme, set(must_show or []), limit)

    lines += ["", "=" * 64,
              f"СОБЫТИЯ ИЗ НОВОСТЕЙ (период {days} дн.; показано {len(shown)} из {len(events)}: до {per_theme} на тему "
              "по числу источников и все события из блока достаточности; остальные есть в JSON-отчёте)"]
    if fulltext_summary:
        lines.append("Получение полного текста: " + ", ".join(
            f"{k}: {v}" for k, v in sorted(fulltext_summary.items())))

    for theme in order:
        group = [e for e in shown if e.get("theme") == theme]
        if not group:
            continue
        group.sort(key=lambda e: e["date_first"] or "")
        total = len(group) + hidden.get(theme, 0)
        lines += ["", f"=== ТЕМА: {theme} (показано {len(group)} из {total}) ===", ""]
        for event in group:
            span = event["date_first"] or "?"
            if event["date_last"] and event["date_last"] != event["date_first"]:
                span += f" … {event['date_last']}"
            lines.append(f"[{event['event_id']}] {span} | источников: {event['sources_count']} "
                         f"| публикаций: {event['records_count']}")
            lines.append(f"  Заголовок: {event['title']}")
            if event.get("other_titles"):
                lines.append("  Другие заголовки: " + " | ".join(event["other_titles"]))
            lines.append(f"  Источники: {', '.join(event['sources'])}")
            full = event.get("fulltext") or {}
            if full.get("status") == "ok":
                if full.get("facts"):
                    lines.append("  Числа и факты из текста статьи (автоизвлечение, проверять):")
                    lines.extend(f"   - {fact}" for fact in full["facts"][:5])
                if full.get("quotes"):
                    lines.append("  Цитаты из текста:")
                    lines.extend(f"   - «{quote}»" for quote in full["quotes"][:2])
                lines.append(f"  Полный текст получен: {full['source']} ({full['chars']} знаков)")
            elif event.get("numbers_in_titles"):
                lines.append("  Числа в заголовках: " + "; ".join(event["numbers_in_titles"]))
            direct = [r["url"] for r in event["refs"] if not is_google_news_link(r["url"])]
            if direct:
                lines.append("  Ссылка: " + direct[0])
            lines.append("")
        if hidden.get(theme):
            lines += [f"  … ещё {hidden[theme]} событий этой темы не показаны (есть в JSON-отчёте)", ""]

    if manual_docs:
        lines += ["", "=" * 64, "РУЧНЫЕ МАТЕРИАЛЫ (файлы, добавленные вручную; это первоисточники, не заголовки)"]
        for doc in manual_docs:
            lines += ["", f"--- {doc['name']} ({doc['chars']} знаков) ---"]
            if doc["facts"]:
                lines.append("Числа и факты (автоизвлечение, проверять):")
                lines.extend(f" - {fact}" for fact in doc["facts"][:8])
            lines += ["Начало текста:", doc["text"][:2500]]
        lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
