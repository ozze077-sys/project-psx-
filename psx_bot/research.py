"""Research team (separate from trading): YouTube -> transcripts -> AI notes -> 2-part digest.

  scout()   search YouTube (newest first) for market/economy/strategy videos, remember new ones
  read()    download a video's transcript (Urdu/Hindi/English captions), AI extracts NEWS + TECHNICAL/R&D notes
  digest()  combine recent notes into a 2-part report: (1) what news is going on, (2) technical learning & R&D

Stored in SQLite (psx.db): research_videos, research_notes, research_digests.
YouTube videos are opinions - every note carries a credibility score and hype warning; nothing here trades.
"""
import datetime as dt
import json
import os
import re
import time

import requests

from . import db

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124", "Accept-Language": "en-US,en;q=0.9"}
DEFAULT_QUERIES = {
    "news": ["PSX stock market today", "Pakistan stock exchange news", "KSE 100 index analysis",
             "Pakistan economy news SBP", "PSX market update"],
    "rnd": ["PSX technical analysis", "stock trading strategy technical analysis",
            "swing trading strategy backtest", "fundamental analysis stocks Urdu", "risk management trading"],
}
MAX_AGE_DAYS = {"news": 3, "rnd": 30}
SCHEMA = """
CREATE TABLE IF NOT EXISTS research_videos (id TEXT PRIMARY KEY, title TEXT, channel TEXT, published TEXT, query TEXT,
  kind TEXT, found_at TEXT, status TEXT, lang TEXT, chars INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS research_notes (video_id TEXT PRIMARY KEY, created_at TEXT, model TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS research_digests (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, model TEXT, data TEXT);
"""


def _con():
    con = db.connect()
    con.executescript(SCHEMA)
    return con


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------ scout: find videos
def _age_days(text):
    """'6h ago' / '1 day ago' / '2 weeks ago' / 'Streamed 3 days ago' -> days (float)."""
    t = (text or "").lower()
    m = re.search(r"(\d+)\s*(months?|mo|years?|yr|y|weeks?|w|days?|d|hours?|hr|h|minutes?|min|m|seconds?|sec|s)\b", t)
    if not m:
        return 0.0
    n, u = int(m.group(1)), m.group(2)
    if u.startswith("mo"):
        return n * 30          # "10mo" / "3 months" (check before minutes!)
    return n * {"y": 365, "w": 7, "d": 1, "h": 1 / 24, "m": 1 / 1440, "s": 1 / 86400}[u[0]]


def search_youtube(query, newest=True):
    url = "https://www.youtube.com/results"
    r = requests.get(url, params={"search_query": query, **({"sp": "CAI="} if newest else {})}, headers=UA, timeout=40)
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
    if not m:
        return []
    out = []

    def walk(o):
        if isinstance(o, dict):
            if "videoRenderer" in o:
                v = o["videoRenderer"]
                out.append({"id": v.get("videoId"),
                            "title": "".join(x.get("text", "") for x in v.get("title", {}).get("runs", [])),
                            "channel": (v.get("ownerText", {}).get("runs") or [{}])[0].get("text"),
                            "published": (v.get("publishedTimeText") or {}).get("simpleText", "")})
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(json.loads(m.group(1)))
    return [v for v in out if v["id"]]


def scout(cfg=None, log=print, per_query=6):
    queries = ((cfg or {}).get("research") or {}).get("queries") or DEFAULT_QUERIES
    con, added = _con(), 0
    seen = {r[0] for r in con.execute("SELECT id FROM research_videos")}
    for kind, qs in queries.items():
        for q in qs:
            try:
                vids = search_youtube(q)
            except Exception as e:
                log(f"search failed for '{q}': {e}")
                continue
            fresh = [v for v in vids if v["id"] not in seen and _age_days(v["published"]) <= MAX_AGE_DAYS.get(kind, 7)][:per_query]
            with db._lock, con:
                for v in fresh:
                    con.execute("INSERT OR IGNORE INTO research_videos (id, title, channel, published, query, kind, found_at, status) "
                                "VALUES (?,?,?,?,?,?,?, 'new')", (v["id"], v["title"], v["channel"], v["published"], q, kind, _now()))
                    seen.add(v["id"])
            added += len(fresh)
            log(f"'{q}': {len(fresh)} new video(s)")
            time.sleep(1.5)                                   # be gentle with YouTube
    return added


