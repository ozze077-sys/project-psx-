"""Local dashboard: python main.py ui  ->  http://127.0.0.1:8050

Uses only the Python standard library. Binds to 127.0.0.1 so only this PC can reach it.
"""
import csv
import json
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

from psx_bot.ai_advisor import review
from psx_bot.broker_akd import LOG, market_open
from psx_bot.data import get_history, get_quote
from psx_bot.indicators import rsi, sma
from psx_bot.strategy import analyse, check_alerts

ROOT = Path(__file__).parent
PORT = 8050
_order_lock = threading.Lock()  # one broker browser session at a time


def load_cfg():
    from psx_bot.config import load_cfg as _load
    return _load()


def _clean(x):
    """NaN -> None so it is valid JSON."""
    return None if x != x else round(float(x), 2)


def analyse_symbol(sym, use_ai):
    cfg = load_cfg()
    q = get_quote(sym)
    h = get_history(sym)
    sig = analyse(sym, h, q, cfg)
    close = h["close"]
    s = cfg["strategy"]
    tail = 180
    pos = (cfg.get("positions") or {}).get(sym)
    return {
        "symbol": sym,
        "price": sig.price,
        "action": sig.action,
        "score": sig.score,
        "reasons": sig.reasons,
        "pe": q.get("pe"),
        "change_1y_pct": q.get("change_1y_pct"),
        "ytd_pct": q.get("ytd_pct"),
        "range_52w": (q.get("range_52w") or "").replace("—", "-").replace("�", "-"),
        "rsi": _clean(rsi(close, s["rsi_period"]).iloc[-1]),
        "alerts": check_alerts(sym, sig.price, cfg),
        "position": pos,
        "pnl_pct": round((sig.price / pos["avg_cost"] - 1) * 100, 2) if pos and pos.get("avg_cost") else None,
        "suggested_qty": (pos or {}).get("qty", 0) if sig.action == "SELL"
                         else int(cfg["risk"]["max_order_value_pkr"] // sig.price),
        "chart": {
            "dates": [d.strftime("%Y-%m-%d") for d in close.index[-tail:]],
            "close": [_clean(v) for v in close.iloc[-tail:]],
            "fast": [_clean(v) for v in sma(close, s["sma_fast"]).iloc[-tail:]],
            "slow": [_clean(v) for v in sma(close, s["sma_slow"]).iloc[-tail:]],
        },
        "ai": review(sig, q, h, cfg) if use_ai else None,
    }


def place_order(body):
    cfg = load_cfg()
    if "REPLACE" in cfg["akd"]["url"]:
        return {"ok": False, "message": "AKD Trade is not set up yet: put your AKD web URL and "
                                        "recorded selectors in config.yaml (run: python main.py record)."}
    from psx_bot.broker_akd import AKDTrade
    side, sym = body["side"].upper(), body["symbol"].upper()
    qty, price = int(body["qty"]), float(body["price"])
    with _order_lock, AKDTrade(cfg) as akd:
        ok, msg = akd.place_order(side, sym, qty, price, confirmed=True)
    return {"ok": ok, "message": msg}


def read_log():
    if not LOG.exists():
        return []
    with LOG.open() as f:
        return list(csv.DictReader(f))[-50:][::-1]


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path == "/":
                return self._send(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/config":
                cfg = load_cfg()
                return self._send(200, {
                    "watchlist": cfg["watchlist"], "risk": cfg["risk"],
                    "ai_enabled": bool((cfg.get("ai") or {}).get("enabled")),
                    "akd_ready": "REPLACE" not in cfg["akd"]["url"],
                    "market_open": market_open(),
                })
            if u.path.startswith("/api/analyze/"):
                sym = u.path.rsplit("/", 1)[-1].upper()
                use_ai = parse_qs(u.query).get("ai", ["1"])[0] == "1"
                return self._send(200, analyse_symbol(sym, use_ai))
            if u.path == "/api/log":
                return self._send(200, read_log())
            if u.path == "/api/brief":
                from psx_bot.brief import latest_brief
                from psx_bot.plain import explain
                b = latest_brief() or {}
                for e in b.get("plan", []):
                    explain(e)
                return self._send(200, b)
            if u.path == "/api/evening/list":
                return self._send(200, {"dates": evening_dates(), **AUTO})
            if u.path == "/api/evening":
                date = parse_qs(u.query).get("date", [None])[0]
                return self._send(200, evening_report(date) or {})
            self._send(404, {"error": "not found"})
        except Exception as e:
            msg = str(e)
            if "Executable doesn't exist" in msg:
                msg = ("Price history needs the Playwright browser, which isn't installed yet. "
                       "Run: python -m playwright install chromium, then press Refresh.")
            else:
                traceback.print_exc()
            self._send(500, {"error": msg})

    def do_POST(self):
        try:
            if self.path == "/api/brief/run":
                from psx_bot.brief import run_brief
                with _order_lock:
                    return self._send(200, json.loads(json.dumps(run_brief(load_cfg()), default=str)))
            if self.path == "/api/evening/run":
                return self._send(200, run_evening("button"))
            if self.path == "/api/order":
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                return self._send(200, place_order(body))
            self._send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"ok": False, "message": str(e)})

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet


