"""AI second opinion on a stock: Groq + Gemini asked in parallel, answers combined and cached in SQLite.

Keys (Windows user variables): GROQ_API_KEY, GEMINI_API_KEY. Either one alone also works.
  Groq   - very fast (openai/gpt-oss-120b on Groq hardware)
  Gemini - Google's model, used as an independent second opinion
If both agree the verdict is that; if they disagree the verdict is HOLD and both views are shown.
"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"


def _facts(sig, quote, history, cfg):
    close = history["close"]
    return {
        "symbol": sig.symbol, "price": sig.price, "pe_ttm": quote.get("pe"),
        "change_1y_pct": quote.get("change_1y_pct"), "ytd_pct": quote.get("ytd_pct"),
        "range_52w": quote.get("range_52w"),
        "return_1m_pct": round((close.iloc[-1] / close.iloc[-21] - 1) * 100, 2) if len(close) > 21 else None,
        "return_6m_pct": round((close.iloc[-1] / close.iloc[-126] - 1) * 100, 2) if len(close) > 126 else None,
        "rule_signal": sig.action, "rule_score": sig.score, "rule_reasons": sig.reasons,
        "recent_announcements": [a["title"] for a in (quote.get("announcements") or [])[:4]],
        "held_position": (cfg.get("positions") or {}).get(sig.symbol),
    }


def _prompt(facts):
    return ("You are a cautious equity analyst for the Pakistan Stock Exchange (PSX). Give a second opinion on "
            "the rule-based signal for this one stock. Use ONLY the facts given; do not invent news or numbers. "
            "Write the summary in simple, non-technical English a beginner understands.\n"
            'Reply with JSON only: {"verdict": "BUY|SELL|HOLD", "confidence": 0-100, '
            '"summary": "<= 2 simple sentences", "risks": ["short simple risk", "..."]}\n\n'
            + json.dumps(facts, default=str))


def _parse(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text or "", re.S)
        return json.loads(m.group()) if m else None


def _groq(prompt):
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    t = time.time()
    for attempt in range(3):
        try:
            r = requests.post(GROQ_URL, timeout=60, headers={"Authorization": f"Bearer {key}"},
                              json={"model": GROQ_MODEL, "temperature": 0.2,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": prompt}]})
            from .ai_pool import record
            record("groq", GROQ_MODEL, r)
            if r.status_code in (429, 500, 503):
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            d = _parse(r.json()["choices"][0]["message"]["content"])
            if d:
                d.update(model=f"Groq {GROQ_MODEL}", seconds=round(time.time() - t, 1))
                return d
        except Exception as e:
            err = str(e)
    return {"verdict": "?", "confidence": 0, "summary": "Groq unavailable", "risks": [], "model": "Groq"}


def _gemini_keys():
    """Gemini key 1, then key 2 (GEMINI_API_KEY_2) - key 2 takes over when key 1 hits its quota."""
    from .ai_pool import _key
    return [k for k in (_key("gemini"), _key("gemini4")) if k]


def _gemini(prompt, cfg):
    from .ai_pool import _key
    named = [(pid, _key(pid)) for pid in ("gemini", "gemini4")]   # ANALYSIS team keys only (2 + 3 belong to the bots)
    named = [(pid, k) for pid, k in named if k]
    keys = [k for _, k in named]
    ai = cfg.get("ai") or {}
    if not keys or not ai.get("enabled", True):
        return None
    t = time.time()
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}}
    # smarter model first; if it is busy or out of quota -> the lighter model -> then key 4
    models = [ai.get("model", "gemini-flash-latest"), ai.get("fallback_model", "gemini-flash-lite-latest")]
    from .ai_pool import record
    for n, key in enumerate(keys, 1):
        for model in models:
            for attempt in range(2):
                try:
                    r = requests.post(GEMINI_URL.format(model=model), headers={"x-goog-api-key": key}, json=body, timeout=120)
                    record(named[n - 1][0], model, r)
                    if r.status_code == 429:               # this model's quota on this key is used up -> next model / key
                        break
                    if r.status_code in (500, 503):
                        time.sleep(2 * (attempt + 1))
                        continue
                    r.raise_for_status()
                    d = _parse(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                    if d:
                        d.update(model=f"Gemini {model}" + (f" (key {named[n - 1][0][-1]})" if n > 1 else ""), seconds=round(time.time() - t, 1))
                        return d
                except Exception:
                    break
    return {"verdict": "?", "confidence": 0, "summary": "Gemini unavailable", "risks": [], "model": "Gemini"}


def combine(groq, gemini):
    ops = [o for o in (groq, gemini) if o and o.get("verdict") in ("BUY", "SELL", "HOLD")]
    if not ops:
        return {"verdict": "?", "confidence": 0, "summary": "No AI answer available (check API keys).",
                "risks": [], "agree": None, "opinions": {"groq": groq, "gemini": gemini}}
    verdicts = {o["verdict"] for o in ops}
    agree = len(ops) == 2 and len(verdicts) == 1
    if len(verdicts) == 1:
        verdict = ops[0]["verdict"]
        conf = round(sum(o.get("confidence", 0) for o in ops) / len(ops))
        summary = ops[0].get("summary", "")
    else:
        verdict, conf = "HOLD", round(min(o.get("confidence", 0) for o in ops) / 2)
        summary = "The two AIs disagree (" + " vs ".join(f"{o['model'].split()[0]}: {o['verdict']}" for o in ops) + "), so wait."
    risks = list(dict.fromkeys(r for o in ops for r in (o.get("risks") or [])))[:5]
    return {"verdict": verdict, "confidence": conf, "summary": summary, "risks": risks,
            "agree": agree if len(ops) == 2 else None, "opinions": {"groq": groq, "gemini": gemini}}


def review(sig, quote, history, cfg, use_cache=True) -> dict | None:
    """Ask Groq and Gemini at the same time; return the combined view (cached per stock per day)."""
    from . import db
    if use_cache:
        hit = db.ai_get(sig.symbol, "consensus")
        if hit:
            return hit
    prompt = _prompt(_facts(sig, quote, history, cfg))
    with ThreadPoolExecutor(2) as ex:
        fg, fm = ex.submit(_groq, prompt), ex.submit(_gemini, prompt, cfg)
        groq, gemini = fg.result(), fm.result()
    if not groq or groq.get("verdict") not in ("BUY", "SELL", "HOLD"):       # Groq out of quota -> use the pool
        from . import ai_pool
        alt = ai_pool.chat_json(prompt, role="analysis", exclude=("groq", "gemini"))
        if alt and alt.get("verdict") in ("BUY", "SELL", "HOLD"):
            groq = alt
    if groq is None and gemini is None:
        return None
    out = combine(groq, gemini)
    if out["verdict"] != "?":
        db.ai_put(sig.symbol, "consensus", out)
    return out
