"""AI pool: many FREE AI providers behind one call, with automatic failover so we never run out.

Every provider below speaks the OpenAI-style chat API. For each job ("read" = many small fast calls,
"write" = fewer bigger calls) the pool tries providers in order; if one says "limit reached" (429/quota)
it is paused for a while and the next one is used. Free model names change often, so each provider's
current model list is fetched and the best match is picked automatically.

Keys live only in Windows user environment variables (set from Settings -> Free AI providers).
"""
import json
import os
import re
import threading
import time

import requests

PROVIDERS = {
    "groq":       {"name": "Groq", "env": "GROQ_API_KEY", "base": "https://api.groq.com/openai/v1",
                   "signup": "https://console.groq.com/keys", "note": "~1,000 requests/day per model, very fast"},
    "cerebras":   {"name": "Cerebras", "env": "CEREBRAS_API_KEY", "base": "https://api.cerebras.ai/v1",
                   "signup": "https://cloud.cerebras.ai", "note": "large daily token allowance, very fast"},
    "openrouter": {"name": "OpenRouter", "env": "OPENROUTER_API_KEY", "base": "https://openrouter.ai/api/v1",
                   "signup": "https://openrouter.ai/keys", "note": "many ':free' models; ~50 requests/day free",
                   "free_only": True},
    "sambanova":  {"name": "SambaNova", "env": "SAMBANOVA_API_KEY", "base": "https://api.sambanova.ai/v1",
                   "signup": "https://cloud.sambanova.ai", "note": "free tier on fast open models"},
    "mistral":    {"name": "Mistral", "env": "MISTRAL_API_KEY", "base": "https://api.mistral.ai/v1",
                   "signup": "https://console.mistral.ai/api-keys", "note": "free 'Experiment' tier (prompts may be used for training)"},
    "github":     {"name": "GitHub Models", "env": "GITHUB_MODELS_TOKEN", "base": "https://models.github.ai/inference",
                   "signup": "https://github.com/settings/tokens", "note": "token needs 'models:read'; may be retired"},
    "gemini":     {"name": "Google Gemini", "env": "GEMINI_API_KEY", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "signup": "https://aistudio.google.com/apikey", "note": "analysis team - main key (smart model)"},
    "gemini2":    {"name": "Google Gemini (key 2)", "env": "GEMINI_API_KEY_2", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "signup": "https://aistudio.google.com/apikey", "note": "bots team - research reads trusted videos (after key 3)"},
    "gemini3":    {"name": "Google Gemini (key 3)", "env": "GEMINI_API_KEY_3", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "signup": "https://aistudio.google.com/apikey", "note": "bots team - research reads trusted videos with it first"},
    "gemini4":    {"name": "Google Gemini (key 4)", "env": "GEMINI_API_KEY_4", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "signup": "https://aistudio.google.com/apikey", "note": "analysis team - backup for key 1 (smart model)"},
    "gemini5":    {"name": "Google Gemini (key 5)", "env": "GEMINI_API_KEY_5", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "signup": "https://aistudio.google.com/apikey", "note": "supervisor - smart model re-checks the bots' work"},
}

ROLES = {   # order = preference. Research never touches Gemini (kept for analysis).
    "read":     ["groq", "cerebras", "sambanova", "openrouter", "mistral", "github"],
    "write":    ["groq", "cerebras", "sambanova", "openrouter", "mistral", "github"],
    "analysis": ["gemini", "gemini4", "groq", "cerebras", "sambanova", "openrouter", "mistral", "github"],
    # trusted-channel videos: Gemini KEY 2 only, reading the WHOLE transcript (key 1 stays for analysis).
    # Bots get the lighter flash-lite; the smarter gemini-flash is kept for analysis (master's choice, 06-Dec).
    "qa":       ["gemini5"],                   # SUPERVISOR: smart model + WHOLE transcript only (a trimmed check gives false alarms)
    "deep_read": ["gemini3", "gemini2"],     # BOTS team keys only - analysis keys (1 + 4) are never used here
}
PREFER = {  # name fragments, best first
    "read":  ["gpt-oss-20b", "llama-3.1-8b", "llama3.1-8b", "qwen-3-32b", "qwen3-32b", "mistral-small", "gemma-3",
              "llama-4-scout", "gpt-4o-mini", "gpt-oss-120b", "llama-3.3-70b", "llama3.3-70b"],
    "write": ["gpt-oss-120b", "llama-3.3-70b", "llama3.3-70b", "qwen-3-235b", "qwen3-235b", "deepseek", "mistral-large",
              "llama-4-maverick", "gpt-4o", "qwen3-32b", "mistral-medium", "gpt-oss-20b"],
    "analysis": ["gemini-flash-latest", "gemini-2.5-flash", "gemini-flash-lite", "gpt-oss-120b", "llama-3.3-70b", "qwen-3-235b", "mistral-large"],
    "deep_read": ["gemini-flash-lite-latest", "gemini-2.5-flash-lite"],
    "qa": ["gemini-flash-latest", "gemini-2.5-flash", "gpt-oss-120b", "llama-3.3-70b"],
}

