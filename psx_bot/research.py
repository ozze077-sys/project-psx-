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
# Channels the master trusts for detailed, fact-based PSX analysis: every new video is picked up and read FIRST,
# more of each transcript is read, and the digest gives them more weight. Add more in settings (research.channels).
TRUSTED_CHANNELS = [
    {"handle": "@AbdulRehmanNajamOfficial", "name": "Abdul Rehman Najam", "max_age_days": 30},
    {"handle": "@AbdulRehmanNajam2", "name": "Abdul Rehman Najam (sector deep-dives)", "max_age_days": 400, "kind": "rnd"},
    {"handle": "@NuktaBusiness", "name": "Nukta Business (Stock Watch)", "max_age_days": 30,
     "skip": r"housing scheme|true crime"},
    {"handle": "@NuktaPakistan", "name": "Nukta Pakistan", "max_age_days": 14, "kind": "news",   # mostly politics: economy/market only
     "require": r"psx|stock|share|ubl|bank|economy|economic|dollar|rupee|gold|sbp|state bank|imf|budget|tax|inflation|interest rate|oil|investor|kse"},
    {"handle": "@PakistanAndCounting", "name": "Pakistan and Counting", "max_age_days": 90, "kind": "rnd"},   # CFO/CEO interviews, IPOs, economy
]
SKIP_TITLES = re.compile(r"open (your )?(stock market |trading )?account|account opening|#shorts|giveaway|live session|umt|seminar", re.I)
NEWS_WORDS = re.compile(r"outlook|this week|weekly|today|falls?|rally|crash|budget|imf|sbp|policy rate|index|kse|points|correction|next move", re.I)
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


def _dur_min(text):
    try:
        parts = [int(x) for x in str(text).split(":")]
        return sum(v * 60 ** (len(parts) - 1 - i) for i, v in enumerate(parts)) / 60
    except ValueError:
        return None


def channel_videos(handle):
    """Latest uploads from a channel page (newest first): id, title, channel, published, minutes."""
    r = requests.get(f"https://www.youtube.com/{handle}/videos", headers=UA, timeout=40)
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
    if not m:
        return []
    found = []

    def walk(o):
        if isinstance(o, dict):
            if "lockupViewModel" in o:
                found.append(o["lockupViewModel"])
                return
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(json.loads(m.group(1)))
    out = []
    for lv in found:
        md = (lv.get("metadata") or {}).get("lockupMetadataViewModel") or {}
        parts = [p.get("text", {}).get("content", "") for row in
                 ((md.get("metadata") or {}).get("contentMetadataViewModel") or {}).get("metadataRows", []) for p in row.get("metadataParts", [])]
        blob = json.dumps(lv.get("contentImage") or {})
        dur = re.search(r'"text": "(\d+:\d{2}(?::\d{2})?)"', blob)
        out.append({"id": lv.get("contentId"), "title": (md.get("title") or {}).get("content", ""),
                    "channel": " ".join(p for p in parts[:2] if p and not re.search(r"views?$|\d+[KM]?$|ago$", p)) or handle,
                    "published": next((p for p in parts if p.endswith("ago")), ""),
                    "minutes": _dur_min(dur.group(1)) if dur else None})
    return [v for v in out if v["id"] and len(v["id"]) == 11]


def trusted_channels(cfg=None):
    return ((cfg or {}).get("research") or {}).get("channels") or TRUSTED_CHANNELS


def scout_channels(cfg=None, log=print):
    """Pick up every new (long-form, on-topic) video from the trusted channels."""
    con, added = _con(), 0
    seen = {r[0] for r in con.execute("SELECT id FROM research_videos")}
    for ch in trusted_channels(cfg):
        try:
            vids = channel_videos(ch["handle"])
        except Exception as e:
            log(f"{ch['name']}: channel page failed ({e})")
            continue
        need = re.compile(ch["require"], re.I) if ch.get("require") else None
        skip = re.compile(ch["skip"], re.I) if ch.get("skip") else None
        new = [v for v in vids if v["id"] not in seen and _age_days(v["published"]) <= ch.get("max_age_days", 30)
               and not SKIP_TITLES.search(v["title"]) and (v["minutes"] is None or v["minutes"] >= 4)
               and (not need or need.search(v["title"])) and not (skip and skip.search(v["title"]))]
        with db._lock, con:
            for v in new:
                kind = ch.get("kind") or ("news" if NEWS_WORDS.search(v["title"]) else "rnd")
                con.execute("INSERT OR IGNORE INTO research_videos (id, title, channel, published, query, kind, found_at, status) "
                            "VALUES (?,?,?,?,?,?,?, 'new')", (v["id"], v["title"], ch["name"], v["published"],
                                                              f"channel:{ch['handle']}", kind, _now()))
                seen.add(v["id"])
        added += len(new)
        log(f"trusted channel {ch['name']}: {len(new)} new video(s)")
        time.sleep(1.5)
    return added


def is_trusted(video):
    q = str(video.get("query") or "")
    return q.startswith("channel:") or "abdul rehman najam" in str(video.get("channel") or "").lower()


