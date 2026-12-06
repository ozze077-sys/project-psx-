"""R&D -> plan for the master.

Flow:  videos read -> learnings (digest R&D + Trade Cast guide) -> outcome -> which bot / which task should change -> suggestion.
The Planner bot turns the research team's learnings into concrete suggestions, each tied to ONE bot and ONE task change.
Nothing is applied automatically: every suggestion waits for the master's Approve / Reject on the dashboard.
Approved suggestions become the build list (they are implemented and tested, then marked done).
"""
import datetime as dt
import json
import re

from . import db

SCHEMA = """CREATE TABLE IF NOT EXISTS research_plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, source TEXT, fp TEXT UNIQUE,
  title TEXT, learned TEXT, outcome TEXT, bot TEXT, task TEXT, change TEXT, why TEXT, benefit TEXT,
  risk TEXT, priority INTEGER, effort TEXT, kind TEXT, sources TEXT,
  status TEXT DEFAULT 'waiting', decided_at TEXT, note TEXT, model TEXT)"""

# What each bot does today - so the planner maps a learning to the right bot and does not suggest things we already have.
BOTS = {
    "tradecast": {"title": "Trade Cast bot", "tasks": ["start/login", "balance", "live prices", "order", "message log", "logout"],
                  "already_has": ["partial-password (jumping characters) login", "PIN typed automatically", "upper/lower price lock check",
                                  "order result read from the Message Window", "real order only in OPEN session with YES",
                                  "limit orders only", "official PSX timetable incl. Friday break", "volume field real-value check",
                                  "SELL blocked if Sell Limit/holding is too small", "BUY blocked if Buying Power < value + charges",
                                  "sent orders watched every minute, alert after 5 min pending", "end-of-session report (close + Friday midday)"]},
    "market": {"title": "Market bot", "tasks": ["refresh PSX prices every 15 min", "screener"], "already_has": ["20-day breakout screener (volume + 60-day steadiness)"]},
    "ai": {"title": "AI bot", "tasks": ["AI second opinion on watchlist stocks every 4 h"],
           "already_has": ["Groq + Gemini consensus", "confidence 0-100 on every opinion", "HOLD when the two AIs disagree",
                    "credibility-weighted YouTube buzz shown next to the AI opinion"]},
    "report": {"title": "Report bot", "tasks": ["daily report and picks for tomorrow"], "already_has": ["evening learning loop"]},
    "model": {"title": "Scoring model", "tasks": ["factor scores, buy/sell signals, backtest"], "already_has": ["momentum, value, volume factors",
                                  "backtest after real PSX charges", "rolling out-of-sample (walk-forward) test", "charges + break-even on every BUY pick"]},
    "scout": {"title": "Scout bot", "tasks": ["find YouTube videos"], "already_has": ["max video age per topic"]},
    "reader": {"title": "Reader bot", "tasks": ["read transcripts into notes"],
               "already_has": ["structured notes: summary, news, technical, ideas", "credibility score 0-100 and hype warning per video"]},
    "editor": {"title": "Editor bot", "tasks": ["2-part digest"], "already_has": []},
}

# Hard rules: suggestions that touch these are never offered.
BLOCK = re.compile(r"withdraw|change (the )?pin|create (a )?pin|transfer (funds|shares)|market order|evad|avoid detection|random activit", re.I)

PROMPT = """You are the planning officer of an automated PSX (Pakistan Stock Exchange) trading assistant. The research team read
YouTube videos and produced the learnings below. Turn them into a short action plan for the owner ("master").

Each suggestion must be tied to EXACTLY ONE bot from this list and say which task of that bot changes:
{bots}

Rules:
- Only suggest things NOT already in "already_has". Do not repeat existing suggestions: {existing}
- Never suggest: cash withdrawal, PIN creation/change, fund/share transfers, MARKET orders, anything to evade broker monitoring.
- Safety first for anything that sends orders: prefer checks, alerts and "paper mode" before real actions.
- At least 3 suggestions must come from the "trade_cast" part (rules, errors, screens like Exposure Watch / Outstanding Log /
  Message Window) and improve the tradecast bot - e.g. checks before an order, watching pending orders, end-of-session reports.
- Pakistan costs are: broker commission, CVT, CGT, SECP/CDC/NCCPL fees, sales tax on commission (there is NO "STT").
- priority: 1 = do first (protects money), 2 = useful soon, 3 = nice to have. Several suggestions can share a priority.
- Simple, non-technical English. Max 8 suggestions, best first.
Reply with JSON only:
{{"flow_summary": "2-3 simple sentences: what we learned and what it means for the bots",
  "suggestions": [{{"title": "short name", "learned": "what the videos taught (1 sentence)",
    "outcome": "what this means for us / the problem it solves (1 sentence)", "bot": "one bot id",
    "task": "which task of that bot", "change": "exactly what the bot should do differently (1-2 sentences)",
    "why": "why it helps the master", "benefit": "money saved / mistakes avoided / time saved",
    "risk": "low|medium|high", "priority": 1, "effort": "small|medium|large",
    "kind": "safety|feature|alert|model|setting", "sources": ["video ids"]}}]}}

LEARNINGS:
{learnings}"""