_lock = threading.Lock()
_cooldown = {}          # provider -> unix time until which it is paused
_models = {}            # provider -> (fetched_at, [model ids])
_stats = {}             # provider -> {"ok": n, "fail": n, "last_error": str, "last_model": str}


def _key(pid):
    return os.getenv(PROVIDERS[pid]["env"]) or _winreg_get(PROVIDERS[pid]["env"])


def _winreg_get(name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def set_key(pid, value):
    """Save a provider key as a Windows user environment variable (never in a file)."""
    import winreg
    env = PROVIDERS[pid]["env"]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        if value:
            winreg.SetValueEx(k, env, 0, winreg.REG_SZ, value)
        else:
            try:
                winreg.DeleteValue(k, env)
            except OSError:
                pass
    if value:
        os.environ[env] = value
    else:
        os.environ.pop(env, None)
    _models.pop(pid, None); _cooldown.pop(pid, None)


def models(pid, refresh=False):
    """Current model ids offered to this key (cached 12 h)."""
    hit = _models.get(pid)
    if hit and not refresh and time.time() - hit[0] < 43200:
        return hit[1]
    key, p = _key(pid), PROVIDERS[pid]
    ids = []
    try:
        r = requests.get(f"{p['base']}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
        if r.ok:
            data = r.json()
            items = data.get("data") if isinstance(data, dict) else data
            for m in items or []:
                mid = m.get("id") if isinstance(m, dict) else str(m)
                if not mid:
                    continue
                if p.get("free_only") and not mid.endswith(":free"):
                    continue
                if any(x in mid.lower() for x in ("whisper", "tts", "embed", "guard", "image", "vision-only", "audio", "rerank")):
                    continue
                ids.append(mid.replace("models/", ""))
    except Exception:
        pass
    _models[pid] = (time.time(), ids)
    return ids


def pick(pid, role):
    ids = models(pid)
    low = [(m, m.lower()) for m in ids]
    for frag in PREFER.get(role, []):
        for m, l in low:
            if frag in l:
                return m
    return ids[0] if ids else None


def _parse(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text or "", re.S)
        try:
            return json.loads(m.group()) if m else None
        except Exception:
            return None


def _call(pid, model, prompt, json_mode=True, timeout=120):
    p = PROVIDERS[pid]
    body = {"model": model, "temperature": 0.2, "messages": [{"role": "user", "content": prompt}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    r = requests.post(f"{p['base']}/chat/completions", timeout=timeout,
                      headers={"Authorization": f"Bearer {_key(pid)}", "Content-Type": "application/json"}, json=body)
    if r.status_code == 400 and json_mode:                     # some free models don't support JSON mode
        return _call(pid, model, prompt, json_mode=False, timeout=timeout)
    return r


def chat_json(prompt, role="read", log=None, exclude=()):
    """Ask the pool for a JSON answer. Tries providers in the role's order, skipping ones without a key or
    paused after hitting a limit. Returns the parsed dict (with 'model' = 'Provider model') or None."""
    for pid in ROLES.get(role, ROLES["read"]):
        if pid in exclude or not _key(pid):
            continue
        if _cooldown.get(pid, 0) > time.time():
            continue
        model = pick(pid, role)
        if not model:
            _note(pid, False, "no models available for this key")
            continue
        try:
            r = _call(pid, model, prompt)
            record(pid, model, r, limited=(r.status_code in (429, 402)))
            if r.status_code == 429 or r.status_code == 402 or "quota" in r.text[:300].lower():
                wait = float(r.headers.get("retry-after") or 0) or (600 if r.status_code == 429 else 3600)
                _cooldown[pid] = time.time() + min(wait, 6 * 3600)
                _note(pid, False, f"limit reached - paused {int(min(wait, 21600) // 60)} min")
                log and log(f"{PROVIDERS[pid]['name']} limit reached, switching provider")
                continue
            if r.status_code in (401, 403):
                _cooldown[pid] = time.time() + 6 * 3600
                _note(pid, False, f"key rejected ({r.status_code})")
                continue
            if r.status_code == 404:                           # model gone -> refresh list next time
                _models.pop(pid, None)
                _note(pid, False, f"model {model} not found")
                continue
            r.raise_for_status()
            out = _parse(r.json()["choices"][0]["message"]["content"])
            if not isinstance(out, dict):
                _note(pid, False, "answer was not valid JSON")
                continue
            out["model"] = f"{PROVIDERS[pid]['name']} {model}"
            _note(pid, True, None, model)
            _count(pid)
            return out
        except Exception as e:
            _note(pid, False, f"{type(e).__name__}: {str(e)[:120]}")
            continue
    return None


def _note(pid, ok, err=None, model=None):
    with _lock:
        s = _stats.setdefault(pid, {"ok": 0, "fail": 0, "last_error": None, "last_model": None})
        s["ok" if ok else "fail"] += 1
        if err:
            s["last_error"] = err
        if model:
            s["last_model"] = model


def _count(pid):
    try:
        from . import db
        import datetime as dt
        with db._lock, db.connect() as con:
            con.execute("CREATE TABLE IF NOT EXISTS ai_usage (day TEXT, provider TEXT, calls INTEGER, PRIMARY KEY (day, provider))")
            con.execute("INSERT INTO ai_usage VALUES (?,?,1) ON CONFLICT(day, provider) DO UPDATE SET calls=calls+1",
                        (str(dt.date.today()), pid))
    except Exception:
        pass


# ------------------------------------------------------------------ key rack: usage + live limits per key
USAGE_SQL = ("CREATE TABLE IF NOT EXISTS ai_usage2 (day TEXT, provider TEXT, model TEXT, calls INTEGER, tokens INTEGER, "
             "limited INTEGER, PRIMARY KEY (day, provider, model))")
LIMITS_SQL = ("CREATE TABLE IF NOT EXISTS ai_limits (provider TEXT, model TEXT, lim_req_day INTEGER, rem_req_day INTEGER, "
              "lim_tok_min INTEGER, rem_tok_min INTEGER, reset_req TEXT, reset_tok TEXT, updated_at TEXT, PRIMARY KEY (provider, model))")


def _hdr(h, *names):
    for n in names:
        v = h.get(n)
        if v not in (None, ""):
            return v
    return None


def _int(v):
    try:
        return int(float(str(v)))
    except (TypeError, ValueError):
        return None


def record(pid, model, response=None, tokens=None, limited=False):
    """Count one AI call for the key rack: calls, tokens, 'limit reached' hits, and any rate-limit headers the
    provider sends (Groq / Cerebras / OpenRouter / Mistral report remaining requests & tokens)."""
    import datetime as dt
    try:
        from . import db
        h = {k.lower(): v for k, v in (response.headers.items() if response is not None else [])}
        if tokens is None and response is not None and response.ok:
            try:
                j = response.json()
                tokens = (j.get("usage") or {}).get("total_tokens") or (j.get("usageMetadata") or {}).get("totalTokenCount")
            except Exception:
                tokens = None
        limited = limited or (response is not None and response.status_code == 429)
        with db._lock, db.connect() as con:
            con.execute(USAGE_SQL); con.execute(LIMITS_SQL)
            con.execute("INSERT INTO ai_usage2 VALUES (?,?,?,?,?,?) ON CONFLICT(day, provider, model) DO UPDATE SET "
                        "calls=calls+excluded.calls, tokens=tokens+excluded.tokens, limited=limited+excluded.limited",
                        (str(dt.date.today()), pid, model or "?", 0 if limited else 1, int(tokens or 0), 1 if limited else 0))
            lim_req = _int(_hdr(h, "x-ratelimit-limit-requests-day", "x-ratelimit-limit-requests"))
            lim_tok = _int(_hdr(h, "x-ratelimit-limit-tokens-minute", "x-ratelimit-limit-tokens"))
            if lim_req or lim_tok:
                con.execute("INSERT OR REPLACE INTO ai_limits VALUES (?,?,?,?,?,?,?,?,?)", (
                    pid, model or "?", lim_req,
                    _int(_hdr(h, "x-ratelimit-remaining-requests-day", "x-ratelimit-remaining-requests")),
                    lim_tok, _int(_hdr(h, "x-ratelimit-remaining-tokens-minute", "x-ratelimit-remaining-tokens")),
                    _hdr(h, "x-ratelimit-reset-requests-day", "x-ratelimit-reset-requests"),
                    _hdr(h, "x-ratelimit-reset-tokens-minute", "x-ratelimit-reset-tokens"),
                    dt.datetime.now().isoformat(timespec="seconds")))
    except Exception:
        pass


KNOWN_LIMITS = {   # shown when a provider does not report live limits (approximate free-tier figures)
    "gemini": "Google does not report live limits - free tier is a daily request cap per model; watch the 'limit hits'",
    "gemini2": "Bots team (flash-lite). Google does not report live limits - watch the 'limit hits'",
    "gemini3": "Bots team (flash-lite), used first. Google does not report live limits - watch the 'limit hits'",
    "gemini4": "Analysis team backup (smart flash). Google does not report live limits - watch the 'limit hits'",
    "gemini5": "Supervisor (smart flash) - re-checks the bots' work. Google does not report live limits",
    "openrouter": "~50 requests/day on :free models (1,000/day after a one-time $10 top-up)",
    "mistral": "free 'Experiment' tier - monthly token allowance",
    "github": "per-model requests/minute and /day (may be retired)",
}


def rack():
    """Everything the dashboard 'Key rack' shows, per key: today's calls/tokens/limit hits, live limits per model
    (from response headers), pause state and a 7-day history. Key values are never returned."""
    import datetime as dt
    from . import db
    con = db.connect()
    con.execute(USAGE_SQL); con.execute(LIMITS_SQL)
    today = str(dt.date.today())
    week = [str(dt.date.today() - dt.timedelta(days=i)) for i in range(6, -1, -1)]
    rows = con.execute("SELECT day, provider, model, calls, tokens, limited FROM ai_usage2 WHERE day >= ?", (week[0],)).fetchall()
    lims = con.execute("SELECT provider, model, lim_req_day, rem_req_day, lim_tok_min, rem_tok_min, reset_req, reset_tok, updated_at "
                       "FROM ai_limits").fetchall()
    out = []
    for pid, p in PROVIDERS.items():
        mine = [r for r in rows if r[1] == pid]
        t = [r for r in mine if r[0] == today]
        st = _stats.get(pid, {})
        pause = _cooldown.get(pid, 0) - time.time()
        models_today = {}
        for _, _, m, c, tk, lm in t:
            models_today[m] = {"calls": c, "tokens": tk, "limited": lm}
        out.append({
            "id": pid, "name": p["name"], "has_key": bool(_key(pid)), "signup": p["signup"],
            "state": "no-key" if not _key(pid) else "paused" if pause > 0 else "error" if st.get("last_error") and not st.get("ok") else "ok",
            "paused_min": int(pause // 60) if pause > 0 else 0,
            "calls_today": sum(r[3] for r in t), "tokens_today": sum(r[4] for r in t), "limit_hits_today": sum(r[5] for r in t),
            "models_today": models_today,
            "history": [{"day": d, "calls": sum(r[3] for r in mine if r[0] == d)} for d in week],
            "limits": [{"model": m, "req_day_limit": a, "req_day_left": b, "tok_min_limit": c, "tok_min_left": d2,
                        "reset_req": e, "reset_tok": f, "seen": g} for (pp, m, a, b, c, d2, e, f, g) in lims if pp == pid],
            "known_limit": KNOWN_LIMITS.get(pid), "last_error": st.get("last_error"), "last_model": st.get("last_model"),
            "roles": [r for r, order in ROLES.items() if pid in order],
        })
    return out


def status():
    """For the Settings page: which providers have keys, today's calls, pauses, last model/error (no key values)."""
    import datetime as dt
    calls = {}
    try:
        from . import db
        con = db.connect()
        con.execute("CREATE TABLE IF NOT EXISTS ai_usage (day TEXT, provider TEXT, calls INTEGER, PRIMARY KEY (day, provider))")
        calls = dict(con.execute("SELECT provider, calls FROM ai_usage WHERE day=?", (str(dt.date.today()),)).fetchall())
    except Exception:
        pass
    out = []
    for pid, p in PROVIDERS.items():
        st = _stats.get(pid, {})
        pause = _cooldown.get(pid, 0) - time.time()
        out.append({"id": pid, "name": p["name"], "signup": p["signup"], "note": p["note"], "env": p["env"],
                    "has_key": bool(_key(pid)), "calls_today": calls.get(pid, 0),
                    "paused_min": int(pause // 60) if pause > 0 else 0,
                    "last_model": st.get("last_model"), "last_error": st.get("last_error"),
                    "roles": [r for r, order in ROLES.items() if pid in order]})
    return out


def test(pid):
    """Quick check of one provider: list models, then a tiny JSON call."""
    if not _key(pid):
        return {"ok": False, "message": "no key saved"}
    ids = models(pid, refresh=True)
    if not ids:
        return {"ok": False, "message": "key works? could not list models (wrong key, or service retired)"}
    model = pick(pid, "analysis" if pid in ("gemini", "gemini4") else "deep_read" if pid in ("gemini2", "gemini3")
                 else "qa" if pid == "gemini5" else "read")
    try:
        r = _call(pid, model, 'Reply with JSON only: {"ok": true}', timeout=60)
        if r.status_code == 503:
            return {"ok": True, "message": f"key works ({len(ids)} models) - {model} is busy right now (503), the pool will retry"}
        if r.ok:
            _note(pid, True, None, model)
            return {"ok": True, "message": f"works - {len(ids)} models, using {model}"}
        return {"ok": False, "message": f"HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "message": f"{type(e).__name__}: {e}"}