# ------------------------------------------------------------------ reader: transcript -> AI notes
def transcript(video_id):
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi()
    tl = api.list(video_id)
    best = None
    for t in tl:                                              # prefer English, then Urdu, then anything
        rank = {"en": 0, "ur": 1, "hi": 2}.get(t.language_code.split("-")[0], 3) + (0.5 if t.is_generated else 0)
        if best is None or rank < best[0]:
            best = (rank, t)
    t = best[1]
    text = " ".join(s.text for s in t.fetch())
    return t.language_code, re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", text)).strip()


NOTE_PROMPT = """You are a research analyst for a Pakistan Stock Exchange (PSX) investor. Below is the auto-generated transcript of a
YouTube video (Urdu/Hindi speech may be written in Hindi script - read it as Urdu). Title: "{title}" by "{channel}" ({published}).
Extract ONLY what is actually said. Write everything in simple English. Reply with JSON only:
{{"summary": "3-4 sentences",
  "category": "news|education|mixed|promotion",
  "credibility": 0-100,  // lower for hype, guaranteed-profit claims, paid tips, no reasoning
  "hype_warning": "short warning or empty",
  "news": [{{"headline": "...", "detail": "1-2 sentences", "stocks": ["PSX symbols"], "sectors": ["..."], "sentiment": "positive|negative|neutral"}}],
  "technical": [{{"topic": "e.g. RSI divergence / support-resistance / position sizing", "insight": "what was taught",
                 "how_to_apply": "how an investor could use it", "testable": true}}],
  "ideas_to_test": [{{"idea": "a concrete rule we could backtest on PSX data", "why": "..."}}],
  "stocks_mentioned": [{{"symbol": "PSX symbol", "view": "BUY|SELL|HOLD|WATCH", "reason": "...", "target_or_level": "price levels if said"}}]}}

TRANSCRIPT:
{text}"""


# ------------------------------------------------------------------ research AI: Groq first, Gemini kept for analysis
# Groq's free tier gives EACH model its own quota (~1,000 requests/day, 8,000 tokens/min), so research spreads its
# work over Groq models and leaves Gemini for the trading analysis. Gemini is used only if research.allow_gemini=true.
READ_MODELS = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
WRITE_MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
KEYWORDS = [  # Latin + Hindi-script (Urdu speech is auto-captioned in Hindi script)
    "share", "stock", "market", "index", "kse", "psx", "sector", "buy", "sell", "target", "support", "resistance",
    "dividend", "result", "profit", "loss", "eps", "sbp", "rate", "imf", "inflation", "budget", "breakout", "trend",
    "rsi", "macd", "volume", "order", "limit", "price", "rupee", "cement", "bank", "oil", "fertilizer", "power",
    "शेयर", "स्टॉक", "मार्केट", "इंडेक्स", "सेक्टर", "खरीद", "बेच", "टारगेट", "सपोर्ट", "रेजिस्टेंस", "डिविडेंड",
    "रिजल्ट", "प्रॉफिट", "लॉस", "रेट", "ब्याज", "इंटरेस्ट", "बजट", "ब्रेकआउट", "ट्रेंड", "वॉल्यूम", "ऑर्डर", "प्राइस",
    "कीमत", "रुपये", "सीमेंट", "बैंक", "ऑयल", "फर्टिलाइजर", "पावर", "ट्रेड", "कास्ट", "बाय", "सेल", "पिन", "लॉगिन",
]


def trim_relevant(text, budget=5000, extra=()):
    """Keep only the transcript parts that matter (stocks, prices, sectors, rules...), in original order.
    Cuts ~70-85% of the tokens sent to the AI."""
    if len(text) <= budget:
        return text
    words = [w.lower() for w in KEYWORDS] + [w.lower() for w in extra]
    chunks = [text[i:i + 350] for i in range(0, len(text), 350)]
    scored = []
    for i, c in enumerate(chunks):
        lc = c.lower()
        score = sum(lc.count(w) for w in words) + (3 if i < 3 else 0)      # always keep the intro a bit
        scored.append((score, i))
    keep, used = set(), 0
    for score, i in sorted(scored, reverse=True):
        if used + len(chunks[i]) > budget:
            break
        keep.add(i); used += len(chunks[i])
    return " ... ".join(chunks[i] for i in sorted(keep))