def _con():
    con = db.connect()
    con.execute(SCHEMA)
    return con


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _fp(title, bot):
    return (bot or "") + ":" + re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _learnings():
    """Collect the R&D side of the research: digest learnings/ideas + the Trade Cast guide's bot-relevant parts."""
    from . import research
    out, srcs = {}, []
    d = research.latest_digest()
    if d and d.get("rnd"):
        r = d["rnd"]
        out["rnd_overview"] = r.get("overview")
        out["learnings"] = [{k: x.get(k) for k in ("topic", "insight", "how_to_apply", "sources")} for x in (r.get("learnings") or [])[:8]]
        out["ideas_to_test"] = [{k: x.get(k) for k in ("idea", "how_to_test", "sources")} for x in (r.get("ideas_to_test") or [])[:6]]
        out["warnings"] = (d.get("warnings") or [])[:4]
        srcs.append(f"digest {d.get('created_at', '')[:16]}")
    g = research.latest_guide("tradecast")
    if g:
        out["trade_cast"] = {"rules_and_limits": g.get("rules_and_limits"), "errors_and_fixes": g.get("errors_and_fixes"),
                             "bot_recommendations": g.get("bot_recommendations"), "screens": g.get("screens"),
                             "shortcuts": g.get("shortcuts"), "order_types": g.get("order_types")}
        srcs.append(f"Trade Cast guide {g.get('created_at', '')[:16]}")
    return out, srcs


def make_plan(log=print):
    """Ask the AI (free pool, not Gemini) for a plan; store new suggestions as 'waiting' for the master."""
    from .research import research_ai
    learn, srcs = _learnings()
    if not learn:
        return None
    con = _con()
    existing = [r[0] for r in con.execute("SELECT title FROM research_plans ORDER BY id DESC LIMIT 40")]
    bots = json.dumps({k: {"tasks": v["tasks"], "already_has": v["already_has"]} for k, v in BOTS.items()})
    blob = json.dumps(learn, ensure_ascii=False)
    if len(blob) > 12000:
        blob = blob[:12000]
    log(f"planning from {', '.join(srcs)}")
    out = research_ai(PROMPT.format(bots=bots, existing=json.dumps(existing), learnings=blob), "write")
    if not out or not out.get("suggestions"):
        return None
    added, blocked = 0, 0
    with db._lock, con:
        for s in out["suggestions"][:8]:
            bot = (s.get("bot") or "").lower().strip()
            if bot not in BOTS or not s.get("title"):
                continue
            if BLOCK.search(" ".join(str(s.get(k, "")) for k in ("title", "change", "task"))):
                blocked += 1
                continue
            risk = s.get("risk") if s.get("risk") in ("low", "medium", "high") else "medium"
            if bot == "tradecast" and re.search(r"\b(send|place|submit)\b.*\border", str(s.get("change", "")), re.I) and risk == "low":
                risk = "medium"                         # anything that sends orders is never 'low' risk
            try:
                con.execute("INSERT INTO research_plans (created_at, source, fp, title, learned, outcome, bot, task, change, why, benefit, "
                            "risk, priority, effort, kind, sources, model) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (_now(), " + ".join(srcs), _fp(s["title"], bot), s["title"][:120], s.get("learned"), s.get("outcome"), bot,
                             s.get("task"), s.get("change"), s.get("why"), s.get("benefit"), risk, int(s.get("priority") or 3),
                             s.get("effort") or "medium", s.get("kind") or "feature", json.dumps(s.get("sources") or []), out.get("model", "")))
                added += 1
            except Exception:                           # duplicate (same bot + title)
                pass
        con.execute("CREATE TABLE IF NOT EXISTS research_plan_runs (created_at TEXT, summary TEXT, added INTEGER, model TEXT)")
        con.execute("INSERT INTO research_plan_runs VALUES (?,?,?,?)", (_now(), out.get("flow_summary"), added, out.get("model", "")))
    return {"added": added, "blocked": blocked, "summary": out.get("flow_summary")}


def needs_plan():
    """True when there is research newer than the last plan."""
    from . import research
    con = _con()
    con.execute("CREATE TABLE IF NOT EXISTS research_plan_runs (created_at TEXT, summary TEXT, added INTEGER, model TEXT)")
    last = con.execute("SELECT MAX(created_at) FROM research_plan_runs").fetchone()[0] or "1970"
    d, g = research.latest_digest(), research.latest_guide("tradecast")
    return any(x and (x.get("created_at") or "") > last for x in (d, g))


def view():
    con = _con()
    con.execute("CREATE TABLE IF NOT EXISTS research_plan_runs (created_at TEXT, summary TEXT, added INTEGER, model TEXT)")
    cols = [c[1] for c in con.execute("PRAGMA table_info(research_plans)")]
    rows = [dict(zip(cols, r)) for r in con.execute("SELECT * FROM research_plans ORDER BY "
            "CASE status WHEN 'waiting' THEN 0 WHEN 'approved' THEN 1 WHEN 'done' THEN 2 ELSE 3 END, priority, id DESC")]
    for r in rows:
        r["sources"] = json.loads(r.get("sources") or "[]")
        r["bot_title"] = BOTS.get(r["bot"], {}).get("title", r["bot"])
    run = con.execute("SELECT created_at, summary, added, model FROM research_plan_runs ORDER BY created_at DESC LIMIT 1").fetchone()
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("waiting", "approved", "done", "rejected")}
    return {"suggestions": rows, "counts": counts,
            "last_run": dict(zip(("created_at", "summary", "added", "model"), run)) if run else None,
            "bots": {k: v["title"] for k, v in BOTS.items()}}


def decide(pid, status, note=None):
    if status not in ("waiting", "approved", "rejected", "done"):
        raise ValueError("bad status")
    con = _con()
    with db._lock, con:
        n = con.execute("UPDATE research_plans SET status=?, decided_at=?, note=COALESCE(?, note) WHERE id=?",
                        (status, _now(), note, pid)).rowcount
    return n == 1