def scout(cfg=None, log=print, per_query=6):
    queries = ((cfg or {}).get("research") or {}).get("queries") or DEFAULT_QUERIES
    added_trusted = scout_channels(cfg, log)
    con, added = _con(), added_trusted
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
  "stocks_mentioned": [{{"symbol": "PSX symbol", "company": "company name as said in the video", "view": "BUY|SELL|HOLD|WATCH",
                         "reason": "...", "target_or_level": "price levels if said",
                         "evidence": "5-15 words copied EXACTLY from the transcript (same script/spelling) where this view is said"}}]}}
Only list a stock if the speaker clearly gives a view on it. Never guess a view or a price level that was not said.
Captions are auto-generated, so names may be misspelt: always fill "company" so the symbol can be checked.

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


def _words(t):
    return re.findall(r"\w+", str(t or "").lower())


def evidence_ok(evidence, transcript):
    """True if the quoted evidence really is in the transcript (>= 75% of its words, in a window of the transcript)."""
    ev = _words(evidence)
    if len(ev) < 3:
        return False
    tw = _words(transcript)
    if " ".join(ev) in " ".join(tw):
        return True
    need, n = set(ev), len(ev)
    for i in range(0, max(1, len(tw) - n + 1), max(1, n // 3)):
        if len(need & set(tw[i:i + n * 2])) / len(need) >= 0.75:
            return True
    return False


def check_evidence(notes, transcript):
    """Mark each stock view confirmed / unconfirmed by its quote. Unconfirmed views are kept but never counted."""
    bad = []
    for s in notes.get("stocks_mentioned") or []:
        s["confirmed"] = evidence_ok(s.get("evidence"), transcript)
        if not s["confirmed"]:
            bad.append(str(s.get("symbol")))
    return bad


GEMINI2_RESEARCH_DAILY = 100     # deep reads per day over the bots-team keys (3 + 2); analysis keys are never touched


def daily_limit_reached(trusted=False):
    """Videos read today vs the daily cap (protects the free AI keys). Trusted channels have their OWN cap,
    so a busy day of general videos never blocks the analysts the master chose."""
    from .config import load_cfg
    r = load_cfg().get("research") or {}
    limit = int(r.get("trusted_daily_videos") or 45) if trusted else int(r.get("daily_videos") or 30)
    con = _con()
    n = con.execute("SELECT COUNT(*) FROM research_notes WHERE created_at >= ? AND "
                    "COALESCE(json_extract(data, '$.trusted'), 0) = ?", (str(dt.date.today()), 1 if trusted else 0)).fetchone()[0]
    return n >= limit


# ------------------------------------------------------------------ no captions / YouTube busy -> Gemini listens to the video
LISTEN_DAILY = 25                  # videos per day Gemini may "listen" to (free tier allows a few hours of YouTube a day)
LISTEN_PROMPT = ("Transcribe everything spoken in this video as plain text, in the language spoken (Urdu in Roman Urdu "
                 "letters, English as English). Keep all numbers, company names, symbols and prices exactly as said. "
                 "No summary, no comments - the full transcription only.")
_yt = {"blocked_until": 0.0}       # YouTube blocked our transcript requests -> leave it alone for a while
BLOCKED = ("IpBlocked", "RequestBlocked", "TooManyRequests", "YouTubeRequestFailed")


LISTEN_LIGHT_DAILY = 30           # "light" listens a day: first 5 minutes, mostly audio (~11k tokens instead of ~90k)
LISTEN_OTHERS_DAILY = 5           # non-trusted channels: at most this many listens a day (Najam is never limited by this)
JUNK_RX = (r"quotex|binary option|forex|crypto|bitcoin|scalp|1[- ]minute|one minute|5[- ]minute|taco|restaurant|fish farm|"
           r"wellness|banknote|shocking|bloodbath|breaking news|exposed|cheating|mysterious|#\w")
USEFUL_RX = (r"cfo|ceo|ipo|earning|result|reveal|sector|valuation|ipo|sbp|interest rate|policy rate|budget|dividend|fundamental|"
             r"everything you need|explained|outlook|trade ?cast|annual report|balance sheet|cash flow|capacity|expansion")
NOT_SYMBOLS = {"PSX", "KSE", "SBP", "IMF", "CEO", "IPO", "UAE", "USA", "US", "AGM", "ARN", "FBR", "PBC", "AI", "EP", "FT",
               "NO", "THE", "AND", "OF", "TO", "IN", "IS", "IT", "ON", "AT", "BY", "WAR", "NEW", "TOP", "BIG", "BEST"}


def _is_najam(video):
    return "abdul rehman najam" in str(video.get("channel", "")).lower() and "rich pakistan" not in str(video.get("channel", "")).lower()


def listen_mode(video):
    """How to handle a video without captions, from the title only (no AI tokens): ("full", why) = Gemini listens to all
    of it; ("light", why) = only the first 5 minutes, mostly audio, notes by the cheap reader."""
    yes, why = worth_listening(video)
    return ("full", why) if yes else ("light", why)


def worth_listening(video):
    """Is this video important enough for a FULL listen? Returns (yes, reason)."""
    title, ch = str(video.get("title", "")), str(video.get("channel", ""))
    if _is_najam(video):
        return True, "Abdul Rehman Najam - always"
    if re.search(JUNK_RX, title, re.I):
        return False, "not useful for research (hype / forex / unrelated)"
    caps = sum(c.isupper() for c in title) > 0.6 * max(1, sum(c.isalpha() for c in title))   # SHOUTING title: symbols unreliable
    syms = set() if caps else {w for w in re.findall(r"\b[A-Z][A-Z0-9]{1,6}\b", title) if w not in NOT_SYMBOLS} & set(companies() or {})
    useful = bool(re.search(USEFUL_RX, title, re.I))
    if is_trusted(video):
        if re.search(r"farm|garlic|caf[eé]|coffee|fries|restaurant|gaming|game development|wardrobe|villages", title, re.I):
            return False, "trusted channel but a small-business / lifestyle story"
        sector = bool(re.search(r"stocks?|investing|foreign investment|refiner|bank|cement|fertili[sz]er|steel|pharma|textile|auto|oil|"
                                r"power|electricity|energy|fiscal|tax", title, re.I))
        return (True, "trusted channel, research topic") if (useful or syms or sector) else (False, "trusted channel but not a research topic")
    if re.search(r"buy zone|target|breakout|support|resistance|next week|best .{0,20}stock|tips?\b", title, re.I):
        return False, "tip-style video from a non-trusted channel"
    if syms or re.search(r"trade ?cast|fundamental", title, re.I):
        if usage_today().get("gemini-listen-others", 0) >= LISTEN_OTHERS_DAILY:
            return False, f"other channels: {LISTEN_OTHERS_DAILY} listens/day already used"
        return True, "PSX company / Trade Cast / fundamentals"
    return False, "not specific enough for research"


def listen(video_id, log=print, light=False):
    """Gemini (BOTS keys 3, then 2 - never the analysis keys) watches the public YouTube video and writes down the speech.
    Returns the text, or None (no key / daily cap / busy)."""
    from . import ai_pool
    from .config import load_cfg
    r_cfg = load_cfg().get("research") or {}
    cap = int(r_cfg.get("listen_light_daily") or LISTEN_LIGHT_DAILY) if light else int(r_cfg.get("listen_daily") or LISTEN_DAILY)
    counter = "gemini-listen-light" if light else "gemini-listen"
    if usage_today().get(counter, 0) >= cap:
        log(f"{'light ' if light else ''}listening cap ({cap} videos/day) reached - will try tomorrow")
        return None
    video = {"file_data": {"file_uri": f"https://www.youtube.com/watch?v={video_id}"}}
    if light:                                     # first 5 minutes, one picture every 10 s -> ~11k tokens
        video["video_metadata"] = {"start_offset": "0s", "end_offset": "300s", "fps": 0.1}
    body = {"contents": [{"parts": [video, {"text": LISTEN_PROMPT}]}],
            "generationConfig": {"temperature": 0.1, "mediaResolution": "MEDIA_RESOLUTION_LOW", "maxOutputTokens": 8000 if light else 30000}}
    for pid in ("gemini3", "gemini2"):
        key = ai_pool._key(pid)
        if not key:
            continue
        for attempt, model in enumerate(("gemini-flash-lite-latest", "gemini-flash-lite-latest")):   # busy (503) -> wait, one more try
            if attempt:
                time.sleep(10)
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": key}, json=body, timeout=600)
                ai_pool.record(pid, model, r)
                if r.status_code == 429:
                    break                                   # this key's minute/day limit -> next key
                if not r.ok:
                    log(f"Gemini could not listen ({pid}, {model}): HTTP {r.status_code}")
                    continue
                parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts") or []
                text = re.sub(r"\s+", " ", " ".join(x.get("text", "") for x in parts)).strip()
                if len(text) > 300:
                    _usage(counter)
                    log(f"no captions - Gemini listened to {'the first 5 min (light)' if light else 'the whole video'} ({len(text):,} chars, {pid})")
                    time.sleep(8 if light else 30)          # full video ~90k tokens: stay under the free per-minute limit
                    return text
            except Exception as e:
                log(f"Gemini could not listen ({pid}): {type(e).__name__}")
    return None


def read_one(video, log=print):
    vid = video["id"]
    con = _con()
    err = None
    if time.time() < _yt["blocked_until"]:
        err = "IpBlocked"                                   # YouTube is still blocking us - don't ask again yet
    else:
        try:
            lang, text = transcript(vid)
        except Exception as e:
            err = type(e).__name__
            if err in BLOCKED:
                _yt["blocked_until"] = time.time() + 2 * 3600
                log("YouTube is blocking transcript requests for now - pausing them for 2 hours")
    trusted = is_trusted(video)
    if daily_limit_reached(trusted):                        # check BEFORE spending tokens on listening
        return False, "daily research limit reached - will continue tomorrow"
    mode = "captions"
    if err:
        mode, why = listen_mode(video)                      # important -> full listen; everything else -> light (cheap)
        text = listen(vid, log, light=(mode == "light"))
        if text and mode == "full" and not is_trusted(video):
            _usage("gemini-listen-others")
        if text:
            lang = "ai-listen" if mode == "full" else "ai-listen-light"
        elif err in BLOCKED or mode == "light":            # temporary (YouTube busy / today's cap): keep it queued
            with db._lock, con:
                con.execute("UPDATE research_videos SET error=? WHERE id=?", (err, vid))
            return False, "YouTube busy and Gemini can't listen right now - will retry later"
        else:
            with db._lock, con:
                con.execute("UPDATE research_videos SET status='no-transcript', error=? WHERE id=?", (err, vid))
            return False, f"no transcript ({err}) and Gemini could not listen"
    full_text = text
    notes = None
    if trusted and mode != "light":                        # light videos never use the Gemini deep reader
        notes = deep_read(video, full_text, log)
        if notes:
            text = full_text[:60000]
    if not notes:
        text = trim_relevant(full_text, 8000 if trusted else 5000)   # useful parts only -> fits Groq's per-minute limit
        prompt = NOTE_PROMPT.format(title=video["title"], channel=video["channel"], published=video["published"], text=text)
        notes = research_ai(prompt, "read")
    if not notes:
        first = not str(video.get("error") or "").startswith("ai-failed")
        with db._lock, con:                                 # first failure: back in the queue for one more try
            con.execute("UPDATE research_videos SET status=?, error=?, lang=?, chars=? WHERE id=?",
                        ("new" if first else "ai-failed", "ai-failed-1" if first else "ai-failed", lang, len(text), vid))
        return False, "AI busy - will try once more later" if first else "AI could not read it (tried twice)"
    notes["trusted"] = trusted                      # checks + logging happen OUTSIDE the database lock
    fixed = fix_symbols(notes)
    if fixed:
        log(f"symbols corrected: {', '.join(fixed)}")
    bad = check_evidence(notes, text)
    if bad:
        log(f"views NOT found in the transcript (kept as unconfirmed, not counted): {', '.join(bad)}")
    with db._lock, con:
        con.execute("INSERT OR REPLACE INTO research_notes VALUES (?,?,?,?)", (vid, _now(), notes.get("model", ""), json.dumps(notes)))
        con.execute("UPDATE research_videos SET status='read', lang=?, chars=? WHERE id=?", (lang, len(text), vid))
    return True, f"{len(notes.get('news', []))} news, {len(notes.get('technical', []))} technical, credibility {notes.get('credibility')}"


# ------------------------------------------------------------------ symbol checker (captions garble names: "Bank Alpha" -> BAFL)
ALIASES = {
    "bank of punjab": "BOP", "punjab bank": "BOP", "bank alfalah": "BAFL", "bank alpha": "BAFL", "alfalah": "BAFL",
    "meezan": "MEBL", "fauji foods": "FFL", "fauji food": "FFL", "fauji fertilizer bin qasim": "FFBL", "fauji fertilizer": "FFC",
    "fauji cement": "FCCL", "engro fertilizer": "EFERT", "engro fertilizers": "EFERT", "engro holding": "ENGROH", "engro corp": "ENGROH",
    "oil and gas development": "OGDC", "ogdcl": "OGDC", "pakistan petroleum": "PPL", "pakistan state oil": "PSO", "lucky cement": "LUCK",
    "lucky": "LUCK", "hub power": "HUBC", "hubco": "HUBC", "habib bank": "HBL", "national bank": "NBP", "allied bank": "ABL",
    "askari": "AKBL", "bank al habib": "BAHL", "bank al-habib": "BAHL", "faysal bank": "FABL", "united bank": "UBL", "mcb": "MCB",
    "maple leaf": "MLCF", "dg khan": "DGKC", "d g khan": "DGKC", "cherat cement": "CHCC", "kohat cement": "KOHC", "pioneer cement": "PIOC",
    "attock refinery": "ATRL", "attock petroleum": "APL", "pakistan refinery": "PRL", "national refinery": "NRL", "mari": "MARI",
    "mari petroleum": "MARI", "mari energies": "MARI", "systems limited": "SYS", "systems ltd": "SYS", "service long march": "SLM",
    "slm tires": "SLM", "honda atlas": "HCAR", "indus motor": "INDU", "toyota": "INDU", "millat tractors": "MTL", "sazgar": "SAZEW",
    "ghandhara industries": "GHNI", "ghandhara nissan": "GHNL", "nishat mills": "NML", "nishat chunian": "NCL", "interloop": "ILP",
    "searle": "SEARL", "k-electric": "KEL", "k electric": "KEL", "kot addu": "KAPCO", "pakistan tobacco": "PAKT", "colgate": "COLG",
    "nestle": "NESTLE", "unity foods": "UNITY", "trg": "TRG", "avanceon": "AVN", "netsol": "NETSOL", "octopus": "OCTOPUS",
    "faysal": "FABL", "pak suzuki": "PSMC", "suzuki": "PSMC", "agha steel": "AGHA", "international steel": "ISL", "international industries": "INIL",
    "amreli": "ASTL", "pakistan oilfields": "POL", "sui northern": "SNGP", "sui southern": "SSGC", "habib metro": "HMB",
    "js bank": "JSBL", "bankislami": "BIPL", "bank islami": "BIPL", "soneri": "SNBL", "standard chartered": "SCBPL", "dawood hercules": "DAWH", "fatima fertilizer": "FATIMA",
}
_COMPANIES = None


def companies():
    """{symbol: company name} from the latest PSX daily file."""
    global _COMPANIES
    if _COMPANIES is None:
        from .data import MKT_DIR, _ensure_daily_files
        files = sorted(MKT_DIR.glob("*.lis")) or (_ensure_daily_files() or sorted(MKT_DIR.glob("*.lis")))
        rows = [l.split("|") for l in files[-1].read_text(encoding="latin1").splitlines()] if files else []
        _COMPANIES = {p[1].strip().upper(): p[3].strip() for p in rows if len(p) > 3 and p[1].strip()}
    return _COMPANIES


def _norm(t):
    t = str(t or "").lower().replace("&", " and ").replace("b.o.", "bank of ").replace(" dev", " development")
    t = re.sub(r"\b(ltd|limited|co|company|corp|corporation|inc|plc|the|pakistan's)\b", " ", t)
    return re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"\bpak\b", "pakistan", t)).split()


