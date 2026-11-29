"""PSX Assistant - backend API server (FastAPI) + web frontend, on the local machine.

    python main.py ui        ->  http://127.0.0.1:8000        (dashboard)
                                 http://127.0.0.1:8000/docs   (live API documentation)

The frontend (web/app.html) talks to this backend through the JSON API below and listens to
/api/events (server-sent events), so it updates by itself when a new report is generated.
"""
import asyncio
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

import pandas as pd
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)  # reports/, model/, .cache/ are relative to the project folder

from psx_bot.config import OVERRIDES, load_cfg, save_overrides  # noqa: E402
from psx_bot.secrets import load_env  # noqa: E402

load_env()
for _k in ("GEMINI_API_KEY", "GROQ_API_KEY"):  # Windows user variables -> this process
    if not os.getenv(_k):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as _key:
                os.environ[_k] = winreg.QueryValueEx(_key, _k)[0]
        except OSError:
            pass

import server as reports  # noqa: E402  report helpers + auto-updater (shared with the old dashboard)
from psx_bot.broker_akd import market_open  # noqa: E402
from psx_bot.plain import explain, translate  # noqa: E402
from psx_bot.strategy import analyse  # noqa: E402

app = FastAPI(title="PSX Assistant API", version="2.0",
              description="Backend for the PSX Assistant dashboard. All data is live from PSX + the model.")
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")

_brief_lock = threading.Lock()
_mkt = {"t": 0, "df": None}


def market():
    """All PSX daily closing data, cached for 30 minutes."""
    if _mkt["df"] is None or time.time() - _mkt["t"] > 1800:
        from psx_bot.data import load_market
        _mkt["df"], _mkt["t"] = load_market(), time.time()
    return _mkt["df"]


def history(sym):
    m = market()
    return m[m["symbol"] == sym].set_index("date")[["open", "high", "low", "close", "volume"]].sort_index()


def clean(o):
    """Make anything JSON-safe (NaN -> None, numpy -> python, dates -> str)."""
    return json.loads(json.dumps(o, default=str).replace("NaN", "null"))


@app.on_event("startup")
def _start_auto_updater():
    threading.Thread(target=reports._auto_updater, daemon=True, name="auto-updater").start()
    threading.Thread(target=market, daemon=True, name="preload-market").start()  # warm the price cache


# ------------------------------------------------------------------ pages
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "web" / "app.html")


# ------------------------------------------------------------------ status / live events
@app.get("/api/status")
def status():
    cfg = load_cfg()
    dates = reports.evening_dates()
    return {"market_open": market_open(), "dry_run": cfg["risk"]["dry_run"],
            "max_order": cfg["risk"]["max_order_value_pkr"], "holdings": len(cfg.get("positions") or {}),
            "latest_report": dates[0] if dates else None,
            "next_trading_day": reports._next_trading_day(dates[0]) if dates else None,
            "auto": {**reports.AUTO, "auto_at": cfg["brief"].get("dashboard_refresh_at", "00:00")},
            "brief_running": _brief_lock.locked(), "server_time": dt.datetime.now().isoformat(timespec="seconds")}


@app.get("/api/events")
async def events():
    """Server-sent events: pushes the status every 5 s so the page can refresh itself."""
    async def gen():
        last = None
        while True:
            s = await asyncio.to_thread(status)
            key = json.dumps([s["latest_report"], s["auto"]["running"], s["auto"]["last_run"], s["brief_running"]])
            yield f"data: {json.dumps({**s, 'changed': key != last})}\n\n"
            last = key
            await asyncio.sleep(5)
    return StreamingResponse(gen(), media_type="text/event-stream")


# ------------------------------------------------------------------ morning brief
@app.get("/api/brief")
def get_brief():
    from psx_bot.brief import latest_brief
    b = latest_brief() or {}
    for e in b.get("plan", []):
        explain(e)
    return clean(b)


@app.post("/api/brief/run")
def run_brief():
    from psx_bot.brief import run_brief as rb
    if not _brief_lock.acquire(blocking=False):
        raise HTTPException(409, "The brief is already running - please wait.")
    try:
        rb(load_cfg())
    finally:
        _brief_lock.release()
    return get_brief()


# ------------------------------------------------------------------ daily model report
@app.get("/api/report/dates")
def report_dates():
    return [{"date": d, "picks_for": reports._next_trading_day(d)} for d in reports.evening_dates()]


@app.get("/api/report")
def get_report(date: str | None = None):
    return clean(reports.evening_report(date) or {})


@app.post("/api/report/run")
def run_report():
    rep = reports.run_evening("button")
    if rep.get("error"):
        raise HTTPException(409 if "already" in rep["error"] else 500, rep["error"])
    return clean(rep)


@app.get("/api/model")
def model():
    from psx_bot.learn import PLAIN, load_state
    w = load_state()["weights"]
    return [{"factor": k, "points": v, "sign": PLAIN[k][0] if v >= 0 else PLAIN[k][1]}
            for k, v in sorted(w.items(), key=lambda kv: -abs(kv[1]))]


