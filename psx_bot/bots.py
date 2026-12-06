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


PAUSE_SQL = "CREATE TABLE IF NOT EXISTS bot_paused (name TEXT PRIMARY KEY, since TEXT)"
_paused_cache = {"t": 0.0, "names": set()}


def paused_bots():
    """Names of bots the master paused (kept in SQLite, so a pause survives a server restart)."""
    if time.time() - _paused_cache["t"] > 2:
        with _con() as con:
            con.execute(PAUSE_SQL)
            _paused_cache["names"] = {r[0] for r in con.execute("SELECT name FROM bot_paused")}
        _paused_cache["t"] = time.time()
    return _paused_cache["names"]


def set_paused(names, on):
    with db._lock, _con() as con:
        con.execute(PAUSE_SQL)
        for n in names:
            if on:
                con.execute("INSERT OR IGNORE INTO bot_paused VALUES (?,?)", (n, _now()))
            else:
                con.execute("DELETE FROM bot_paused WHERE name=?", (n,))
    _paused_cache["t"] = 0
    for n in names:
        if n in STATUS:
            STATUS[n]["paused"] = bool(on)
            if on and STATUS[n].get("state") != "working":
                STATUS[n]["state"] = "paused"
            elif not on and STATUS[n].get("state") == "paused":
                STATUS[n]["state"] = "idle"
        log(n, "paused by master - no new work until resumed" if on else "resumed by master", "warn" if on else "ok")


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


ORDERS_SQL = ("CREATE TABLE IF NOT EXISTS bot_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, sent_at TEXT, side TEXT, "
              "symbol TEXT, qty INTEGER, price REAL, status TEXT, detail TEXT, alerted INTEGER DEFAULT 0, updated_at TEXT)")
REPORTS_SQL = "CREATE TABLE IF NOT EXISTS session_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, created_at TEXT, kind TEXT, data TEXT)"
OPEN_STATES = ("QUEUED", "NOT CONFIRMED", "CHECK TRADE CAST")


def record_order(side, symbol, qty, price, sent_at, status, detail):
    with db._lock, _con() as con:
        con.execute(ORDERS_SQL)
        return con.execute("INSERT INTO bot_orders (day, sent_at, side, symbol, qty, price, status, detail, updated_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?)", (str(dt.date.today()), sent_at, side, symbol, qty, price,
                                                          status, str(detail)[:1500], _now())).lastrowid


def orders_today(day=None):
    with _con() as con:
        con.execute(ORDERS_SQL)
        rows = con.execute("SELECT id, day, sent_at, side, symbol, qty, price, status, detail, alerted, updated_at FROM bot_orders "
                           "WHERE day=? ORDER BY id DESC", (day or str(dt.date.today()),)).fetchall()
    keys = ["id", "day", "sent_at", "side", "symbol", "qty", "price", "status", "detail", "alerted", "updated_at"]
    return [dict(zip(keys, r)) for r in rows]


def _update_order(oid, **kw):
    sets = ", ".join(f"{k}=?" for k in kw)
    with db._lock, _con() as con:
        con.execute(f"UPDATE bot_orders SET {sets}, updated_at=? WHERE id=?", (*kw.values(), _now(), oid))