def _usage(provider):
    with db._lock, _con() as con:
        con.execute("CREATE TABLE IF NOT EXISTS research_ai_usage (day TEXT, provider TEXT, calls INTEGER, PRIMARY KEY (day, provider))")
        con.execute("INSERT INTO research_ai_usage VALUES (?,?,1) ON CONFLICT(day, provider) DO UPDATE SET calls=calls+1",
                    (str(dt.date.today()), provider))


def usage_today():
    con = _con()
    con.execute("CREATE TABLE IF NOT EXISTS research_ai_usage (day TEXT, provider TEXT, calls INTEGER, PRIMARY KEY (day, provider))")
    return dict(con.execute("SELECT provider, calls FROM research_ai_usage WHERE day=?", (str(dt.date.today()),)).fetchall())


def _groq_json(prompt, model, tries=3):
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    for _ in range(tries):
        try:
            r = requests.post("https://api.groq.com/openai/v1/chat/completions", timeout=90,
                              headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "temperature": 0.2, "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": prompt}]})
            if r.status_code == 429:                       # per-minute token limit -> wait as Groq asks
                wait = float(r.headers.get("retry-after") or 20)
                time.sleep(min(wait, 60))
                continue
            if r.status_code == 413:                       # prompt too big for this model's limit
                return None
            r.raise_for_status()
            out = json.loads(r.json()["choices"][0]["message"]["content"])
            out["model"] = f"Groq {model}"
            _usage(f"groq:{model}")
            return out
        except Exception:
            time.sleep(3)
    return None


def research_ai(prompt, task="read"):
    """Research AI call through the free-provider POOL (Groq, Cerebras, SambaNova, OpenRouter, Mistral, GitHub...),
    switching automatically when one hits its limit. Gemini is left for analysis unless research.allow_gemini=true."""
    from . import ai_pool
    from .config import load_cfg
    allow_gemini = bool((load_cfg().get("research") or {}).get("allow_gemini"))
    out = ai_pool.chat_json(prompt, role="write" if task == "write" else "read")
    if out is None and allow_gemini:
        out = ai_pool.chat_json(prompt, role="analysis", exclude=tuple(k for k in ai_pool.PROVIDERS if k != "gemini"))
    if out:
        _usage(out.get("model", "?").split(" ")[0].lower())
    return out


def daily_limit_reached():
    from .config import load_cfg
    limit = int(((load_cfg().get("research") or {}).get("daily_videos") or 30))
    con = _con()
    n = con.execute("SELECT COUNT(*) FROM research_notes WHERE created_at >= ?", (str(dt.date.today()),)).fetchone()[0]
    return n >= limit


def _llm_json(prompt, prefer="gemini"):
    """Long transcripts -> Gemini Flash-Lite (huge context); Groq as fallback (prompt trimmed)."""
    from .ai_advisor import _gemini, _groq
    from .config import load_cfg
    order = ["gemini", "groq"] if prefer == "gemini" else ["groq", "gemini"]
    for name in order:
        if name == "gemini" and os.getenv("GEMINI_API_KEY"):
            out = _gemini(prompt, load_cfg())
        elif name == "groq" and os.getenv("GROQ_API_KEY"):
            out = _groq(prompt[:24000])
        else:
            continue
        if out and out.get("verdict") != "?" and len(out) > 3:
            return out
    return None