def check_symbol(symbol, company="", context=""):
    """Return (symbol, verified). Order: real symbol (name agrees) -> spoken company name -> the symbol word itself
    (e.g. "FAYSAL") -> close spelling of a listed name -> the reason text, ONLY if it names exactly one company."""
    import difflib
    comp = companies()
    sym = str(symbol or "").upper().strip()

    def alias_in(text):
        found = [a for a in ALIASES if ALIASES[a] in comp and re.search(r"\b" + re.escape(a) + r"\b", text)]
        found = [a for a in found if not any(a != b and a in b for b in found)]   # longest name wins
        return {ALIASES[a] for a in found}

    cname = " ".join(_norm(company))
    if sym in comp and (not company or set(_norm(company)) & set(_norm(comp[sym])) or alias_in(cname) == {sym}):
        return sym, True
    for text in (cname, " ".join(_norm(sym))):
        hits = alias_in(text) if text else set()
        if len(hits) == 1:
            return hits.pop(), True
    if cname:
        names = {" ".join(_norm(n)): s for s, n in comp.items()}
        hit = difflib.get_close_matches(cname, list(names), n=1, cutoff=0.78)
        if hit:
            return names[hit[0]], True
    if sym in comp:
        return sym, True
    hits = alias_in(" ".join(_norm(context)))
    if len(hits) == 1:
        return hits.pop(), True
    return sym, False


