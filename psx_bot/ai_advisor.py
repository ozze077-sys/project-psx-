"""Second opinion from Gemini on each signal (reads key from GEMINI_API_KEY env var)."""
import json
import os
import time

import requests

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def review(sig, quote, history, cfg) -> dict | None:
    key = os.getenv("GEMINI_API_KEY")
    ai = cfg.get("ai") or {}
    if not key or not ai.get("enabled", True):
        return None

    close = history["close"]
    facts = {
        "symbol": sig.symbol,
        "price": sig.price,
        "pe_ttm": quote.get("pe"),
        "change_1y_pct": quote.get("change_1y_pct"),
        "ytd_pct": quote.get("ytd_pct"),
        "range_52w": quote.get("range_52w"),
        "return_1m_pct": round((close.iloc[-1] / close.iloc[-21] - 1) * 100, 2) if len(close) > 21 else None,
        "return_6m_pct": round((close.iloc[-1] / close.iloc[-126] - 1) * 100, 2) if len(close) > 126 else None,
        "rule_signal": sig.action,
        "rule_score": sig.score,
        "rule_reasons": sig.reasons,
        "held_position": (cfg.get("positions") or {}).get(sig.symbol),
    }
    prompt = (
        "You are a cautious equity analyst for the Pakistan Stock Exchange (PSX). "
        "Given these facts about one stock, give a second opinion on the rule-based signal. "
        "Only use the facts given; do not invent news or numbers. "
        'Reply as JSON: {"verdict": "BUY|SELL|HOLD", "confidence": 0-100, '
        '"summary": "<= 2 sentences", "risks": ["..."]}\n\n' + json.dumps(facts)
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    models = [ai.get("model", "gemini-flash-lite-latest"), ai.get("fallback_model", "gemini-flash-latest")]
    err = None
    for attempt in range(4):  # retry on overload (429/503), switching to the fallback model
        model = models[min(attempt // 2, 1)]
        try:
            r = requests.post(URL.format(model=model), headers={"x-goog-api-key": key},
                              json=body, timeout=120)
            if r.status_code in (429, 500, 503):
                err = f"{r.status_code} from {model}"
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
        except Exception as e:
            err = str(e)
            break
    return {"verdict": "?", "confidence": 0, "summary": f"Gemini unavailable ({err})", "risks": []}
