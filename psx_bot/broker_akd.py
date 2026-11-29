"""Place orders on the AKD Trade web platform with Playwright.

Safety design:
  * every order is shown to you and needs you to type 'yes'
  * hard limits: max order value, max orders per day, PSX market hours
  * dry_run (default) fills the form but never clicks submit
  * credentials come from env vars, never from files
  * the browser profile is kept in ./.akd_profile so you stay logged in (OTP once)
"""
import csv
import datetime as dt
import os
from pathlib import Path

LOG = Path("trades_log.csv")
PROFILE = Path(".akd_profile")


class RiskError(Exception):
    pass


def market_open(now=None) -> bool:
    """PSX regular session (PKT). Mon-Thu 09:30-15:30, Fri 09:15-16:30 (incl. break)."""
    now = now or dt.datetime.now()
    wd, t = now.weekday(), now.time()
    if wd < 4:
        return dt.time(9, 30) <= t <= dt.time(15, 30)
    if wd == 4:
        return dt.time(9, 15) <= t <= dt.time(16, 30)
    return False


def _orders_today() -> int:
    if not LOG.exists():
        return 0
    today = dt.date.today().isoformat()
    with LOG.open() as f:
        return sum(1 for r in csv.DictReader(f) if r["time"].startswith(today) and r["status"] == "SUBMITTED")


def _log(side, symbol, qty, price, status, note=""):
    new = not LOG.exists()
    with LOG.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "side", "symbol", "qty", "price", "value", "status", "note"])
        w.writerow([dt.datetime.now().isoformat(timespec="seconds"), side, symbol, qty, price,
                    round(qty * price, 2), status, note])


def check_risk(side, symbol, qty, price, cfg):
    r = cfg["risk"]
    value = qty * price
    if qty <= 0 or price <= 0:
        raise RiskError("Quantity and price must be positive")
    if value > r["max_order_value_pkr"]:
        raise RiskError(f"Order value PKR {value:,.0f} exceeds limit PKR {r['max_order_value_pkr']:,.0f}")
    if _orders_today() >= r["max_orders_per_day"]:
        raise RiskError(f"Daily order limit ({r['max_orders_per_day']}) reached")
    if not market_open():
        raise RiskError("PSX market is closed now")
    if side == "SELL":
        held = ((cfg.get("positions") or {}).get(symbol) or {}).get("qty", 0)
        if qty > held:
            raise RiskError(f"Trying to sell {qty} {symbol} but positions list shows only {held}")


class AKDTrade:
    def __init__(self, cfg, headless=False):
        self.cfg = cfg
        self.sel = cfg["akd"]["selectors"]
        self.headless = headless
        self._pw = self._ctx = self.page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(str(PROFILE), headless=self.headless)
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self.login()
        return self

    def __exit__(self, *exc):
        self._ctx.close()
        self._pw.stop()

    def login(self):
        p, s = self.page, self.sel
        p.goto(self.cfg["akd"]["url"], wait_until="domcontentloaded")
        if p.locator(s["logged_in_marker"]).count():
            return  # session still valid
        user, pwd = os.getenv("AKD_USERNAME"), os.getenv("AKD_PASSWORD")
        if not (user and pwd):
            raise RuntimeError("Set AKD_USERNAME and AKD_PASSWORD environment variables")
        p.fill(s["username"], user)
        p.fill(s["password"], pwd)
        p.click(s["login_button"])
        print("If AKD asks for an OTP / captcha, complete it in the browser window...")
        p.wait_for_selector(s["logged_in_marker"], timeout=180_000)
        print("Logged in to AKD Trade.")

    def place_order(self, side, symbol, qty, price, confirmed=False):
        """Returns (ok, message). confirmed=True means the user already approved (dashboard dialog)."""
        side = side.upper()
        try:
            check_risk(side, symbol, qty, price, self.cfg)
        except RiskError as e:
            print(f"BLOCKED: {e}")
            _log(side, symbol, qty, price, "BLOCKED", str(e))
            return False, f"Blocked: {e}"

        if not confirmed:
            print(f"\n  ORDER >>> {side} {qty} x {symbol} @ PKR {price}  (value PKR {qty * price:,.0f})")
            if input("  Type 'yes' to place this order: ").strip().lower() != "yes":
                _log(side, symbol, qty, price, "CANCELLED", "user declined")
                print("  Cancelled.")
                return False, "Cancelled"

        p, s = self.page, self.sel
        p.click(s["open_buy"] if side == "BUY" else s["open_sell"])
        p.fill(s["symbol"], symbol)
        p.keyboard.press("Enter")
        p.fill(s["quantity"], str(qty))
        p.fill(s["price"], str(price))

        if self.cfg["risk"]["dry_run"]:
            p.screenshot(path=f"dryrun_{symbol}_{side}.png")
            _log(side, symbol, qty, price, "DRY_RUN", "form filled, not submitted")
            print("  DRY RUN: form filled but NOT submitted (screenshot saved). "
                  "Set risk.dry_run: false to trade for real.")
            return False, "Dry run: order form filled but NOT submitted (screenshot saved)"

        p.click(s["submit_order"])
        if s.get("confirm_order"):
            p.click(s["confirm_order"], timeout=10_000)
        p.wait_for_timeout(2000)
        p.screenshot(path=f"order_{dt.datetime.now():%Y%m%d_%H%M%S}_{symbol}.png")
        _log(side, symbol, qty, price, "SUBMITTED")
        print("  Order submitted. Check the order book in AKD Trade to confirm it was accepted.")
        return True, "Order submitted. Check the AKD order book to confirm it was accepted."