# ------------------------------------------------------------------ portfolio & stocks
@app.get("/api/portfolio")
def portfolio():
    cfg = load_cfg()
    rows = []
    for sym, p in (cfg.get("positions") or {}).items():
        h = history(sym)
        if h.empty:
            rows.append({"symbol": sym, "qty": p["qty"]})
            continue
        px = float(h["close"].iloc[-1])
        sig = analyse(sym, h[["close", "volume"]], {"price": px, "pe": None}, cfg)
        cost = p.get("avg_cost")
        rows.append({"symbol": sym, "qty": p["qty"], "price": px, "value": round(px * p["qty"], 2),
                     "avg_cost": cost, "profit_pct": round((px / cost - 1) * 100, 2) if cost else None,
                     "signal": sig.action, "score": sig.score,
                     "simple": [translate(x)[0] for x in sig.reasons[:3]]})
    return clean({"as_of": str(market()["date"].max().date()), "total": sum(r.get("value", 0) for r in rows),
                  "rows": rows})


@app.get("/api/stock/{sym}")
def stock(sym: str, days: int = 180):
    sym = sym.upper()
    cfg = load_cfg()
    h = history(sym)
    if h.empty:
        raise HTTPException(404, f"No PSX data for {sym}")
    try:
        from psx_bot.data import get_quote
        q = get_quote(sym)
    except Exception:
        q = {"price": float(h["close"].iloc[-1]), "pe": None, "announcements": []}
    sig = analyse(sym, h[["close", "volume"]], q, cfg)
    e = explain({"action": sig.action, "reasons": sig.reasons})
    c = h["close"]
    ch = pd.DataFrame({"close": c, "sma20": c.rolling(20).mean(), "sma50": c.rolling(50).mean()}).tail(days)
    return clean({"symbol": sym, "price": q.get("price"), "pe": q.get("pe"), "change_1y_pct": q.get("change_1y_pct"),
                  "signal": sig.action, "score": sig.score, "summary": e["plain_summary"],
                  "reasons": e["plain_reasons"], "technical": sig.reasons,
                  "announcements": q.get("announcements", [])[:8],
                  "chart": [{"date": str(i.date()), **{k: (None if pd.isna(v) else round(float(v), 2)) for k, v in r.items()}}
                            for i, r in ch.iterrows()]})


@app.post("/api/stock/{sym}/review")
def stock_review(sym: str):
    from psx_bot.ai_advisor import review
    from psx_bot.data import get_quote
    sym = sym.upper()
    h = history(sym)
    q = get_quote(sym)
    sig = analyse(sym, h[["close", "volume"]], q, load_cfg())
    return clean(review(sig, q, h[["close", "volume"]], load_cfg()) or {"summary": "Gemini key not set"})


# ------------------------------------------------------------------ track record
@app.get("/api/track-record")
def track_record():
    rows = []
    for d in reports.evening_dates():
        rep = reports.evening_report(d)
        for made, rs in (rep.get("final") or {}).items():
            for r in rs or []:
                if r.get("correct") is not None:
                    rows.append({"made_on": made, "symbol": r["symbol"], "action": r["action"],
                                 "return_pct": r.get("return_%"), "excess_pct": r.get("excess_%"), "correct": r["correct"]})
    bt = sorted((ROOT / "reports").glob("backtest_*.json"))
    b = json.loads(bt[-1].read_text()) if bt else {}
    return clean({"picks": rows, "backtest": {k: b.get(k) for k in ("test_period_start", "old_rules_on_test", "learned_on_test")}})


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings():
    cfg = load_cfg()
    return {"max_order_value_pkr": cfg["risk"]["max_order_value_pkr"],
            "max_new_buys": cfg["brief"].get("max_new_buys", 3),
            "dashboard_refresh_at": cfg["brief"].get("dashboard_refresh_at", "00:00"),
            "watchlist": cfg["watchlist"],
            "positions": [{"symbol": s, "qty": p["qty"], "avg_cost": p.get("avg_cost")}
                          for s, p in (cfg.get("positions") or {}).items()]}


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    import yaml
    save_overrides({"risk": {"max_order_value_pkr": int(body["max_order_value_pkr"])},
                    "brief": {"max_new_buys": int(body["max_new_buys"]),
                              "dashboard_refresh_at": str(body["dashboard_refresh_at"]).strip()},
                    "watchlist": [w.strip().upper() for w in body["watchlist"] if w.strip()]})
    cur = yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) or {}
    cur["positions"] = {p["symbol"].strip().upper(): {"qty": int(p["qty"] or 0),
                                                       "avg_cost": float(p["avg_cost"]) if p.get("avg_cost") not in (None, "") else None}
                        for p in body["positions"] if str(p.get("symbol", "")).strip()}
    OVERRIDES.write_text(yaml.safe_dump(cur, sort_keys=False), encoding="utf-8")
    return get_settings()


def run(port=8000):
    import uvicorn
    import webbrowser
    threading.Timer(2, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    run()