def fix_symbols(notes):
    """Correct garbled PSX symbols in AI notes in place; unknown ones are flagged, never invented."""
    fixed = []
    for s in notes.get("stocks_mentioned") or []:
        new, ok = check_symbol(s.get("symbol"), s.get("company", ""), s.get("reason", ""))
        if new != str(s.get("symbol", "")).upper():
            fixed.append(f"{s.get('symbol')}->{new}")
            s["said_symbol"] = s.get("symbol")
        s["symbol"], s["verified"] = new, ok
    for n in notes.get("news") or []:
        n["stocks"] = [check_symbol(x)[0] for x in (n.get("stocks") or [])]
    return fixed


def deep_read(video, text, log=print):
    """Trusted analyst video -> Gemini key 2 reads the WHOLE transcript (no trimming = nothing missed).
    Returns notes, or None (cap reached / key busy) so the caller falls back to the normal reader."""
    from . import ai_pool
    from .config import load_cfg
    cap = int((load_cfg().get("research") or {}).get("gemini2_daily") or GEMINI2_RESEARCH_DAILY)
    if not (ai_pool._key("gemini3") or ai_pool._key("gemini2")):
        return None
    if usage_today().get("gemini2-research", 0) >= cap:
        log(f"Gemini research cap ({cap}/day) reached - using the normal reader")
        return None
    prompt = NOTE_PROMPT.format(title=video["title"], channel=video["channel"], published=video["published"], text=text[:60000])
    out = None
    for attempt in range(2):                       # Gemini is sometimes briefly busy (503) - one more try, then fall back
        out = ai_pool.chat_json(prompt, role="deep_read")
        _usage("gemini2-research")
        if out:
            break
        err = (ai_pool._stats.get("gemini3") or ai_pool._stats.get("gemini2") or {}).get("last_error")
        log(f"Gemini (key 3/2) did not answer ({err}) - " + ("retrying" if attempt == 0 else "using the normal reader"))
        if "limit" in str(err) or "rejected" in str(err):
            break
        time.sleep(8)
    if out:
        log(f"read the full transcript ({min(len(text), 60000):,} chars) with {out.get('model')}")
    return out


