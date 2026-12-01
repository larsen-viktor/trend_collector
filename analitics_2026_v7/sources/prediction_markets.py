"""
sources/prediction_markets.py: рынки прогнозов Manifold и Polymarket (открытые API без ключа).

Что отдаёт: markets, строки {source, question, probability, close, resolved, resolution, volume, url}.
Это оценки участников рынка, а не факты: в отчётах они подаются как сигнал рядом с данными. Записей (records)
не создаёт. Вопрос рынка принимается, только если в нём есть слово темы (ctx.topic_terms); без слов темы берутся все.
Дубли внутри источника убираются по тексту вопроса. Вероятность Polymarket берётся из исхода «Yes» (если исхода нет, None).

Паспорт: prediction_markets = ["фраза для поиска", ...]. Контракт: collect(ctx) -> SourceResult;
фразы читаются из ctx.config["phrases"].
"""

import json
import time
import urllib.parse

from datetime import datetime, timezone

from common import SourceResult, request_json
from filters import term_matches

NAME = "prediction_markets"

MANIFOLD_URL = "https://api.manifold.markets/v0/search-markets?term="
POLYMARKET_URL = "https://gamma-api.polymarket.com/public-search?q="
REQUEST_PAUSE = 1.0   # пауза после каждого запроса, секунды


def _json_list(value):
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def collect_prediction_markets(phrases, topic_terms):
    markets, status, seen_markets = [], [], set()
    for phrase in phrases:
        url = MANIFOLD_URL + urllib.parse.quote(phrase) + "&limit=10"
        data, diag = request_json(url, retries=2)
        time.sleep(REQUEST_PAUSE)
        if not isinstance(data, list):
            status.append((f"Manifold «{phrase}»", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
        else:
            kept = 0
            for item in data:
                question = item.get("question", "")
                if topic_terms and not any(term_matches(question, t) for t in topic_terms):
                    continue
                if ("Manifold", question) in seen_markets:
                    continue
                seen_markets.add(("Manifold", question))
                close = item.get("closeTime")
                markets.append({
                    "source": "Manifold", "question": question,
                    "probability": item.get("probability"),
                    "close": datetime.fromtimestamp(close / 1000, tz=timezone.utc).date().isoformat() if close else "",
                    "resolved": bool(item.get("isResolved")), "resolution": item.get("resolution", ""),
                    "volume": item.get("volume"), "url": item.get("url", ""),
                })
                kept += 1
            status.append((f"Manifold «{phrase}»", f"ok: найдено {len(data)}, по теме {kept}"))
        url = POLYMARKET_URL + urllib.parse.quote(phrase) + "&limit_per_type=5"
        data, diag = request_json(url, retries=2)
        time.sleep(REQUEST_PAUSE)
        if not isinstance(data, dict) or "events" not in data:
            status.append((f"Polymarket «{phrase}»", f"ошибка: HTTP {diag.get('status')} {str(diag.get('error') or '')[:80]}"))
            continue
        kept = 0
        for event in data.get("events") or []:
            for market in event.get("markets") or []:
                question = market.get("question") or event.get("title", "")
                if topic_terms and not any(term_matches(question, t) for t in topic_terms):
                    continue
                if ("Polymarket", question) in seen_markets:
                    continue
                seen_markets.add(("Polymarket", question))
                outcomes, prices = _json_list(market.get("outcomes")), _json_list(market.get("outcomePrices"))
                probability = None
                for name, price in zip(outcomes, prices):
                    if str(name).lower() == "yes":
                        try:
                            probability = float(price)
                        except (TypeError, ValueError):
                            probability = None
                markets.append({
                    "source": "Polymarket", "question": question, "probability": probability,
                    "close": str(market.get("endDate") or event.get("endDate") or "")[:10],
                    "resolved": bool(market.get("closed")), "resolution": "",
                    "volume": market.get("volume"),
                    "url": "https://polymarket.com/event/" + str(event.get("slug", "")),
                })
                kept += 1
        status.append((f"Polymarket «{phrase}»", f"ok: событий {len(data.get('events') or [])}, рынков по теме {kept}"))
    return markets, status


def collect(ctx):
    """Контракт источника: фразы из ctx.config["phrases"]; результат в markets и status."""
    phrases = [p for p in ctx.config.get("phrases") or [] if isinstance(p, str) and p.strip()]
    result = SourceResult()
    if not phrases:
        return result
    result.markets, result.status = collect_prediction_markets(phrases, ctx.topic_terms)
    return result
