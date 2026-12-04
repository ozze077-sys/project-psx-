"""PSX Trading Assistant.

  python main.py analyze                 # signals for your watchlist
  python main.py watch --every 300       # re-check alerts / stop-loss every 5 min
  python main.py trade                   # analyse, then offer orders for BUY/SELL signals (asks you each time)
  python main.py order BUY OGDC 100 310  # one manual order through AKD Trade
  python main.py record                  # open AKD Trade with the Playwright recorder to capture selectors
"""
import argparse
import subprocess
import sys
import time

import yaml

from psx_bot.data import get_history, get_quote
from psx_bot.ai_advisor import review
from psx_bot.strategy import analyse, check_alerts


def load_cfg():
    from psx_bot.config import load_cfg as _load
    return _load()


def run_analysis(cfg, quiet=False, use_ai=True):
    signals = []
    for sym in cfg["watchlist"]:
        try:
            q = get_quote(sym)
            h = get_history(sym)
            sig = analyse(sym, h, q, cfg)
            signals.append(sig)
            for msg in check_alerts(sym, sig.price, cfg):
                print(f"  ALERT: {msg}")
            if not quiet or sig.action != "HOLD":
                print(f"{sym:<7} {sig.action:<5} PKR {sig.price:>9.2f}  score {sig.score:+d}  | "
                      + "; ".join(sig.reasons))
                if use_ai:
                    sig.ai = review(sig, q, h, cfg)
                    if sig.ai:
                        print(f"        Gemini: {sig.ai.get('verdict')} ({sig.ai.get('confidence')}%) "
                              f"- {sig.ai.get('summary')}")
                        if sig.ai.get("risks"):
                            print("        Risks: " + "; ".join(sig.ai["risks"][:3]))
        except Exception as e:
            print(f"{sym:<7} ERROR {e}")
    return signals


def suggested_qty(sig, cfg):
    if sig.action == "SELL":
        return ((cfg.get("positions") or {}).get(sig.symbol) or {}).get("qty", 0)
    return int(cfg["risk"]["max_order_value_pkr"] // sig.price)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("analyze")
    w = sub.add_parser("watch"); w.add_argument("--every", type=int, default=300)
    sub.add_parser("trade")
    o = sub.add_parser("order")
    o.add_argument("side", choices=["BUY", "SELL", "buy", "sell"])
    o.add_argument("symbol"); o.add_argument("qty", type=int); o.add_argument("price", type=float)
    sub.add_parser("record")
    sub.add_parser("ui")
    sub.add_parser("ui-classic")
    sub.add_parser("brief")
    sub.add_parser("backtest")
    ev = sub.add_parser("evening"); ev.add_argument("--wait", action="store_true")
    sub.add_parser("schedule")
    a = ap.parse_args()
    if a.cmd == "ui":  # FastAPI backend + web frontend on http://127.0.0.1:8000  (API docs: /docs)
        import api; api.run(); return
    if a.cmd == "ui-classic":  # old HTML dashboard on http://127.0.0.1:8050
        import server; server.run(); return
    if a.cmd == "brief":
        from psx_bot.brief import run_brief
        run_brief(load_cfg()); return
    if a.cmd == "backtest":
        from psx_bot.learn import backtest
        backtest(load_cfg()); return
    if a.cmd == "evening":
        from psx_bot.learn import evening
        evening(load_cfg(), wait=a.wait); return
    if a.cmd == "schedule":
        from psx_bot.scheduler import install
        install(); return
    cfg = load_cfg()

    if a.cmd == "analyze":
        run_analysis(cfg)

    elif a.cmd == "watch":
        while True:
            print(time.strftime("\n[%H:%M:%S]"))
            run_analysis(cfg, quiet=True, use_ai=False)  # alerts/stop-loss only, no AI cost
            time.sleep(a.every)

    elif a.cmd == "trade":
        actionable = [s for s in run_analysis(cfg) if s.action != "HOLD"]
        if (cfg.get("ai") or {}).get("require_agreement"):
            agreed = [s for s in actionable if getattr(s, "ai", None) and s.ai.get("verdict") == s.action]
            for s in (x for x in actionable if x not in agreed):
                print(f"Skipping {s.symbol}: Gemini does not agree with {s.action}")
            actionable = agreed
        if not actionable:
            print("\nNo BUY/SELL signals right now.")
            return
        from psx_bot.broker_akd import AKDTrade
        with AKDTrade(cfg) as akd:
            for s in actionable:
                qty = suggested_qty(s, cfg)
                if qty > 0:
                    print("\nReason: " + "; ".join(s.reasons))
                    akd.place_order(s.action, s.symbol, qty, round(s.price, 2))

    elif a.cmd == "order":
        # Task for the bot: open Trade Cast + log in if needed, place the order through Trade Cast with
        # real-value checks, then report what Trade Cast's own log says (FILLED / QUEUED / REJECTED).
        from psx_bot.broker_akd import check_risk, RiskError
        from psx_bot.secrets import load_env
        from psx_bot import tradecast
        load_env()
        side, sym = a.side.upper(), a.symbol.upper()
        try:
            check_risk(side, sym, a.qty, a.price, cfg)   # budget, daily limit, market hours, holdings
        except RiskError as e:
            print(f"BLOCKED by safety limits: {e}"); return
        if not tradecast.start():
            print("Could not open / log in to Trade Cast - order not placed."); return
        ok, msg = tradecast.prepare_order(side, sym, a.qty, a.price, send=True)
        print(("✅ " if ok else "❌ ") + msg)

    elif a.cmd == "record":
        subprocess.run([sys.executable, "-m", "playwright", "codegen", cfg["akd"]["url"]])


if __name__ == "__main__":
    main()
