"""
textparse.py: разбор текста: полный текст страницы, числа с единицами (и с фрагментом вокруг), факты (предложения с числами), цитаты
и сборка «документа» (первоисточника) для пакета ИИ. Не ходит в сеть и не зависит от источников.

Поведение функций совпадает с v20 (tests/test_textparse.py сверяет результаты).
Числа: автоматический поиск даёт кандидатов для проверки, а не подтверждённые факты.
"""

import re

from html.parser import HTMLParser


FULLTEXT_MAX_CHARS = 8000          # статьи
OFFICIAL_PAGE_MAX_CHARS = 20000    # официальные страницы (шорт-листы и т.п.) берём длиннее статей


# ---------------- ЧИСЛА И ФАКТЫ ----------------

# Единицы чисел: нейтральный общий набор без привязки к теме. После единицы стоит граница слова:
# «5 mirrorless» не даёт «5 m», «100 mm» не даёт «100 m».
_UNITS = (r"%|percent|per cent|USD|EUR|dollars?|euros?|руб\.?|рублей|"
          r"liters?|litres?|литр\w*|кг|kg|kilograms?|килограмм\w*|"
          r"pages?|страниц\w*|copies|экземпляр\w*|carats?|карат\w*|stars?|звезд\w*|звёзд\w*|"
          r"awards?|наград\w*|votes?|голос\w*|seats?|мест\w*|jobs?|рабочих мест|"
          r"users?|пользовател\w*|companies|компани\w*|"
          r"miles?|kilometers?|km|meters?|metres?")


_MULT = r"thousands?|millions?|billions?|тыс\.?|млн|млрд"


NUMBER_RE = re.compile(
    r"(?<![\d.,])("
    r"\d[\d.,]*\s?(?:" + _MULT + r")(?!\w)(?:\s?(?:" + _UNITS + r")(?!\w))?"
    r"|\d[\d.,]*\s?(?:" + _UNITS + r")(?!\w)"
    r"|[$€£₾]\s?\d[\d.,]*(?:\s?(?:" + _MULT + r"|m|bn)(?!\w))?"
    r")",
    re.IGNORECASE,
)


FACT_RE = NUMBER_RE


_NUM_SPACING_RE = re.compile(r"(\d)\s+,\s+(\d)")


_THOUSANDS_RE = re.compile(r"(?<![\d.,])(\d{1,3})\s(\d{3})(?!\d)")


def _fix_number_spacing(text):
    """«113 , 5» (пробелы вокруг запятой, так пишет Sputnik) -> «113,5»;
    «12 000» (пробел как разделитель тысяч) -> «12,000»."""
    text = _NUM_SPACING_RE.sub(r"\1,\2", text or "")
    return _THOUSANDS_RE.sub(r"\1,\2", text)


def extract_numbers(text, limit=8):
    """Числа с единицами или множителями: 99.3%, 220 thousand units, $33M."""
    found = []
    for match in NUMBER_RE.finditer(_fix_number_spacing(text)):
        value = re.sub(r"\s+", " ", match.group(1)).strip(" .,;")
        if value and value not in found:
            found.append(value)
        if len(found) >= limit:
            break
    return found


def extract_numbers_detail(text, limit=8, width=60):
    """То же, что extract_numbers, но с исходным фрагментом вокруг числа: чтобы проверять единицу и смысл.
    Возвращает [{"value": ..., "context": ...}]."""
    fixed = _fix_number_spacing(text)
    found, seen = [], set()
    for match in NUMBER_RE.finditer(fixed):
        value = re.sub(r"\s+", " ", match.group(1)).strip(" .,;")
        if not value or value in seen:
            continue
        seen.add(value)
        context = re.sub(r"\s+", " ", fixed[max(0, match.start() - width): match.end() + width]).strip()
        found.append({"value": value, "context": context})
        if len(found) >= limit:
            break
    return found


def _clean_for_facts(text):
    """Убирает ссылки и подписи вида pic.twitter.com/..., склеивает переносы строк."""
    text = re.sub(r"https?://\S+|pic\.twitter\.com/\S+", " ", text or "")
    return re.sub(r"\s*\n\s*", " ", text)


