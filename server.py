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
    from pathlib import Path
    import shutil
    root = Path(__file__).resolve().parent
    cfg = root / "config.yaml"
    if not cfg.exists():  # first run from a fresh clone
        shutil.copy(root / "config.example.yaml", cfg)
    return yaml.safe_load(cfg.read_text(encoding="utf-8"))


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
                return self._send(200, latest_brief() or {})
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
            if self.path == "/api/order":
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                return self._send(200, place_order(body))
            self._send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"ok": False, "message": str(e)})

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet


def run():
    url = f"http://127.0.0.1:{PORT}"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:  # already running (e.g. started earlier) - just show it
        print(f"Dashboard already running at {url}")
        webbrowser.open(url)
        return
    print(f"PSX dashboard running at {url}  (Ctrl+C to stop)")
    threading.Timer(1, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