def read_one(video, log=print):
    vid = video["id"]
    con = _con()
    try:
        lang, text = transcript(vid)
    except Exception as e:
        with db._lock, con:
            con.execute("UPDATE research_videos SET status='no-transcript', error=? WHERE id=?", (f"{type(e).__name__}", vid))
        return False, f"no transcript ({type(e).__name__})"
    if daily_limit_reached():
        return False, "daily research limit reached - will continue tomorrow"
    full = len(text)
    text = trim_relevant(text, 5000)          # only the useful parts -> fits Groq's per-minute limit
    prompt = NOTE_PROMPT.format(title=video["title"], channel=video["channel"], published=video["published"], text=text)
    notes = research_ai(prompt, "read")
    if not notes:
        with db._lock, con:
            con.execute("UPDATE research_videos SET status='ai-failed', lang=?, chars=? WHERE id=?", (lang, len(text), vid))
        return False, "AI could not read it"
    with db._lock, con:
        con.execute("INSERT OR REPLACE INTO research_notes VALUES (?,?,?,?)", (vid, _now(), notes.get("model", ""), json.dumps(notes)))
        con.execute("UPDATE research_videos SET status='read', lang=?, chars=? WHERE id=?", (lang, len(text), vid))
    return True, f"{len(notes.get('news', []))} news, {len(notes.get('technical', []))} technical, credibility {notes.get('credibility')}"


def pending(limit=5):
    con = _con()
    rows = con.execute("SELECT id, title, channel, published, kind FROM research_videos WHERE status='new' "
                       "ORDER BY found_at LIMIT ?", (limit,)).fetchall()
    return [dict(zip(["id", "title", "channel", "published", "kind"], r)) for r in rows]


# ------------------------------------------------------------------ editor: 2-part digest
DIGEST_PROMPT = """You are the editor of a research desk for a Pakistan Stock Exchange (PSX) investor. Below are notes extracted from
recent YouTube videos (each with its video id, channel and credibility 0-100). Combine them into a digest in TWO parts.
Merge duplicates, prefer high-credibility sources, flag hype, never invent facts. Simple English. Reply with JSON only:
{{"date": "{date}",
  "news": {{"overview": "3-4 sentences: what is going on in the market/economy",
            "items": [{{"headline": "...", "detail": "2 sentences", "stocks": ["..."], "sectors": ["..."], "sentiment": "positive|negative|neutral",
                       "sources": ["video ids"], "confidence": "high|medium|low"}}]}},
  "rnd": {{"overview": "2-3 sentences: what we learned technically",
           "learnings": [{{"topic": "...", "insight": "...", "how_to_apply": "...", "sources": ["video ids"]}}],
           "ideas_to_test": [{{"idea": "concrete rule for our PSX model", "how_to_test": "how to backtest it on our data", "sources": ["video ids"]}}]}},
  "stocks_buzz": [{{"symbol": "...", "mentions": 0, "views": "summary of what channels said"}}],
  "warnings": ["hype / paid-tip / low-credibility warnings"]}}

NOTES:
{notes}"""


def digest(days=3, log=print):
    con = _con()
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
    rows = con.execute("SELECT n.video_id, v.title, v.channel, v.kind, n.data FROM research_notes n "
                       "JOIN research_videos v ON v.id=n.video_id WHERE n.created_at >= ? ORDER BY n.created_at DESC", (since,)).fetchall()
    if not rows:
        return None
    notes = []
    for vid, title, ch, kind, data in rows[:40]:
        d = json.loads(data)
        notes.append({"video": vid, "channel": ch, "kind": kind, "cred": d.get("credibility"), "hype": d.get("hype_warning"),
                      "summary": d.get("summary"),
                      "news": [{k: n.get(k) for k in ("headline", "stocks", "sentiment")} for n in (d.get("news") or [])[:3]],
                      "tech": [{k: t.get(k) for k in ("topic", "insight")} for t in (d.get("technical") or [])[:2]],
                      "ideas": [i.get("idea") for i in (d.get("ideas_to_test") or [])[:2]],
                      "stocks": [{k: x.get(k) for k in ("symbol", "view")} for x in (d.get("stocks_mentioned") or [])[:4]]})
    blob = json.dumps(notes, ensure_ascii=False)
    while len(blob) > 14000 and len(notes) > 5:          # stay inside Groq's 8k tokens/minute
        notes.pop(); blob = json.dumps(notes, ensure_ascii=False)
    out = research_ai(DIGEST_PROMPT.format(date=str(dt.date.today()), notes=blob), "write")
    if not out:
        return None
    out["based_on"] = len(notes)
    with db._lock, con:
        con.execute("INSERT INTO research_digests (created_at, model, data) VALUES (?,?,?)", (_now(), out.get("model", ""), json.dumps(out)))
    return out