def pending(limit=5):
    con = _con()
    rows = con.execute("SELECT id, title, channel, published, kind, query, error FROM research_videos WHERE status='new' "
                       "ORDER BY (channel LIKE 'Abdul Rehman Najam%') DESC, (error IS NOT NULL), (query LIKE 'channel:%') DESC, "
                       "found_at LIMIT ?", (limit,)).fetchall()
    # fresh videos first (trusted channels first); ones that failed before go to the back of the queue
    return [dict(zip(["id", "title", "channel", "published", "kind", "query", "error"], r)) for r in rows]


# ------------------------------------------------------------------ editor: 2-part digest
DIGEST_PROMPT = """You are the editor of a research desk for a Pakistan Stock Exchange (PSX) investor. Below are notes extracted from
recent YouTube videos (each with its video id, channel and credibility 0-100). Combine them into a digest in TWO parts.
Merge duplicates, prefer high-credibility sources, flag hype, never invent facts. Notes with "trusted": true come from
analysts the owner trusts for detailed, fact-based PSX analysis (e.g. Abdul Rehman Najam) - give their facts and stock views more weight
and name them as the source. Simple English. Reply with JSON only:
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
    rows = sorted(rows, key=lambda r: not json.loads(r[4]).get("trusted"))   # trusted analysts survive the size cut
    for vid, title, ch, kind, data in rows[:40]:
        d = json.loads(data)
        notes.append({"video": vid, "channel": ch, "kind": kind, "cred": d.get("credibility"), "hype": d.get("hype_warning"),
                      "trusted": bool(d.get("trusted")),
                      "summary": d.get("summary"),
                      "news": [{k: n.get(k) for k in ("headline", "stocks", "sentiment")} for n in (d.get("news") or [])[:3]],
                      "tech": [{k: t.get(k) for k in ("topic", "insight")} for t in (d.get("technical") or [])[:2]],
                      "ideas": [i.get("idea") for i in (d.get("ideas_to_test") or [])[:2]],
                      "stocks": [] if needs_validation(d) else
                                [{k: x.get(k) for k in ("symbol", "view")} for x in (d.get("stocks_mentioned") or [])
                                 if x.get("confirmed") is not False][:4]})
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
    rows = con.execute("SELECT v.id, v.title, v.channel, v.published, v.kind, v.status, v.lang, v.found_at, n.data, v.query, v.error "
                       "FROM research_videos v LEFT JOIN research_notes n ON n.video_id=v.id "
                       "ORDER BY (v.query LIKE 'channel:%' AND v.status='new') DESC, v.found_at DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for vid, title, ch, pub, kind, st, lang, found, data, q, err in rows:
        d = json.loads(data) if data else {}
        out.append({"id": vid, "title": title, "channel": ch, "published": pub, "kind": kind, "status": st, "lang": lang, "error": err,
                    "trusted": str(q or "").startswith("channel:") or bool(d.get("trusted")),
                    "found_at": found, "summary": d.get("summary"), "credibility": d.get("credibility"),
                    "category": d.get("category"), "hype_warning": d.get("hype_warning"),
                    "news": d.get("news") or [], "technical": d.get("technical") or [],
                    "ideas": d.get("ideas_to_test") or [], "stocks": d.get("stocks_mentioned") or []})
    return out


# ------------------------------------------------------------------ YouTube buzz for one stock, weighted by credibility
def buzz(symbol, days=21):
    """What YouTube channels said about `symbol` lately. Each view counts by its video's credibility (0-100),
    so a hype channel's 'BUY' weighs less than a careful analyst's. Shown NEXT TO the AI opinion - never mixed into it."""
    sym = symbol.upper()
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
    rows = _con().execute("SELECT n.video_id, v.title, v.channel, n.data FROM research_notes n JOIN research_videos v ON v.id=n.video_id "
                          "WHERE n.created_at >= ?", (since,)).fetchall()
    views = []
    for vid, title, ch, data in rows:
        d = json.loads(data)
        if needs_validation(d):                     # key 3/2 work waits for the supervisor before it counts
            continue
        for s in d.get("stocks_mentioned") or []:
            if s.get("confirmed") is False:          # quote not found in the transcript -> never counted
                continue
            if str(s.get("symbol", "")).upper() == sym:
                views.append({"video": vid, "title": title, "channel": ch, "view": (s.get("view") or "").upper(),
                              "reason": s.get("reason"), "credibility": int(d.get("credibility") or 0), "hype": d.get("hype_warning"),
                              "trusted": bool(d.get("trusted"))})
    if not views:
        return None
    score = {"BUY": 1, "SELL": -1}
    w = sum(v["credibility"] for v in views) or 1
    lean = sum(score.get(v["view"], 0) * v["credibility"] for v in views) / w          # -1 (all sell) .. +1 (all buy)
    avg_cred = round(sum(v["credibility"] for v in views) / len(views))
    trust = "high" if avg_cred >= 70 else "medium" if avg_cred >= 50 else "low"
    return {"mentions": len(views), "avg_credibility": avg_cred, "trust": trust, "lean": round(lean, 2),
            "verdict": "BUY" if lean > 0.3 else "SELL" if lean < -0.3 else "MIXED",
            "plain": (f"{len(views)} YouTube video(s) mentioned {sym} in the last {days} days, average credibility {avg_cred}/100. "
                      + ("Low-credibility talk - treat it as hype and ignore it." if trust == "low"
                         else f"Weighted by credibility they lean {'BUY' if lean > 0.3 else 'SELL' if lean < -0.3 else 'mixed'}.")),
            "views": sorted(views, key=lambda v: -v["credibility"])[:6]}



# ------------------------------------------------------------------ SUPERVISOR: smart model re-checks the bots' notes
QA_PROMPT = """You are the quality checker of a Pakistan Stock Exchange (PSX) research desk. A cheaper AI read the transcript below
(YouTube auto-captions: Urdu speech may be written in Hindi script, company names may be mis-captioned) and wrote the NOTES.
Check the NOTES against the TRANSCRIPT ONLY - nothing else counts. Be strict and specific.
- For every stock view in the notes: correct / wrong (wrong stock, wrong view or wrong level) / not_said (not in the transcript).
- For every number in the summary/news (prices, %, EPS, targets): correct / wrong / not_said.
- List important stock views the speaker clearly gave that the notes MISSED (max 5).
The PSX symbol must be a real listed one (e.g. Fauji Foods = FFL, Bank Alfalah = BAFL, Bank of Punjab = BOP).
Reply with JSON only:
{{"score": 0-100, "summary": "1-2 simple sentences on how accurate the notes are",
  "stocks": [{{"symbol": "symbol as in the notes", "status": "correct|wrong|not_said", "fix_symbol": "", "fix_view": "", "note": "short"}}],
  "numbers": [{{"claim": "...", "status": "correct|wrong|not_said", "fix": "..."}}],
  "missed": [{{"symbol": "...", "company": "...", "view": "BUY|SELL|HOLD|WATCH", "reason": "...", "evidence": "5-15 words copied exactly from the transcript"}}]}}