def extract_facts(text, limit=6, prefer=None):
    """Предложения, в которых есть число с единицей измерения. Если задан prefer (слова темы),
    сначала берутся предложения, где эти слова есть."""
    found, seen = [], set()
    for sentence in re.split(r"(?<=[.!?])\s+", _clean_for_facts(text)):
        sentence = sentence.strip()
        if 15 <= len(sentence) and FACT_RE.search(sentence):
            sentence = sentence[:300]
            key = sentence.lower()
            if key not in seen:
                seen.add(key)
                found.append(sentence)
        if len(found) >= limit * 6:
            break
    if prefer:
        terms = [t.lower() for t in prefer]
        found.sort(key=lambda s: not any(t in s.lower() for t in terms))
    return found[:limit]


# ---------------- ЦИТАТЫ ----------------

# Только парные кавычки; цитата должна начинаться с заглавной буквы или цифры,
# иначе путаются закрывающая и открывающая кавычки соседних фраз.
QUOTE_RE = re.compile(
    r"“([A-ZА-ЯЁ0-9][^”\n]{39,299})”"
    r"|«([A-ZА-ЯЁ0-9][^»\n]{39,299})»"
    r"|\"([A-ZА-ЯЁ0-9][^\"\n]{39,299})\""
)


def extract_quotes(text, limit=3):
    """Цитаты в парных кавычках длиной от 40 до 300 знаков (кандидаты для проверки, не подтверждённые слова)."""
    quotes = []
    for match in QUOTE_RE.finditer(text or ""):
        value = next((g for g in match.groups() if g), "").strip()
        if value and value not in quotes:
            quotes.append(value)
        if len(quotes) >= limit:
            break
    return quotes


# ---------------- ПОЛНЫЙ ТЕКСТ СТРАНИЦЫ ----------------


class ArticleTextParser(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "aside",
                 "header", "form", "svg", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_paragraph = False
        self.buffer = []
        self.paragraphs = []
        self.blocks = []  # запасной вариант: текст вне абзацев <p>

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
        elif tag == "p" and self.skip_depth == 0:
            self.in_paragraph = True
            self.buffer = []

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
        elif tag == "p" and self.in_paragraph:
            self.in_paragraph = False
            text = re.sub(r"\s+", " ", " ".join(self.buffer)).strip()
            if len(text) >= 40:
                self.paragraphs.append(text)
            self.buffer = []

    def handle_data(self, data):
        if self.skip_depth:
            return
        if self.in_paragraph:
            self.buffer.append(data)
            return
        chunk = re.sub(r"\s+", " ", data).strip()
        if len(chunk) >= 60:
            self.blocks.append(chunk)


def extract_article_text(raw_html, limit=None):
    """Текст абзацев страницы. Если абзацев <p> мало, берёт крупные текстовые блоки
    (запасной разбор для сайтов с другой вёрсткой). Меньше 300 символов считаем
    отсутствием текста (пейвол, скрипты, заглушка)."""
    parser = ArticleTextParser()
    try:
        parser.feed(raw_html or "")
    except Exception:
        return ""

    def join_unique(parts):
        seen, unique = set(), []
        for part in parts:
            if part not in seen:
                seen.add(part)
                unique.append(part)
        return "\n".join(unique)

    text = join_unique(parser.paragraphs)
    if len(text) < 300:
        text = join_unique(parser.blocks)
    return text[:(limit or FULLTEXT_MAX_CHARS)] if len(text) >= 300 else ""

# ---------------- ДОКУМЕНТ (ПЕРВОИСТОЧНИК) ----------------
# Документ: словарь {label, name, url, date, kind, text, facts, numbers}. Его возвращают источники
# в SourceResult.documents (страницы премий, Federal Register и т.п.).

def make_document(label, name, url, date, text, kind, prefer=None):
    text = (text or "").strip()
    return {"label": label, "name": name, "url": url, "date": date, "kind": kind,
            "text": text[:OFFICIAL_PAGE_MAX_CHARS], "facts": extract_facts(text, limit=6, prefer=prefer),
            "numbers": extract_numbers(text, limit=10)}