# ------------------------------------------------------------------ topic research (e.g. learn how to use Trade Cast)
TC_PROMPT = """You are helping build an automation bot for AKD Securities' "Trade Cast" desktop trading terminal (Pakistan Stock
Exchange). Below is the auto-generated transcript of a YouTube video (Urdu/Hindi speech may be in Hindi script - read it as Urdu).
Title: "{title}" by "{channel}" ({published}). Extract ONLY concrete, practical facts about USING the platform. Simple English.
Reply with JSON only:
{{"summary": "2-3 sentences",
  "relevant": true,          // false if the video is not about AKD Trade Cast / PSX online order terminals
  "platform": "Trade Cast / AKD app / other",
  "credibility": 0-100,
  "steps": [{{"task": "e.g. place a buy order / cancel an order / check portfolio", "how": ["step 1", "step 2", "..."]}}],
  "screens": [{{"name": "window/menu/tab name as shown", "purpose": "..."}}],
  "shortcuts": [{{"keys": "e.g. F1", "action": "..."}}],
  "order_types": [{{"name": "e.g. Limit / Market / SLO / MIT / FOK", "meaning": "..."}}],
  "rules_and_limits": ["PSX or broker rules mentioned (timings, upper/lower lock, pre-open, PIN, exposure, T+2...)"],
  "errors_and_fixes": [{{"problem": "...", "fix": "..."}}],
  "tips_for_automation": ["anything useful for a bot operating the terminal"]}}

TRANSCRIPT:
{text}"""

TOPICS = {
    "tradecast": {
        "title": "Trade Cast know-how",
        "queries": ["AKD Trade Cast", "AKD Trade Cast tutorial", "AKD TradeCast how to buy shares",
                    "AKD securities online trading tutorial", "Trade Cast PSX order place", "KATS PSX online trading terminal",
                    "how to buy sell shares online PSX AKD"],
        "prompt": TC_PROMPT,
    },
}

GUIDE_PROMPT = """Combine these notes from several YouTube videos about the AKD Trade Cast trading terminal into ONE practical
operating guide for (a) a beginner investor and (b) a software bot that operates Trade Cast through its menus. Merge duplicates,
prefer high-credibility sources, mark anything uncertain, never invent menu names or keys. Simple English. JSON only:
{{"overview": "3-4 sentences",
  "how_to": [{{"task": "...", "steps": ["..."], "sources": ["video ids"]}}],
  "screens": [{{"name": "...", "purpose": "..."}}],
  "shortcuts": [{{"keys": "...", "action": "...", "confidence": "high|medium|low"}}],
  "order_types": [{{"name": "...", "meaning": "..."}}],
  "rules_and_limits": ["..."],
  "errors_and_fixes": [{{"problem": "...", "fix": "..."}}],
  "bot_recommendations": ["concrete changes/checks our Trade Cast bot should adopt"],
  "unknowns": ["things the videos did not make clear"]}}

NOTES:
{notes}"""


def scout_topic(topic, log=print, per_query=6):
    """Topic research is evergreen (tutorials can be years old), searched by relevance, stored as kind=topic."""
    t = TOPICS[topic]
    con, added = _con(), 0
    seen = {r[0] for r in con.execute("SELECT id FROM research_videos")}
    for q in t["queries"]:
        try:
            vids = search_youtube(q, newest=False)
        except Exception as e:
            log(f"search failed for '{q}': {e}")
            continue
        fresh = [v for v in vids if v["id"] not in seen][:per_query]
        with db._lock, con:
            for v in fresh:
                con.execute("INSERT OR IGNORE INTO research_videos (id, title, channel, published, query, kind, found_at, status) "
                            "VALUES (?,?,?,?,?,?,?, 'topic-new')", (v["id"], v["title"], v["channel"], v["published"], q, topic, _now()))
                seen.add(v["id"])
        added += len(fresh)
        log(f"[{topic}] '{q}': {len(fresh)} new video(s)")
        time.sleep(1.5)
    return added


