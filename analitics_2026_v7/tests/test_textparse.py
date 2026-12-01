"""
Тесты textparse.py. Запуск из папки TrendCollector:  python tests\\test_textparse.py
Сверяют разбор текста, числа, факты и документ с trend_collector_v20.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import Checker, ROOT, load_v20  # noqa: E402
import textparse  # noqa: E402

v20 = load_v20()
t = Checker()

PARA = "This is a long paragraph about the 2026 shortlist for the award, with 6 books and $2,499 prices. " * 3
HTML_ARTICLE = f"<html><head><title>Test</title><script>var x = 1;</script></head><body><nav>Menu menu menu menu menu menu menu menu menu menu menu menu</nav><p>{PARA}</p><p>Short.</p><p>{PARA} Second.</p><footer>Footer footer footer footer footer footer footer footer footer</footer></body></html>"
HTML_BLOCKS = "<html><body><div>" + ("Block of text outside paragraphs with enough length to pass the sixty char limit. " * 6) + "</div><div>" + ("Another large block that is also long enough for the fallback parser to take. " * 4) + "</div></body></html>"
HTML_SHORT = "<html><body><p>Too short page text for the three hundred symbols threshold.</p></body></html>"
HTML_JS = "<html><body><div id='app'></div><script>window.app = 1;</script></body></html>"
HTML_BROKEN = "<html><body><p>Unclosed paragraph " + ("text " * 80) + "<div><p>Another " + ("more " * 60)
HTML_CASES = {"article": HTML_ARTICLE, "blocks": HTML_BLOCKS, "short": HTML_SHORT, "js": HTML_JS, "broken": HTML_BROKEN, "empty": "", "none": None}

print("== extract_article_text")
for name, html in HTML_CASES.items():
    for limit in (None, 100, 20000):
        t.check(f"{name} limit={limit}", textparse.extract_article_text(html, limit=limit), v20.extract_article_text(html, limit=limit))
t.check("article: ограничение по знакам", len(textparse.extract_article_text(HTML_ARTICLE, limit=100)) <= 100, True)
t.check("short: меньше 300 знаков даёт пустую строку", textparse.extract_article_text(HTML_SHORT), "")
t.check("nav и footer не попадают в текст", "Menu" in textparse.extract_article_text(HTML_ARTICLE), False)

print("== числа и факты")
NUM_TEXTS = [
    "Prices rose 12% to $2,499 in 2026.", "$300M deal and 300 million dollars", "5 mirrorless cameras and 100 mm lens, 45 MP",
    "450 pages novel, 12,000 copies sold, 4.5 stars, 5 awards", "Output was 12 000 units; share 113 , 5 percent",
    "5 тыс. экземпляров и 3 млн рублей", "launched 2 years ago, 10 members", "$1.5 billion", "", None, "no numbers here",
    "99.3% of 220 thousand users; €33M; £5 bn", "Tonnes and bottles are not units now: 5 tonnes, 10 bottles",
]
for text in NUM_TEXTS:
    t.check(f"extract_numbers {str(text)[:35]!r}", textparse.extract_numbers(text), v20.extract_numbers(text))
    t.check(f"extract_numbers limit=2 {str(text)[:35]!r}", textparse.extract_numbers(text, limit=2), v20.extract_numbers(text, limit=2))
t.check("NUMBER_RE совпадает с v20", textparse.NUMBER_RE.pattern, v20.NUMBER_RE.pattern)
FACT_TEXTS = [PARA, "A sentence about the camera. It sold 450 pages in 2026! Prices rose 12% in Q3. Another $33M deal was signed. See https://example.com/x for 99% more.",
              "Short 5%. " * 10, "Sentence one has 5 awards.\nSentence two\nhas 10 votes. pic.twitter.com/abc 12%"]
for text in FACT_TEXTS:
    for prefer in (None, ["camera"], ["Camera", "deal"], []):
        t.check(f"extract_facts prefer={prefer} {text[:30]!r}", textparse.extract_facts(text, limit=4, prefer=prefer), v20.extract_facts(text, limit=4, prefer=prefer))

print("== реальные заголовки")
titles = [x for x in (ROOT / "tests" / "data" / "sample_titles.txt").read_text(encoding="utf-8").splitlines() if x.strip()]
for title in titles:
    t.check(f"numbers {title[:40]!r}", textparse.extract_numbers(title), v20.extract_numbers(title))
    t.check(f"facts {title[:40]!r}", textparse.extract_facts(title + ".", limit=3), v20.extract_facts(title + ".", limit=3))
print(f"  заголовков: {len(titles)}")

print("== документ")
for text in (PARA, "", "Plain text without numbers at all.", FACT_TEXTS[1]):
    for prefer in (None, ["camera"]):
        t.check(f"make_document {text[:25]!r} prefer={prefer}",
                textparse.make_document("Метка", "Название", "https://x.org/p", "20261120", text, "official", prefer),
                v20._doc("Метка", "Название", "https://x.org/p", "20261120", text, "official", prefer))
doc = textparse.make_document("l", "n", "u", "", "x" * 30000, "official")
t.check("make_document режет текст до 20000", len(doc["text"]), 20000)
t.check("константы совпадают с v20", (textparse.FULLTEXT_MAX_CHARS, textparse.OFFICIAL_PAGE_MAX_CHARS),
        (v20.FULLTEXT_MAX_CHARS, v20.OFFICIAL_PAGE_MAX_CHARS))
t.finish()
