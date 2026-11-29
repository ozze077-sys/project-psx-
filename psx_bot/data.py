"""Market data from the PSX Data Portal (dps.psx.com.pk)."""
import datetime as dt
import io
import json
import re
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

BASE = "https://dps.psx.com.pk"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) psx-assistant"}


def _num(text):
    """'1,209,498' / '5.08' / '19.11%' -> float, or None."""
    if text is None:
        return None
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", text.replace("Rs.", ""))
    return float(m.group().replace(",", "")) if m else None


def get_quote(symbol: str) -> dict:
    """Current price + key stats and fundamentals from the company page."""
    r = requests.get(f"{BASE}/company/{symbol}", headers=HEADERS, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    stats = {}
    for item in soup.select(".stats_item"):
        label = item.select_one(".stats_label")
        value = item.select_one(".stats_value")
        if label and value:
            key = label.get_text(" ", strip=True).rstrip("*^ ").strip()
            stats.setdefault(key, value.get_text(" ", strip=True))  # first = REG market

    price_el = soup.select_one(".quote__close")
    price = _num(price_el.get_text()) if price_el else None
    if price is None:  # fallback: last close in stats
        price = _num(stats.get("Close")) or _num(stats.get("LDCP"))

    # Recent company announcements (results, dividends, board meetings, director dealings...)
    anns = []
    for row in soup.select("#announcementsTab table tbody tr"):
        tds = row.select("td")
        if len(tds) >= 2:
            try:
                d = dt.datetime.strptime(tds[0].get_text(strip=True), "%b %d, %Y").date()
            except ValueError:
                continue
            pdf = next((a["href"] for a in row.select("a[href]") if a["href"].endswith(".pdf")), None)
            anns.append({"date": d.isoformat(), "title": tds[1].get_text(" ", strip=True),
                         "pdf": BASE + pdf if pdf else None})
    anns.sort(key=lambda a: a["date"], reverse=True)

    return {
        "symbol": symbol,
        "price": price,
        "pe": _num(stats.get("P/E Ratio (TTM)")),
        "change_1y_pct": _num(stats.get("1-Year Change")),
        "ytd_pct": _num(stats.get("YTD Change")),
        "range_52w": stats.get("52-WEEK RANGE"),
        "volume": _num(stats.get("Volume")),
        "announcements": anns,
        "raw": stats,
    }


# ---------------------------------------------------------------- market-wide data
def load_market() -> pd.DataFrame:
    """Every stock, every cached trading day: columns date, symbol, sector, name, open, high, low, close, volume."""
    _ensure_daily_files()
    files = sorted(MKT_DIR.glob("*.lis"))
    # Parsing ~500 text files is slow; keep one combined copy and rebuild only when files change.
    cache = MKT_DIR.parent / "market.pkl"
    key = f"{len(files)}|{files[-1].name if files else ''}"
    if cache.exists():
        try:
            saved_key, df = pd.read_pickle(cache)
            if saved_key == key:
                return df
        except Exception:
            pass
    rows = []
    for f in files:
        for line in f.read_text(encoding="latin1").splitlines():
            p = line.split("|")
            if len(p) > 8 and p[7]:
                try:
                    rows.append((dt.datetime.strptime(p[0], "%d%b%Y"), p[1].strip(), p[2].strip(),
                                 p[3].strip(), float(p[4] or 0), float(p[5] or 0), float(p[6] or 0),
                                 float(p[7]), float(p[8] or 0)))
                except ValueError:
                    pass
    df = pd.DataFrame(rows, columns=["date", "symbol", "sector", "name", "open", "high", "low", "close", "volume"])
    df = df[df["close"] > 0]
    pd.to_pickle((key, df), cache)
    return df


def sector_names() -> dict:
    """PSX sector code -> name (e.g. '0804' -> 'CEMENT'), cached."""
    cache = Path(".cache") / "sectors.json"
    if cache.exists():
        return json.loads(cache.read_text())
    r = requests.get(f"{BASE}/screener", headers=HEADERS, timeout=60)
    soup = BeautifulSoup(r.text, "html.parser")
    names = {}
    for sel in soup.find_all("select", {"name": "sector"}):
        for o in sel.find_all("option"):
            if re.fullmatch(r"\d{4}", o.get("value") or ""):
                names[o["value"]] = o.get_text(strip=True).title()
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(json.dumps(names))
    return names


def get_indices() -> dict:
    """Current index levels: {'KSE100': {'current':..., 'change_pct':...}, ...}"""
    r = requests.get(f"{BASE}/indices", headers=HEADERS, timeout=60)
    soup = BeautifulSoup(r.text, "html.parser")
    out = {}
    t = soup.find("table")
    for row in t.select("tbody tr") if t else []:
        td = [x.get_text(" ", strip=True) for x in row.select("td")]
        if len(td) >= 6:
            out[td[0]] = {"current": _num(td[3]), "change": _num(td[4]), "change_pct": _num(td[5])}
    return out


def company_name(symbol: str) -> str | None:
    """Company name for a symbol from the latest cached PSX daily file (e.g. PPL -> 'Pak Petroleum')."""
    files = sorted(MKT_DIR.glob("*.lis"))
    if not files:
        _ensure_daily_files()
        files = sorted(MKT_DIR.glob("*.lis"))
    for line in files[-1].read_text(encoding="latin1").splitlines() if files else []:
        p = line.split("|")
        if len(p) > 3 and p[1].strip() == symbol.upper():
            return p[3].strip()
    return None


def get_usd_pkr() -> float | None:
    try:
        return requests.get("https://open.er-api.com/v6/latest/USD", timeout=30).json()["rates"]["PKR"]
    except Exception:
        return None


def get_history(symbol: str) -> pd.DataFrame:
    """Daily closing prices (oldest -> newest) as a DataFrame with 'close' and 'volume'.

    Tries the PSX JSON endpoint first; if PSX changes it, falls back to opening the
    company page in a headless browser and capturing the chart's data request.
    """
    df = _history_from_daily_files(symbol)
    if len(df) >= 30:
        return df
    return _history_via_browser(symbol)  # fallback (needs: python -m playwright install chromium)


# ---- Daily closing files: https://dps.psx.com.pk/download/mkt_summary/YYYY-MM-DD.Z (zip)
# One small file per trading day holds every stock's OHLC + volume. Cached in .cache/mkt/.
MKT_DIR = Path(".cache") / "mkt"
HISTORY_DAYS = int(__import__("os").getenv("PSX_HISTORY_DAYS", "260"))  # calendar days to look back
_mkt_lock = threading.Lock()
_TODAY_MISS = {}


def _fetch_day(day: dt.date):
    """Return path to the cached day file, '' if no trading that day, None on network error."""
    f = MKT_DIR / f"{day}.lis"
    miss = MKT_DIR / f"{day}.none"
    if time.time() - _TODAY_MISS.get(day, 0) < 1800:
        return ""
    if f.exists():
        return f
    if miss.exists():
        return ""
    try:
        r = requests.get(f"{BASE}/download/mkt_summary/{day}.Z", headers=HEADERS, timeout=60)
    except Exception:
        return None
    if r.status_code == 200 and r.content[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(r.content))
        f.write_bytes(z.read(z.namelist()[0]))
        return f
    if r.status_code == 404 and day < dt.date.today():
        miss.touch()  # holiday / weekend - remember so we don't ask again
    elif r.status_code == 404:
        _TODAY_MISS[day] = time.time()  # today's file not published yet - re-check in 30 min
    return ""


def _ensure_daily_files():
    MKT_DIR.mkdir(parents=True, exist_ok=True)
    today = dt.date.today()
    days = [today - dt.timedelta(d) for d in range(HISTORY_DAYS)]
    days = [d for d in days if d.weekday() < 5]
    with _mkt_lock, ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(_fetch_day, days))