def read_topic(topic, n=30, log=print):
    con = _con()
    rows = con.execute("SELECT id, title, channel, published FROM research_videos WHERE kind=? AND status='topic-new' LIMIT ?",
                       (topic, n)).fetchall()
    done = 0
    for vid, title, ch, pub in rows:
        try:
            lang, text = transcript(vid)
        except Exception as e:
            with db._lock, con:
                con.execute("UPDATE research_videos SET status='no-transcript', error=? WHERE id=?", (type(e).__name__, vid))
            log(f"skip {vid}: no transcript")
            continue
        text = trim_relevant(text, 5000)
        notes = research_ai(TOPICS[topic]["prompt"].format(title=title, channel=ch, published=pub, text=text), "read")
        if not notes:
            with db._lock, con:
                con.execute("UPDATE research_videos SET status='ai-failed', lang=? WHERE id=?", (lang, vid))
            continue
        with db._lock, con:
            con.execute("INSERT OR REPLACE INTO research_notes VALUES (?,?,?,?)", (vid, _now(), notes.get("model", ""), json.dumps(notes)))
            con.execute("UPDATE research_videos SET status='read', lang=?, chars=? WHERE id=?", (lang, len(text), vid))
        done += 1
        log(f"read {vid} ({'relevant' if notes.get('relevant') else 'not relevant'}): {title[:70]}")
        time.sleep(2)
    return done


def topic_guide(topic, log=print):
    con = _con()
    con.execute("CREATE TABLE IF NOT EXISTS research_guides (topic TEXT, created_at TEXT, data TEXT)")
    rows = con.execute("SELECT n.video_id, v.title, v.channel, n.data FROM research_notes n JOIN research_videos v ON v.id=n.video_id "
                       "WHERE v.kind=?", (topic,)).fetchall()
    notes = []
    for vid, title, ch, data in rows:
        d = json.loads(data)
        if d.get("relevant") is False:
            continue
        notes.append({"video": vid, "title": title, "channel": ch, **{k: d.get(k) for k in (
            "credibility", "platform", "steps", "screens", "shortcuts", "order_types", "rules_and_limits",
            "errors_and_fixes", "tips_for_automation")}})
    if not notes:
        return None
    blob = json.dumps(notes, ensure_ascii=False)
    while len(blob) > 15000 and len(notes) > 5:
        notes.sort(key=lambda n: n.get("credibility") or 0); notes.pop(0); blob = json.dumps(notes, ensure_ascii=False)
    out = research_ai(GUIDE_PROMPT.format(notes=blob), "write")
    if not out:
        return None
    out["based_on"] = len(notes)
    out["sources"] = [{"id": n["video"], "title": n["title"], "channel": n["channel"], "credibility": n.get("credibility")} for n in notes]
    with db._lock, con:
        con.execute("INSERT INTO research_guides VALUES (?,?,?)", (topic, _now(), json.dumps(out)))
    return out


def latest_guide(topic):
    con = _con()
    con.execute("CREATE TABLE IF NOT EXISTS research_guides (topic TEXT, created_at TEXT, data TEXT)")
    r = con.execute("SELECT created_at, data FROM research_guides WHERE topic=? ORDER BY created_at DESC LIMIT 1", (topic,)).fetchone()
    if not r:
        return None
    d = json.loads(r[1]); d["created_at"] = r[0]
    return d


# ------------------------------------------------------------------ queries for the dashboard
def latest_digest():
    r = _con().execute("SELECT id, created_at, data FROM research_digests ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        return None
    d = json.loads(r[2]); d["digest_id"], d["created_at"] = r[0], r[1]
    return d


def videos(limit=60):
    con = _con()
    rows = con.execute("SELECT v.id, v.title, v.channel, v.published, v.kind, v.status, v.lang, v.found_at, n.data "
                       "FROM research_videos v LEFT JOIN research_notes n ON n.video_id=v.id ORDER BY v.found_at DESC LIMIT ?",
                       (limit,)).fetchall()
    out = []
    for vid, title, ch, pub, kind, st, lang, found, data in rows:
        d = json.loads(data) if data else {}
        out.append({"id": vid, "title": title, "channel": ch, "published": pub, "kind": kind, "status": st, "lang": lang,
                    "found_at": found, "summary": d.get("summary"), "credibility": d.get("credibility"),
                    "category": d.get("category"), "hype_warning": d.get("hype_warning"),
                    "news": d.get("news") or [], "technical": d.get("technical") or [],
                    "ideas": d.get("ideas_to_test") or [], "stocks": d.get("stocks_mentioned") or []})
    return out
