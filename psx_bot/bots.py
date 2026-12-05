"""Team of bots that run side by side inside the dashboard server, each with ONE job.

  tradecast  - operates AKD Trade Cast (only one bot can drive the app at a time): start/login, balance,
               orders, message log, logout. Keeps a fast session so actions take ~1-8 s, not minutes.
  market     - keeps quotes / screener fresh in SQLite (15 min in market hours, 2 h otherwise)
  ai         - pre-computes deep analysis + AI analyst notes for watchlist and holdings (cached)
  report     - writes the daily model report at the configured time

Tasks are stored in SQLite (table `tasks`) so every request and its result is kept. Anyone (the dashboard,
`python main.py task ...`, Claude) can queue a task; the right bot picks it up.
"""
import datetime as dt
import json
import threading
import time
import traceback

from . import db

STATUS = {}            # bot name -> live status dict
_started = False


# ------------------------------------------------------------------ task queue (SQLite)
def _con():
    con = db.connect()
    con.execute("""CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT, kind TEXT,
                   payload TEXT, status TEXT, result TEXT, created_at TEXT, started_at TEXT, finished_at TEXT)""")
    return con


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


EVENTS_SQL = "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, bot TEXT, level TEXT, msg TEXT)"
LIVE_SQL = ("CREATE TABLE IF NOT EXISTS live_prices (symbol TEXT PRIMARY KEY, price REAL, change REAL, pct REAL, "
            "volume REAL, bid REAL, ask REAL, ltt TEXT, updated_at TEXT)")


def log(bot, msg, level="info"):
    """Timestamped activity line for the live feed (kept in SQLite, newest 1000)."""
    with db._lock, _con() as con:
        con.execute(EVENTS_SQL)
        con.execute("INSERT INTO events (ts, bot, level, msg) VALUES (?,?,?,?)", (_now(), bot, level, str(msg)[:500]))
        con.execute("DELETE FROM events WHERE id < (SELECT MAX(id) - 1000 FROM events)")
    print(f"[{_now()[11:]}] {bot}: {msg}", flush=True)


def events(limit=150, since_id=0):
    with _con() as con:
        con.execute(EVENTS_SQL)
        rows = con.execute("SELECT id, ts, bot, level, msg FROM events WHERE id > ? ORDER BY id DESC LIMIT ?",
                           (since_id, limit)).fetchall()
    return [dict(zip(["id", "ts", "bot", "level", "msg"], r)) for r in rows]


def save_live(prices):
    with db._lock, _con() as con:
        con.execute(LIVE_SQL)
        con.executemany("INSERT OR REPLACE INTO live_prices VALUES (?,?,?,?,?,?,?,?,?)",
                        [(k, v["price"], v["change"], v["pct"], v["volume"], v["bid"], v["ask"], v["ltt"], _now())
                         for k, v in prices.items()])


def live(max_age_s=None):
    with _con() as con:
        con.execute(LIVE_SQL)
        rows = con.execute("SELECT symbol, price, change, pct, volume, bid, ask, ltt, updated_at FROM live_prices").fetchall()
    keys = ["symbol", "price", "change", "pct", "volume", "bid", "ask", "ltt", "updated_at"]
    out = [dict(zip(keys, r)) for r in rows]
    if max_age_s is not None:
        cut = dt.datetime.now() - dt.timedelta(seconds=max_age_s)
        out = [r for r in out if dt.datetime.fromisoformat(r["updated_at"]) >= cut]
    return out


def add_task(bot, kind, payload=None):
    with _con() as con:
        cur = con.execute("INSERT INTO tasks (bot, kind, payload, status, created_at) VALUES (?,?,?,?,?)",
                          (bot, kind, json.dumps(payload or {}), "queued", _now()))
        return cur.lastrowid