def session_reports(limit=5):
    with _con() as con:
        con.execute(REPORTS_SQL)
        rows = con.execute("SELECT id, day, created_at, kind, data FROM session_reports ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r[0], "day": r[1], "created_at": r[2], "kind": r[3], **json.loads(r[4])} for r in rows]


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
                if self.name_ in paused_bots():          # master pressed Pause: take no tasks, no automatic runs
                    if STATUS[self.name_].get("state") != "paused":
                        self.set(state="paused", current=None, paused=True)
                    time.sleep(2)
                    continue
                if STATUS[self.name_].get("paused") or STATUS[self.name_].get("state") == "paused":
                    self.set(state="idle", paused=False)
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
        self._last_state = None

    def on_timeout(self):
        self.session = None          # rebuild the window map on the next task
        log(self.name_, "task timed out - will rebuild the Trade Cast window map", "error")

    def interval(self):
        from .market_hours import session
        st = session()["state"]
        if st == "open":                     # live prices from Trade Cast's real-time feed (default every 20 s)
            from .config import load_cfg
            return max(10, int((load_cfg().get("live") or {}).get("tradecast_every_s", 20)))
        if st in ("pre-open", "post-close") or self._last_state == "open":   # + one tick after OPEN ends
            return 60
        return None

    def auto(self):
        from .market_hours import session
        st = session()["state"]
        out = []
        if self._last_state == "open" and st != "open":             # OPEN just ended (Friday break or close)
            out.append(self._session_report(final=(st != "midday")))
        self._last_state = st
        running = self._running()
        if running:
            prices = self._session().live_prices()
            if prices:
                save_live(prices)
                if time.time() - getattr(self, "_live_logged", 0) >= 300:   # tell the feed every 5 min, not every 20 s
                    self._live_logged = time.time()
                    out.append(f"live prices updated from Trade Cast: {len(prices)} stocks (every {self.interval() or 60}s)")
            w = self._watch_orders()
            if w:
                out.append(w)
        return " | ".join(out) or None

    # ---- after an order: watch it until Trade Cast says filled / rejected; alert if it sits in the queue
    PENDING_ALERT_MIN = 5

    def _watch_orders(self):
        from .tradecast import classify_order_lines
        opened = [o for o in orders_today() if o["status"].startswith(OPEN_STATES)]
        if not opened:
            return None
        s, notes = self._session(), []
        for o in opened:
            lines = s.log_tail(80, o["sent_at"])
            status, mine = classify_order_lines(lines, o["symbol"], o["qty"], o["side"])
            if status in ("FILLED", "REJECTED"):
                _update_order(o["id"], status=status, detail=" || ".join(mine[-4:]))
                log(self.name_, f"order #{o['id']} {o['side']} {o['qty']} {o['symbol']} @ {o['price']}: {status} (Trade Cast log)",
                    "ok" if status == "FILLED" else "error")
                notes.append(f"order #{o['id']} {status}")
                continue
            sent = dt.datetime.combine(dt.date.today(), dt.time.fromisoformat(o["sent_at"]))
            mins = (dt.datetime.now() - sent).total_seconds() / 60
            if mins >= self.PENDING_ALERT_MIN and not o["alerted"]:
                _update_order(o["id"], alerted=1)
                log(self.name_, f"ALERT: order #{o['id']} {o['side']} {o['qty']} {o['symbol']} @ {o['price']} is still pending after "
                                f"{mins:.0f} min - nobody has matched your price. It expires by itself when the session ends. "
                                "To cancel now: Trade Cast > Order > Outstanding Log (the bot does not cancel by itself).", "error")
                notes.append(f"order #{o['id']} pending {mins:.0f} min - alert sent")
        return "; ".join(notes) or None

    # ---- end of session: what happened today, saved as a report for the dashboard
    def _session_report(self, final=True):
        from .config import load_cfg
        orders = orders_today()
        for o in orders:
            if final and o["status"].startswith(OPEN_STATES):
                _update_order(o["id"], status="EXPIRED (session ended, not filled)")
                o["status"] = "EXPIRED (session ended, not filled)"
        bal = None
        if self._running():
            try:
                ok, msg = self._balance()
                bal = msg if ok else None
            except Exception as e:
                bal = None
                log(self.name_, f"session report: could not read balance ({e})", "error")
        prices = {r["symbol"]: r for r in live()}
        holds, worth, day_pl = [], 0.0, 0.0
        for sym, pos in ((load_cfg().get("positions") or {}).items()):
            q = (pos or {}).get("qty") or 0
            lp = prices.get(sym, {})
            if q and lp.get("price"):
                v = q * lp["price"]
                worth += v
                day_pl += q * (lp.get("change") or 0)
                holds.append({"symbol": sym, "qty": q, "price": lp["price"], "change": lp.get("change"), "value": round(v, 2)})
        filled = [o for o in orders if o["status"] == "FILLED"]
        expired = [o for o in orders if o["status"].startswith("EXPIRED")]
        data = {"final": final, "balance": bal, "orders": orders, "filled": len(filled), "expired": len(expired),
                "holdings": sorted(holds, key=lambda h: -h["value"]), "holdings_value": round(worth, 2), "day_change": round(day_pl, 2),
                "summary": (f"{'Market closed' if final else 'Morning session ended'}: {len(orders)} bot order(s) today - "
                            f"{len(filled)} filled, {len(expired)} expired. Holdings with live prices worth about Rs {worth:,.0f} "
                            f"({'+' if day_pl >= 0 else ''}{day_pl:,.0f} today)." + (f" Balance: {bal}" if bal else " (Trade Cast closed - balance not read)"))}
        with db._lock, _con() as con:
            con.execute(REPORTS_SQL)
            con.execute("INSERT INTO session_reports (day, created_at, kind, data) VALUES (?,?,?,?)",
                        (str(dt.date.today()), _now(), "close" if final else "midday", json.dumps(data, default=str)))
        log(self.name_, "session report: " + data["summary"], "ok")
        return "session report written"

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
        if kind == "report":
            return True, self._session_report(final=bool(p.get("final", False)))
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
        sent_at = dt.datetime.now().strftime("%H:%M:%S")
        try:
            ok, msg = tc.prepare_order(side, sym, qty, price, send=bool(p.get("send", False)), session=self._session())
        except Exception:
            self.session = None          # window layout may have changed - rebuild next time
            ok, msg = tc.prepare_order(side, sym, qty, price, send=bool(p.get("send", False)), session=self._session(True))
        if p.get("send") and not str(msg).startswith("NOT SENT"):   # it reached Send Order: keep watching it
            status = str(msg).split(".")[0].split(" (")[0]
            oid = record_order(side, sym, qty, price, sent_at, status, msg)
            if status.startswith(OPEN_STATES):
                log(self.name_, f"order #{oid} is {status} - I will watch it every minute and alert you after {self.PENDING_ALERT_MIN} min")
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
    job = "Downloads transcripts (Urdu/Hindi/English) - or lets Gemini listen when there are no captions - and extracts news + learnings"
    idle_every = 120
    time_limit = 900          # listening to a video without captions takes ~1 min each

    def auto(self):
        from . import research
        if not research.pending(1):
            return None
        return self.handle("read", {"n": 3})[1]

    def handle(self, kind, p):
        from . import research
        done = 0
        for v in research.pending(int(p.get("n", 5))):
            if self.name_ in paused_bots():           # stop between videos when the master pauses
                return True, f"read {done} video(s) - stopped: paused"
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


class PlannerBot(Bot):
    name_, title, team = "planner", "Planner bot", "research"
    job = "Turns R&D learnings into a plan: which bot / task should change - waits for the master's approval"
    idle_every = 3600
    first_delay = 1200

    def auto(self):
        from . import planner
        return self.handle("plan", {})[1] if planner.needs_plan() else None

    def handle(self, kind, p):
        from . import planner
        r = planner.make_plan(log=lambda m: log(self.name_, m))
        if not r:
            return False, "no R&D learnings to plan from yet (or AI busy)"
        return True, f"{r['added']} new suggestion(s) waiting for approval" + (f", {r['blocked']} unsafe ones dropped" if r["blocked"] else "")


class SupervisorBot(Bot):
    name_, title, team = "supervisor", "Supervisor bot", "research"
    job = "Watches every bot: re-checks research notes against the real transcript with the smart model, flags failures"
    idle_every = 180
    first_delay = 240
    QA_PER_RUN = 2

    def __init__(self):
        super().__init__()
        self._seen = set()          # alerts already raised today

    def auto(self):
        out = []
        h = self._health()
        if h:
            out.append(h)
        r = self._check(self.QA_PER_RUN)
        if r:
            out.append(r)
        return " | ".join(out) or None

    def handle(self, kind, p):
        return True, (self._check(int(p.get("n", 3))) or "nothing waiting to be checked")

    def _check(self, n):
        from . import research
        done = []
        for v in research.needs_review(n):
            log(self.name_, f"checking notes of: {v['title'][:70]} ({v['channel']})")
            r = research.review_note(v, log=lambda m: log(self.name_, m))
            if not r:
                continue
            parts = [f"score {r['score']}/100"]
            if r["fixes"]:
                parts.append("fixed " + ", ".join(r["fixes"]))
            if r["removed"]:
                parts.append("switched off (not in video) " + ", ".join(map(str, r["removed"])))
            if r["added"]:
                parts.append("added missed " + ", ".join(r["added"]))
            if r["numbers"]:
                parts.append(f"{r['numbers']} number(s) flagged")
            bad = r["fixes"] or r["removed"] or (r["score"] or 100) < 70
            log(self.name_, f"checked with {r['model']}: " + "; ".join(parts), "error" if bad else "ok")
            done.append(v["id"])
        return f"checked {len(done)} note(s)" if done else None

    def _health(self):
        """Rule-based watch over all bots - no AI needed: stuck/erroring bots, failed tasks, repeated read failures."""
        today = str(dt.date.today())
        if not any(k.startswith(today) for k in self._seen):
            self._seen = set()
        alerts = []
        for b in STATUS.values():
            if b.get("state") == "error":
                alerts.append((f"{today}:state:{b['name']}:{b.get('last_result')}", f"{b['title']} is in ERROR: {str(b.get('last_result'))[:160]}"))
        since = (dt.datetime.now() - dt.timedelta(minutes=30)).isoformat(timespec="seconds")
        with _con() as con:
            for tid, bot, kind, res in con.execute("SELECT id, bot, kind, result FROM tasks WHERE status='failed' AND finished_at >= ?", (since,)):
                alerts.append((f"{today}:task:{tid}", f"task #{tid} ({bot}/{kind}) failed: {str(res)[:160]}"))
            con.execute(EVENTS_SQL)
            errs = con.execute("SELECT bot, COUNT(*) FROM events WHERE level='error' AND ts >= ? AND bot != 'supervisor' GROUP BY bot",
                               ((dt.datetime.now() - dt.timedelta(minutes=15)).isoformat(timespec="seconds"),)).fetchall()
            for bot, n in errs:
                if n >= 3:
                    alerts.append((f"{today}:burst:{bot}:{dt.datetime.now():%H}", f"{bot} bot reported {n} errors in the last 15 min - please look"))
            failed = con.execute("SELECT COUNT(*) FROM research_videos WHERE status='ai-failed' AND found_at >= ?", (today,)).fetchone()[0]
            if failed >= 3:
                alerts.append((f"{today}:aifailed:{failed // 3}", f"{failed} videos could not be read by AI today (keys busy or limit) - they will be retried"))
        new = [(k, m) for k, m in alerts if k not in self._seen]
        for k, m in new:
            self._seen.add(k)
            log(self.name_, "ALERT: " + m, "error")
        return f"{len(new)} new alert(s)" if new else None


def start_all():
    global _started
    if _started:
        return
    _started = True
    with db._lock, _con() as con:
        n = con.execute("UPDATE tasks SET status='failed', result='Server restarted while this task was running', "
                        "finished_at=? WHERE status='running'", (_now(),)).rowcount
    log("system", "bots starting" + (f" - cleaned up {n} unfinished task(s)" if n else ""))
    for B in (TradeCastBot, MarketBot, AIBot, ReportBot, ScoutBot, ReaderBot, EditorBot, PlannerBot, SupervisorBot):
        B().start()