NOTES:
{notes}

TRANSCRIPT:
{text}"""

BOTS_KEYS_SQL = "(n.model LIKE '%(key 3)%' OR n.model LIKE '%(key 2)%')"


def needs_validation(notes):
    """Key 3 / key 2 work must be validated by the supervisor (key 5) before its stock views are used anywhere."""
    m = str(notes.get("model") or "")
    return ("(key 3)" in m or "(key 2)" in m) and not notes.get("qa")


REVIEWS_SQL = ("CREATE TABLE IF NOT EXISTS research_reviews (video_id TEXT PRIMARY KEY, created_at TEXT, model TEXT, score INTEGER, "
               "fixes INTEGER, removed INTEGER, added INTEGER, data TEXT)")
QA_DAILY = 150                # key 5 checks every key 3/2 note first


def needs_review(limit=2):
    """Notes not yet checked by the supervisor - trusted analysts first, newest first."""
    con = _con()
    con.execute(REVIEWS_SQL)
    rows = con.execute("SELECT v.id, v.title, v.channel, v.published, v.query FROM research_notes n JOIN research_videos v ON v.id=n.video_id "
                       "WHERE v.status='read' AND n.video_id NOT IN (SELECT video_id FROM research_reviews) "
                       f"ORDER BY {BOTS_KEYS_SQL} DESC, (v.query LIKE 'channel:%') DESC, n.created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(zip(["id", "title", "channel", "published", "query"], r)) for r in rows]


def review_note(video, log=print):
    """Smart model compares the notes with the transcript; wrong views are fixed, views not in the video are switched off,
    missed views are added (only with a quote that really is in the transcript). Returns a short result dict or None."""
    from . import ai_pool
    con = _con()
    con.execute(REVIEWS_SQL)
    if usage_today().get("qa", 0) >= QA_DAILY:
        return None
    row = con.execute("SELECT data FROM research_notes WHERE video_id=?", (video["id"],)).fetchone()
    if not row:
        return None
    notes = json.loads(row[0])
    try:
        _, text = transcript(video["id"])
    except Exception as e:
        log(f"supervisor: no transcript for {video['id']} ({type(e).__name__}) - skipped")
        with db._lock, con:
            con.execute("INSERT OR REPLACE INTO research_reviews VALUES (?,?,?,?,?,?,?,?)",
                        (video["id"], _now(), "", None, 0, 0, 0, json.dumps({"skipped": "no transcript"})))
        return None
    if not ai_pool._key("gemini5"):
        return None                          # needs the smart model AND the whole transcript - no half checks
    body = text[:60000]
    show = {k: notes.get(k) for k in ("summary", "news", "stocks_mentioned")}
    out = ai_pool.chat_json(QA_PROMPT.format(notes=json.dumps(show, ensure_ascii=False)[:12000], text=body), role="qa")
    _usage("qa")
    if not out:
        return None
    fixes, removed, added = [], [], []
    verdicts = {str(x.get("symbol", "")).upper(): x for x in out.get("stocks") or []}
    for s in notes.get("stocks_mentioned") or []:
        v = verdicts.get(str(s.get("symbol", "")).upper())
        if not v:
            continue
        st = v.get("status")
        if st == "correct":
            s["qa"] = "ok"
        elif st == "not_said":
            s["qa"], s["confirmed"] = "not said in video", False
            removed.append(s.get("symbol"))
        elif st == "wrong":
            VIEWS = ("BUY", "SELL", "HOLD", "WATCH")
            new_view = (v.get("fix_view") or "").upper().strip()
            want_sym = str(v.get("fix_symbol") or "").upper().strip()
            new_sym, ok = check_symbol(want_sym or s.get("symbol"), s.get("company", ""))
            sym_change = bool(want_sym) and ok and new_sym != str(s.get("symbol", "")).upper()
            view_change = new_view in VIEWS and new_view != str(s.get("view", "")).upper()
            if new_view and new_view not in VIEWS and not sym_change:      # e.g. "NOT_SAID", "BUY OR NEUTRAL" -> not usable
                s["qa"], s["confirmed"] = f"wrong ({v.get('note') or new_view}) - switched off", False
                removed.append(s.get("symbol"))
                continue
            if sym_change or view_change:
                fixes.append(f"{s.get('symbol')} {s.get('view')} -> {new_sym} {new_view or s.get('view')}")
                s["qa_before"] = {"symbol": s.get("symbol"), "view": s.get("view")}
                s["symbol"] = new_sym
                if new_view in ("BUY", "SELL", "HOLD", "WATCH"):
                    s["view"] = new_view
                s["qa"], s["confirmed"] = "fixed by supervisor", True
            else:
                s["qa"], s["confirmed"] = "wrong - could not fix", False
                removed.append(s.get("symbol"))
    for m in (out.get("missed") or [])[:5]:
        sym, ok = check_symbol(m.get("symbol"), m.get("company", ""), m.get("reason", ""))
        if ok and evidence_ok(m.get("evidence"), text) and m.get("view") in ("BUY", "SELL", "HOLD", "WATCH") \
                and sym not in {str(x.get("symbol")).upper() for x in notes.get("stocks_mentioned") or []}:
            notes.setdefault("stocks_mentioned", []).append({"symbol": sym, "company": m.get("company"), "view": m["view"],
                                                             "reason": m.get("reason"), "evidence": m.get("evidence"),
                                                             "verified": True, "confirmed": True, "qa": "added by supervisor"})
            added.append(f"{sym} {m['view']}")
    wrong_nums = [n for n in out.get("numbers") or [] if n.get("status") in ("wrong", "not_said")]
    notes["qa"] = {"score": out.get("score"), "summary": out.get("summary"), "model": out.get("model"), "at": _now(),
                   "fixes": fixes, "removed": removed, "added": added, "number_issues": wrong_nums[:6]}
    with db._lock, con:
        con.execute("UPDATE research_notes SET data=? WHERE video_id=?", (json.dumps(notes), video["id"]))
        con.execute("INSERT OR REPLACE INTO research_reviews VALUES (?,?,?,?,?,?,?,?)",
                    (video["id"], _now(), out.get("model", ""), out.get("score"), len(fixes), len(removed), len(added),
                     json.dumps(notes["qa"])))
    return {"score": out.get("score"), "fixes": fixes, "removed": removed, "added": added, "numbers": len(wrong_nums),
            "model": out.get("model")}


def reviews(limit=25):
    con = _con()
    con.execute(REVIEWS_SQL)
    rows = con.execute("SELECT r.video_id, v.title, v.channel, r.created_at, r.model, r.score, r.fixes, r.removed, r.added, r.data "
                       "FROM research_reviews r JOIN research_videos v ON v.id=r.video_id WHERE r.score IS NOT NULL "
                       "ORDER BY r.created_at DESC LIMIT ?", (limit,)).fetchall()
    keys = ["video", "title", "channel", "at", "model", "score", "fixes", "removed", "added", "data"]
    out = [dict(zip(keys, r)) for r in rows]
    for r in out:
        r.update(json.loads(r.pop("data") or "{}"))
    total = con.execute("SELECT COUNT(*), AVG(score), SUM(fixes), SUM(removed), SUM(added) FROM research_reviews WHERE score IS NOT NULL").fetchone()
    waiting = con.execute("SELECT COUNT(*) FROM research_notes n JOIN research_videos v ON v.id=n.video_id WHERE v.status='read' "
                          "AND n.video_id NOT IN (SELECT video_id FROM research_reviews)").fetchone()[0]
    cov = con.execute(f"SELECT COUNT(*), SUM(n.video_id IN (SELECT video_id FROM research_reviews WHERE score IS NOT NULL)) "
                      f"FROM research_notes n WHERE {BOTS_KEYS_SQL}").fetchone()
    return {"bots_keys_notes": cov[0] or 0, "bots_keys_validated": int(cov[1] or 0), "items": out, "checked": total[0] or 0, "avg_score": round(total[1] or 0), "fixes": total[2] or 0,
            "removed": total[3] or 0, "added": total[4] or 0, "waiting": waiting}