def _history_from_daily_files(symbol: str) -> pd.DataFrame:
    _ensure_daily_files()
    files = sorted(MKT_DIR.glob("*.lis"))
    # Parsing ~500 text files is slow; keep one combined copy and rebuild only when files change.
    cache = MKT_DIR.parent / "market.pkl"
    key = f"{len(files)}|{files[-1].name if files else ''}"
    if cache.exists():
        try:
            saved_key, df = pd.read_pickle(cache)
            if saved_key == key:
                return df
        except Exception:
            pass
    rows = []
    for f in files:
        for line in f.read_text(encoding="latin1").splitlines():
            p = line.split("|")
            # DATE|SYMBOL|SECTOR|NAME|OPEN|HIGH|LOW|CLOSE|VOLUME|LDCP|...
            if len(p) > 8 and p[1].strip() == symbol:
                rows.append((dt.datetime.strptime(p[0], "%d%b%Y"), float(p[7]), float(p[8] or 0)))
                break
    df = pd.DataFrame(rows, columns=["date", "close", "volume"]).set_index("date").sort_index()
    return df[df["close"] > 0]


def _to_frame(rows) -> pd.DataFrame:
    # rows look like [unix_ts, close, volume, (open)] newest first
    df = pd.DataFrame([r[:3] for r in rows], columns=["ts", "close", "volume"])
    df["date"] = pd.to_datetime(df["ts"], unit="s")
    return df.set_index("date").sort_index()[["close", "volume"]].astype(float)


def _history_via_browser(symbol: str) -> pd.DataFrame:
    from playwright.sync_api import sync_playwright

    captured = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        def on_response(resp):
            if "timeseries" in resp.url and "json" in resp.headers.get("content-type", ""):
                try:
                    captured.append((resp.url, resp.json()))
                except Exception:
                    pass

        page.on("response", on_response)
        page.goto(f"{BASE}/company/{symbol}", wait_until="networkidle")
        for rng in ("3Y", "1Y"):  # ask the chart for a long range
            loc = page.locator(f".chart__range__item[data-name='{rng}']")
            if loc.count():
                loc.first.click()
                page.wait_for_timeout(2500)
                break
        browser.close()

    eod = [d for u, d in captured if "eod" in u] or [d for _, d in captured]
    if not eod:
        raise RuntimeError(f"Could not load price history for {symbol}")
    rows = max((d.get("data", []) for d in eod), key=len)
    return _to_frame(rows)


if __name__ == "__main__":
    print(get_quote("OGDC"))
    print(get_history("OGDC").tail())
    time.sleep(0)
