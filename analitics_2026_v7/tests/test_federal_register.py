"""
tests/test_federal_register.py: sources/federal_register.py сверяется с trend_collector_v20.py на заглушке
ответов (без сети, без пауз): документы, статусы, адреса запросов, дубли между запросами, ошибки.
"""

import importlib.util
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common
from sources import federal_register as new

spec = importlib.util.spec_from_file_location("v20", next(p for p in (ROOT / "trend_collector_v20.py",
                                                                       ROOT.parent / "trend_collector_v20.py") if p.exists()))
v20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v20)

FROZEN = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

ITEM_A = {"title": "Tariffs on cameras", "abstract": "Duty raised to 25% on 1,200 imported cameras. Effect from May.",
          "document_number": "2026-0001", "publication_date": "2026-05-01", "html_url": "https://fr.gov/a",
          "type": "Rule", "agencies": [{"name": "Commerce"}, {"name": "Customs"}, "bad", {}]}
ITEM_B = {"title": "Notice B", "abstract": None, "document_number": None, "publication_date": "2026-06-02",
          "html_url": "https://fr.gov/b", "type": "Notice", "agencies": None}
ITEM_C = {"title": "Notice C", "abstract": "Plain text without numbers at all but long enough.",
          "document_number": "2026-0003", "publication_date": "2026-07-03", "html_url": "https://fr.gov/c",
          "type": "Proposed Rule", "agencies": []}

ANSWERS = {
    "cameras": {"results": [ITEM_A, ITEM_B]},
    "lenses": {"results": [ITEM_A, ITEM_C]},     # ITEM_A повторяется: должен отсеяться
    "nothing": {"results": []},
    "weird": {"count": 0},                       # нет ключа results
}

failures = checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
        print(f"  ОШИБКА: {name} {detail}")


class Stub:
    def __init__(self):
        self.calls = []

    def __call__(self, url, retries=3, contact_wiki=False):
        self.calls.append((url, retries, contact_wiki))
        term = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["conditions[term]"][0]
        if term in ANSWERS:
            return ANSWERS[term], {"status": 200, "error": None}
        return None, {"status": 503, "error": "Service Unavailable " * 10}


def run(module, queries, days, prefer):
    stub, sleeps = Stub(), []
    saved = (module.request_json, module.utc_now, module.time.sleep)
    module.request_json, module.utc_now, module.time.sleep = stub, (lambda: FROZEN), sleeps.append
    try:
        docs, status = (module.collect_federal_register(queries, days, prefer))
    finally:
        module.request_json, module.utc_now, module.time.sleep = saved
    return docs, status, stub.calls, sleeps


cases = [
    (["cameras"], 30, None),
    (["cameras", "lenses"], 90, ["camera", "lens"]),
    (["cameras", {"term": "lenses"}, {"term": ""}, {}, "", "nothing"], 400, ["tariff"]),
    (["down", "weird", "cameras"], 10, None),
    ([], 30, None),
]
for i, (queries, days, prefer) in enumerate(cases, 1):
    a, b = run(v20, queries, days, prefer), run(new, queries, days, prefer)
    for j, what in enumerate(("документы", "статусы", "запросы", "паузы")):
        check(f"случай {i}: {what}", a[j] == b[j], f"\n   v20: {a[j]}\n   new: {b[j]}")

docs, status, calls, sleeps = run(new, ["cameras", "lenses"], 90, ["camera"])
check("дубль ITEM_A отсеян", [d["label"] for d in docs] == ["FR 2026-05-01 2026-0001", "FR 2026-06-02 https://fr.gov/b",
                                                             "FR 2026-07-03 2026-0003"], str([d["label"] for d in docs]))
# как в v20: строки-не-словари пропускаются, а пустой словарь даёт пустое имя («Commerce, Customs, »)
check("agency как в v20", docs[0]["agency"] == "Commerce, Customs, ", repr(docs[0]["agency"]))
check("doc_type и kind", (docs[0]["doc_type"], docs[0]["kind"]) == ("Rule", "regulator"))
check("числа найдены", "25%" in docs[0]["numbers"], str(docs[0]["numbers"]))
check("окно не короче года", "publication_date%5D%5Bgte%5D=2025-11-20" in calls[0][0], calls[0][0])
check("окно длиннее года берётся как есть",
      "gte%5D=2025-10-16" in run(new, ["cameras"], 400, None)[2][0][0])
check("retries=2, без contact_wiki", all(c[1] == 2 and not c[2] for c in calls))
check("пауза после каждого запроса", sleeps == [new.REQUEST_PAUSE] * 2, str(sleeps))
check("текст ошибки обрезан", len(run(new, ["down"], 30, None)[1][0][1]) < 120)

print("federal_register: collect(ctx)")
res = new.collect(common.SourceContext(days=30, config={}))
check("без запросов пустой результат", not res.documents and not res.status)
saved = (new.request_json, new.utc_now, new.time.sleep)
new.request_json, new.utc_now, new.time.sleep = Stub(), (lambda: FROZEN), (lambda s: None)
try:
    res = new.collect(common.SourceContext(days=30, topic_terms=["camera"],
                                           config={"queries": ["cameras", "", None, "lenses"]}))
finally:
    new.request_json, new.utc_now, new.time.sleep = saved
check("collect: документы", len(res.documents) == 3 and not res.records)
check("collect: статусы", [s[0] for s in res.status] == ["Federal Register «cameras»", "Federal Register «lenses»"])
check("collect: as_dict", set(res.as_dict()) == {"records", "documents", "schedule", "markets", "status"})

print(f"\nПроверок: {checks}, ошибок: {failures}")
sys.exit(1 if failures else 0)
