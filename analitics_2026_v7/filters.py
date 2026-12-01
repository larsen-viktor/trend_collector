"""
filters.py: отбор по словам. Всё, что решает «эта публикация по теме или нет» и «к какой теме
она относится». Использует и ядро, и источники (разбор ленты и поиск вызывают эти функции).

Правило поиска слов (одно на все фильтры): термин ищется как начало слова или фразы.
Левая граница обязательна всегда: «mars» не находится в «Marsha», «ai» не находится в «said».
Правая граница ставится только у коротких терминов (до 4 знаков без пробелов): «war» не находится
в «warner». У длинных терминов правой границы нет, поэтому работают основы слов и множественное число:
«afrofuturis» находит Afrofuturism, «camera» находит cameras, «tariff» находит Tariffs.
Следствие для паспорта: короткие термины пишем в нужной форме («lens» не находит «lenses»,
нужны оба), длинные можно писать основой.

Поведение функций совпадает с v20; это проверяют tests/test_filters.py.
"""

import re


TERM_RIGHT_BOUNDARY_MAX_LEN = 4   # правая граница слова только у терминов не длиннее 4 знаков

OTHER_THEME = "Прочее"            # событие, которому не подошла ни одна тема паспорта
ALL_EVENTS_THEME = "Все события"  # если в паспорте нет тем


# ---------------- ПОИСК ТЕРМИНОВ ----------------

def term_matches(text, term):
    """Ищет термин как начало слова или фразы (правила см. в описании модуля)."""
    text = str(text or "")
    term = str(term or "").strip()
    if not term:
        return False
    body = r"\s+".join(re.escape(part) for part in re.split(r"\s+", term))
    short = len(re.sub(r"\s+", "", term)) <= TERM_RIGHT_BOUNDARY_MAX_LEN
    right = r"(?!\w)" if short and re.match(r"\w", term[-1]) else ""
    return re.search(r"(?<!\w)" + body + right, text, flags=re.IGNORECASE | re.UNICODE) is not None


def any_term_matches(text, terms):
    """True, если в тексте есть хотя бы один из терминов."""
    return any(term_matches(text, t) for t in terms or [])


# ---------------- ИСКЛЮЧЕНИЯ ----------------

def clean_exclude_terms(raw):
    return [t.strip() for t in (raw or []) if isinstance(t, str) and t.strip()]


def matches_exclude(exclude_terms, *fields):
    """Возвращает исключаемый термин при совпадении целого слова/фразы, иначе None."""
    if not exclude_terms:
        return None
    haystack = " ".join(str(f or "") for f in fields)
    for term in exclude_terms:
        if term and term_matches(haystack, term):
            return term
    return None


# ---------------- ОБЯЗАТЕЛЬНЫЕ СЛОВА (must_have) ----------------

def normalize_must_have(raw):
    """Приводит must_have из паспорта к списку групп.
    Плоский список строк = одна группа (достаточно любого слова).
    Вложенный список = отдельная группа; запись должна пройти КАЖДУЮ группу,
    в каждой группе достаточно любого слова (И между группами, ИЛИ внутри)."""
    flat, groups = [], []
    for item in raw or []:
        if isinstance(item, str) and item.strip():
            flat.append(item.strip())
        elif isinstance(item, list):
            group = [t.strip() for t in item if isinstance(t, str) and t.strip()]
            if group:
                groups.append(group)
    if flat:
        groups.insert(0, flat)
    return groups


def passes_must_have(groups, *fields):
    if not groups:
        return True
    haystack = " ".join(str(f or "") for f in fields)
    return all(any(term_matches(haystack, term) for term in group) for group in groups)


def on_topic(text, terms):
    """Текст принимается, только если в нём есть хотя бы одно слово темы (отсекает боковые панели
    и чужие статьи, которые запасной разбор страницы иногда принимает за текст)."""
    if not terms:
        return True
    return any(term_matches(text, t) for t in terms)


# ---------------- ТЕМЫ ----------------

def normalize_themes(raw):
    """themes из паспорта: словарь {название: [слова]} или список
    {"name": ..., "words": [...]}. Порядок важен: событие получает первую подошедшую тему."""
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        items = [(i.get("name"), i.get("words")) for i in raw if isinstance(i, dict)]
    else:
        return []
    themes = []
    for name, words in items:
        words = [w.strip() for w in (words or []) if isinstance(w, str) and w.strip()]
        if isinstance(name, str) and name.strip() and words:
            themes.append((name.strip(), words))
    return themes


def matching_themes(text, themes):
    """Названия всех тем, слова которых есть в тексте (публикация может входить в несколько тем)."""
    return [name for name, words in themes or [] if any(term_matches(text, w) for w in words)]


def theme_of(text, themes):
    """Одна тема по порядку паспорта: первая подошедшая, иначе «Прочее»; без тем: «Все события»."""
    if not themes:
        return ALL_EVENTS_THEME
    for name, words in themes:
        if any(term_matches(text, w) for w in words):
            return name
    return OTHER_THEME


def assign_themes(events, themes):
    """Ставит событию тему по словам в заголовках всех его публикаций."""
    for event in events:
        haystack = " ".join([event["title"]] + [r["title"] for r in event["refs"]])
        event["theme"] = theme_of(haystack, themes)