# ------------------------------------------------------------------ daily model report
_report_lock = threading.Lock()
AUTO = {"auto_at": None, "last_run": None, "last_run_by": None, "running": False, "last_error": None}


def _next_trading_day(date_str):
    import datetime as dt
    d = dt.date.fromisoformat(date_str) + dt.timedelta(days=1)
    while d.weekday() >= 5:  # skip Sat/Sun (PSX holidays are not known in advance)
        d += dt.timedelta(days=1)
    return d.isoformat()


def evening_dates():
    return sorted((p.stem.replace("evening_", "") for p in (ROOT / "reports").glob("evening_*.json")), reverse=True)


def evening_report(date=None):
    dates = evening_dates()
    if not dates:
        return None
    date = date if date in dates else dates[0]
    rep = json.loads((ROOT / "reports" / f"evening_{date}.json").read_text(encoding="utf-8"))
    rep["picks_for"] = _next_trading_day(rep["date"])
    return rep


def run_evening(by):
    """Grade picks, learn, and make the next trading day's picks (same as `main.py evening`)."""
    from psx_bot.learn import evening
    from psx_bot.secrets import load_env
    import datetime as dt
    if not _report_lock.acquire(blocking=False):
        return {"error": "A report is already being generated - please wait."}
    AUTO["running"] = True
    try:
        load_env()
        rep = evening(load_cfg())
        AUTO.update(last_run=dt.datetime.now().isoformat(timespec="seconds"), last_run_by=by, last_error=None)
        out = json.loads(json.dumps(rep, default=str))
        out["picks_for"] = _next_trading_day(out["date"])
        return out
    except Exception as e:
        traceback.print_exc()
        AUTO["last_error"] = str(e)
        return {"error": str(e)}
    finally:
        AUTO["running"] = False
        _report_lock.release()


def _auto_updater():
    """Run the daily report by itself at brief.dashboard_refresh_at (default 00:00), once per day."""
    import datetime as dt
    import time
    done_for = None
    while True:
        try:
            at = str((load_cfg().get("brief") or {}).get("dashboard_refresh_at", "00:00"))
            AUTO["auto_at"] = at
            now = dt.datetime.now()
            if now.strftime("%H:%M") == at and done_for != now.date():
                done_for = now.date()
                print(f"[{now:%H:%M}] auto-updating daily report...")
                run_evening("auto")
        except Exception as e:
            AUTO["last_error"] = str(e)
        time.sleep(30)


def run():
    import os
    os.chdir(ROOT)  # reports/, model/ and .cache/ are relative to the project folder
    url = f"http://127.0.0.1:{PORT}"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:  # already running (e.g. started earlier) - just show it
        print(f"Dashboard already running at {url}")
        webbrowser.open(url)
        return
    print(f"PSX dashboard running at {url}  (Ctrl+C to stop)")
    threading.Thread(target=_auto_updater, daemon=True).start()
    threading.Timer(1, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