def list_tasks(limit=30):
    with _con() as con:
        rows = con.execute("SELECT id, bot, kind, payload, status, result, created_at, started_at, finished_at "
                           "FROM tasks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    keys = ["id", "bot", "kind", "payload", "status", "result", "created_at", "started_at", "finished_at"]
    out = [dict(zip(keys, r)) for r in rows]
    for t in out:
        t["payload"] = json.loads(t["payload"] or "{}")
    return out


def _next_task(bot):
    with db._lock, _con() as con:
        r = con.execute("SELECT id, kind, payload FROM tasks WHERE bot=? AND status='queued' ORDER BY id LIMIT 1",
                        (bot,)).fetchone()
        if not r:
            return None
        con.execute("UPDATE tasks SET status='running', started_at=? WHERE id=?", (_now(), r[0]))
    return {"id": r[0], "kind": r[1], "payload": json.loads(r[2] or "{}")}


def _finish(task_id, ok, result):
    with db._lock, _con() as con:
        con.execute("UPDATE tasks SET status=?, result=?, finished_at=? WHERE id=?",
                    ("done" if ok else "failed", str(result)[:4000], _now(), task_id))


# ------------------------------------------------------------------ base bot
class Bot(threading.Thread):
    name_ = "bot"
    title = "Bot"
    job = ""
    team = "trading"
    idle_every = None          # seconds between automatic runs (None = tasks only)

    def __init__(self):
        super().__init__(daemon=True, name=f"bot-{self.name_}")
        STATUS[self.name_] = {"name": self.name_, "title": self.title, "job": self.job, "team": self.team, "state": "starting",
                              "current": None, "last_run": None, "last_result": None, "done": 0, "failed": 0}

    def set(self, **kw):
        STATUS[self.name_].update(kw)

    def run(self):
        self.set(state="idle")
        last_auto = time.time() - (self.interval() or 0) + self.first_delay   # optional wait before the first auto run
        while True:
            try:
                task = _next_task(self.name_)
                if task:
                    self.set(state="working", current=f"{task['kind']} {task['payload'] or ''}".strip())
                    log(self.name_, f"task #{task['id']} started: {task['kind']} {task['payload'] or ''}".strip())
                    ok, res = self._run_with_limit(task["kind"], task["payload"])
                    _finish(task["id"], ok, res)
                    log(self.name_, f"task #{task['id']} {'done' if ok else 'FAILED'}: {str(res)[:200]}", "ok" if ok else "error")
                    st = STATUS[self.name_]
                    self.set(state="idle", current=None, last_run=_now(), last_result=str(res)[:300],
                             done=st["done"] + ok, failed=st["failed"] + (not ok))
                    continue
                every = self.interval()
                if every and time.time() - last_auto > every:
                    last_auto = time.time()
                    try:
                        res = self.auto()
                        if res is None:                     # nothing to do this time
                            self.set(state="idle", current=None)
                        else:
                            self.set(state="idle", current=None, last_run=_now(), last_result=str(res)[:300])
                            log(self.name_, f"auto: {str(res)[:200]}")
                    except Exception as e:
                        self.set(state="error", current=None, last_result=f"{type(e).__name__}: {e}")
                        log(self.name_, f"auto run failed: {type(e).__name__}: {e}", "error")
            except Exception as e:
                self.set(state="error", last_result=f"{type(e).__name__}: {e}")
            time.sleep(1)

    time_limit = 180          # seconds a single task may take
    first_delay = 0           # seconds to wait after startup before the first automatic run

    def _run_with_limit(self, kind, payload):
        """Run a task in a helper thread; if it takes too long, report failure instead of hanging forever."""
        box = {}

        def work():
            try:
                box["r"] = self.handle(kind, payload)
            except Exception as e:
                traceback.print_exc()
                box["r"] = (False, f"{type(e).__name__}: {e}")
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(self.time_limit)
        if t.is_alive():
            self.on_timeout()
            return False, f"Timed out after {self.time_limit}s - task abandoned (check Trade Cast / try again)."
        return box["r"]

    def on_timeout(self):
        pass

    def interval(self):
        return self.idle_every

    def auto(self):
        return None

    def handle(self, kind, payload):
        return False, f"unknown task '{kind}'"


def _price_band(symbol):
    """Today's PSX circuit breaker (lower lock, upper cap) from the company page, e.g. 'CIRCUIT BREAKER 279.02 - 341.02'."""
    import re
    try:
        from .data import get_quote
        raw = get_quote(symbol).get("raw") or {}
        txt = raw.get("CIRCUIT BREAKER") or ""
        nums = [float(x.replace(",", "")) for x in re.findall(r"[\d,]+\.\d+", txt)]
        return (min(nums), max(nums)) if len(nums) >= 2 else None
    except Exception:
        return None


# ------------------------------------------------------------------ Trade Cast bot
class TradeCastBot(Bot):
    name_, title = "tradecast", "Trade Cast bot"
    job = "Operates AKD Trade Cast: login, balance, orders (with real-value checks), log, logout"

    def __init__(self):
        super().__init__()
        self.session = None

    def on_timeout(self):
        self.session = None          # rebuild the window map on the next task
        log(self.name_, "task timed out - will rebuild the Trade Cast window map", "error")

    def interval(self):
        from .market_hours import session
        st = session()["state"]
        return 60 if st in ("open", "pre-open", "post-close") else None   # live prices only while PSX trades

    def auto(self):
        if not self._running():
            return None
        prices = self._session().live_prices()
        if prices:
            save_live(prices)
            return f"live prices updated from Trade Cast: {len(prices)} stocks"
        return None

    def _session(self, fresh=False):
        from .tradecast import TradeCastSession
        if fresh or self.session is None:
            log(self.name_, "mapping the Trade Cast window...")
            self.session = TradeCastSession()
            log(self.name_, f"window mapped in {self.session.indexed_in}s ({len(self.session.menu)} menu items, "
                            f"{len(self.session.watch)} watch tables)")
        return self.session

    def _running(self):
        import subprocess
        tasks = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
        return "jp2launcher.exe" in tasks

    def handle(self, kind, p):
        from . import tradecast as tc
        from .secrets import load_env
        load_env()
        tc.LOG = lambda m: log(self.name_, m)        # every step of the order flow goes to the live feed
        if kind == "start":
            ok = tc.start()
            self.session = None
            return bool(ok), "Trade Cast open and logged in" if ok else "Could not open / log in"
        if not self._running():
            return False, "Trade Cast is not open - run the 'Open & log in' task first."
        if kind == "live":
            prices = self._session().live_prices()
            save_live(prices)
            return bool(prices), f"read {len(prices)} live prices from Trade Cast"
        if kind == "log":
            lines = self._session().log_tail(int(p.get("n", 15)))
            return True, "\n".join(lines) or "(log empty)"
        if kind == "balance":
            return self._balance()
        if kind == "order":
            return self._order(p)
        if kind == "logout":
            return self._logout()
        return False, f"unknown task '{kind}'"

    def _order(self, p):
        from . import tradecast as tc
        from .broker_akd import RiskError, check_risk
        from .config import load_cfg
        side, sym = p["side"].upper(), p["symbol"].upper()
        qty, price = int(p["qty"]), float(p["price"])
        from .market_hours import session as _sess
        st = _sess()
        if p.get("send") and not st["bot_orders_allowed"]:
            return False, (f"Not sending: PSX is '{st['label']}' (next: {st['until_what']} at {st['until'][11:]}). "
                           "Real bot orders only during OPEN trading.")
        if p.get("send"):                 # limits apply to REAL orders; a test fill sends nothing
            try:
                check_risk(side, sym, qty, price, load_cfg())
            except RiskError as e:
                return False, f"Blocked by safety limits: {e}"
            # Learned from Trade Cast tutorial videos (research desk): orders priced outside today's
            # lower lock / upper cap are rejected by PSX - check the band before sending.
            band = _price_band(sym)
            if band:
                lo, hi = band
                log(self.name_, f"today's price band for {sym}: Rs {lo} - {hi}")
                if not lo <= price <= hi:
                    return False, f"Not sending: Rs {price} is outside today's allowed band Rs {lo} - {hi} (PSX would reject it)."
        try:
            ok, msg = tc.prepare_order(side, sym, qty, price, send=bool(p.get("send", False)), session=self._session())
        except Exception:
            self.session = None          # window layout may have changed - rebuild next time
            ok, msg = tc.prepare_order(side, sym, qty, price, send=bool(p.get("send", False)), session=self._session(True))
        if not p.get("send"):        # test fill: close the filled window so nothing is left lying around
            import ctypes
            for h, _ in tc._order_windows(self._session().jab):
                ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
        return ok, msg

    def _balance(self):
        """Open Exposure Watch, read Cash / Share Worth / Equity with the FAST walk (no table cells), close it."""
        import ctypes
        from .tradecast import _switch_hwnd, java_windows, attach
        s = self._session()
        jab = s.jab
        for _, h, t in java_windows(jab):           # close an Exposure Watch left open earlier
            if t == "Exposure Watch":
                ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
        time.sleep(0.5)
        before = {h for _, h, _ in java_windows(jab)}
        s.open_menu("Exposure Watch")
        new = []
        for _ in range(10):
            time.sleep(1)
            new = [(h, t) for _, h, t in java_windows(jab) if h not in before and t == "Exposure Watch"]
            if new:
                break
        if not new:
            return False, "Exposure Watch did not open"
        h, _ = new[0]
        _switch_hwnd(jab, h)
        time.sleep(2)                                # let AKD fill in the numbers
        seq = []

        def walk(ctx, depth=0):
            info = jab.get_context_info(ctx)
            if info.role == "label" and info.name and info.x >= 0:
                seq.append(("label", info.name.strip().rstrip(":").strip()))
            elif info.role == "text" and info.x >= 0:
                try:
                    from JABWrapper.context_tree import ContextNode
                    from .tradecast import _text
                    txt = _text(ContextNode(jab, ctx, s.lock, parse_children=False))
                except Exception:
                    txt = info.name or ""
                seq.append(("text", (txt or "").strip()))
            if info.role in ("table", "list", "text", "label", "push button") or depth > 25:
                return
            for i in range(info.childrenCount):
                try:
                    walk(jab.get_child_context(ctx, i), depth + 1)
                except Exception:
                    pass
        walk(jab.context)
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
        attach(jab, "akdtrade.com")
        vals, last = {}, None
        for kind, v in seq:
            if kind == "label":
                last = v
            elif last:
                vals[last] = v
                last = None
        keep = ["Cash", "Free Cash", "Share Worth", "Equity", "Exposure", "Profit/Loss", "Loan", "Outstanding Orders Worth"]
        out = {k: vals[k] for k in keep if k in vals}
        return bool(out), " | ".join(f"{k}: Rs {v}" for k, v in out.items()) or f"Could not read balance ({len(seq)} items)"

    def _logout(self):
        import ctypes
        from JABWrapper.context_tree import ContextTree
        from .tradecast import _switch_hwnd, java_windows
        s = self._session()
        main = next((h for _, h, t in java_windows(s.jab) if "akdtrade.com" in (t or "")), None)
        if not main:
            return False, "Trade Cast main window not found"
        ctypes.windll.user32.PostMessageW(main, 0x0010, 0, 0)
        for _ in range(10):
            time.sleep(1)
            dlg = next((h for _, h, t in java_windows(s.jab) if t == "Confirmation"), None)
            if dlg:
                _switch_hwnd(s.jab, dlg)
                nodes = [(n, n.context_info) for n in ContextTree(s.jab)]
                if any("close" in (ci.name or "").lower() for _, ci in nodes if ci.role in ("label", "text", "option pane")):
                    yes = next(n for n, ci in nodes if ci.role == "push button" and ci.name == "Yes")
                    a = yes.get_actions(); yes.do_action(a[0]) if a else yes.click()
                break
        for _ in range(10):
            time.sleep(1)
            summ = next((h for _, h, t in java_windows(s.jab) if t == "akdtrade.com"), None)
            if summ:
                _switch_hwnd(s.jab, summ)
                btn = next((n for n in ContextTree(s.jab) if n.context_info.role == "push button" and n.context_info.name == "Close"), None)
                if btn:
                    try:
                        a = btn.get_actions(); btn.do_action(a[0]) if a else btn.click()
                    except Exception:
                        pass        # the app exits while clicking - expected
                break
        self.session = None
        return True, "Logged out and Trade Cast closed"


# ------------------------------------------------------------------ market data bot
class MarketBot(Bot):
    name_, title = "market", "Market data bot"
    job = "Keeps quotes (P/E, announcements) and the PSX screener fresh in SQLite"

    def interval(self):
        from .broker_akd import market_open
        return 900 if market_open() else 7200

    def auto(self):
        return self.handle("refresh", {})[1]

    def handle(self, kind, p):
        from concurrent.futures import ThreadPoolExecutor
        from .analysis import screener
        from .config import load_cfg
        from .data import get_quote
        cfg = load_cfg()
        syms = list(dict.fromkeys(list((cfg.get("positions") or {}).keys()) + cfg["watchlist"]))

        def one(sym):
            try:
                q = get_quote(sym); q.pop("raw", None); db.quote_put(sym, q); return 1
            except Exception:
                return 0
        with ThreadPoolExecutor(6) as ex:          # several PSX pages at once
            n = sum(ex.map(one, syms))
        screener(max_age_hours=0 if kind == "refresh" else 12)
        return True, f"refreshed {n}/{len(syms)} quotes + screener"


# ------------------------------------------------------------------ AI bot
class AIBot(Bot):
    name_, title = "ai", "AI analyst bot"
    job = "Pre-computes deep analysis + AI analyst notes (Groq/Gemini) so stock pages open instantly"
    idle_every = 4 * 3600
    first_delay = 600         # let the Trade Cast bot map its window first (heavy AI work slows it down)

    def auto(self):
        return self.handle("warm", {})[1]

    def handle(self, kind, p):
        from concurrent.futures import ThreadPoolExecutor
        from .config import load_cfg
        import requests
        cfg = load_cfg()
        syms = [p["symbol"].upper()] if p.get("symbol") else \
            list(dict.fromkeys(list((cfg.get("positions") or {}).keys()) + cfg["watchlist"]))

        def one(sym):
            try:
                requests.get(f"http://127.0.0.1:8000/api/stock/{sym}/analysis", timeout=120)
                requests.post(f"http://127.0.0.1:8000/api/stock/{sym}/ai-analysis", timeout=120)
                return 1
            except Exception:
                return 0
        with ThreadPoolExecutor(3) as ex:          # 3 stocks in parallel
            n = sum(ex.map(one, syms))
        return True, f"analysis ready for {n}/{len(syms)} stocks"


# ------------------------------------------------------------------ report bot
class ReportBot(Bot):
    name_, title = "report", "Daily report bot"
    job = "Grades picks, learns, writes next-day picks (automatically at the auto-update time)"
    idle_every = 30

    def __init__(self):
        super().__init__()
        self.done_for = None

    def auto(self):
        from .config import load_cfg
        at = str((load_cfg().get("brief") or {}).get("dashboard_refresh_at", "00:00"))
        now = dt.datetime.now()
        if now.strftime("%H:%M") == at and self.done_for != now.date():
            self.done_for = now.date()
            return self.handle("run", {})[1]
        return None

    def handle(self, kind, p):
        import server as reports
        rep = reports.run_evening("report-bot")
        if rep.get("error"):
            return False, rep["error"]
        picks = ", ".join(e["symbol"] for e in rep["next_day_picks"]["buys"]) or "no buys"
        return True, f"report for {rep['date']} close: picks for {rep['picks_for']} -> {picks}"


# ------------------------------------------------------------------ RESEARCH TEAM (separate from trading)
class ScoutBot(Bot):
    name_, title, team = "scout", "Scout bot", "research"
    job = "Searches YouTube for new PSX news, economy and trading-strategy videos"
    idle_every = 6 * 3600
    first_delay = 180

    def auto(self):
        return self.handle("scout", {})[1]

    def handle(self, kind, p):
        from . import research
        from .config import load_cfg
        n = research.scout(load_cfg(), log=lambda m: log(self.name_, m))
        return True, f"found {n} new video(s)"


class ReaderBot(Bot):
    name_, title, team = "reader", "Reader bot", "research"
    job = "Downloads transcripts (Urdu/Hindi/English) and extracts news + technical learnings with AI"
    idle_every = 120

    def auto(self):
        from . import research
        if not research.pending(1):
            return None
        return self.handle("read", {"n": 3})[1]

    def handle(self, kind, p):
        from . import research
        done = 0
        for v in research.pending(int(p.get("n", 5))):
            log(self.name_, f"reading: {v['title'][:80]} ({v['channel']})")
            ok, msg = research.read_one(v, log=lambda m: log(self.name_, m))
            log(self.name_, f"{'ok' if ok else 'skipped'}: {msg}", "ok" if ok else "info")
            done += ok
            time.sleep(2)
        return True, f"read {done} video(s)"


class EditorBot(Bot):
    name_, title, team = "editor", "Editor bot", "research"
    job = "Writes the 2-part research digest: (1) news going on, (2) technical learning & R&D"
    idle_every = 3 * 3600
    first_delay = 900

    def auto(self):
        from . import research
        last = research.latest_digest()
        con = research._con()
        newer = con.execute("SELECT COUNT(*) FROM research_notes WHERE created_at > ?",
                            ((last or {}).get("created_at") or "1970",)).fetchone()[0]
        return self.handle("digest", {})[1] if newer >= 2 else None

    def handle(self, kind, p):
        from . import research
        d = research.digest(days=int(p.get("days", 3)), log=lambda m: log(self.name_, m))
        if not d:
            return False, "no notes to write a digest from yet"
        return True, (f"digest from {d.get('based_on')} videos: {len(d['news']['items'])} news, "
                      f"{len(d['rnd']['learnings'])} learnings, {len(d['rnd']['ideas_to_test'])} ideas to test")


def start_all():
    global _started
    if _started:
        return
    _started = True
    with db._lock, _con() as con:
        n = con.execute("UPDATE tasks SET status='failed', result='Server restarted while this task was running', "
                        "finished_at=? WHERE status='running'", (_now(),)).rowcount
    log("system", "bots starting" + (f" - cleaned up {n} unfinished task(s)" if n else ""))
    for B in (TradeCastBot, MarketBot, AIBot, ReportBot, ScoutBot, ReaderBot, EditorBot):
        B().start()
