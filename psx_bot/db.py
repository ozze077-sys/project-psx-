"""SQLite store (psx.db) - fast local copy of everything the dashboard reads.

Tables
  prices      every stock, every trading day (from PSX daily closing files)  -> instant history queries
  files       which daily files are already imported (incremental sync)
  quotes      company-page data (price, P/E, YTD, announcements...) with fetch time -> no repeat PSX calls
  ai          AI opinions (Groq / Gemini) per stock per day -> repeat questions are instant
"""
import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path

import pandas as pd

DB = Path(__file__).resolve().parent.parent / "psx.db"
_lock = threading.RLock()   # re-entrant: a bot that already holds it can log without freezing every bot

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
  date TEXT, symbol TEXT, sector TEXT, name TEXT,
  open REAL, high REAL, low REAL, close REAL, volume REAL,
  PRIMARY KEY (date, symbol));
CREATE INDEX IF NOT EXISTS ix_prices_symbol ON prices(symbol, date);
CREATE TABLE IF NOT EXISTS files (name TEXT PRIMARY KEY, rows INTEGER, imported_at TEXT);
CREATE TABLE IF NOT EXISTS quotes (symbol TEXT PRIMARY KEY, fetched_at TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS ai (symbol TEXT, day TEXT, model TEXT, created_at TEXT, data TEXT,
  PRIMARY KEY (symbol, day, model));
"""


def connect():
    con = sqlite3.connect(DB, timeout=30, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    return con


def _parse(path):
    rows = []
    for line in path.read_text(encoding="latin1").splitlines():
        p = line.split("|")
        if len(p) > 8 and p[7]:
            try:
                rows.append((dt.datetime.strptime(p[0], "%d%b%Y").strftime("%Y-%m-%d"), p[1].strip(), p[2].strip(),
                             p[3].strip(), float(p[4] or 0), float(p[5] or 0), float(p[6] or 0),
                             float(p[7]), float(p[8] or 0)))
            except ValueError:
                pass
    return rows


def sync_prices(files):
    """Import any daily files not yet in the database. Returns number of new files."""
    with _lock, connect() as con:
        done = {r[0] for r in con.execute("SELECT name FROM files")}
        new = [f for f in files if f.name not in done]
        for f in new:
            rows = [r for r in _parse(f) if r[7] > 0]
            con.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?,?,?)", rows)
            con.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)",
                        (f.name, len(rows), dt.datetime.now().isoformat(timespec="seconds")))
        return len(new)


def load_market():
    with connect() as con:
        df = pd.read_sql("SELECT date, symbol, sector, name, open, high, low, close, volume FROM prices", con)
    df["date"] = pd.to_datetime(df["date"])
    return df


def history(symbol):
    with connect() as con:
        df = pd.read_sql("SELECT date, open, high, low, close, volume FROM prices WHERE symbol=? ORDER BY date",
                         con, params=(symbol.upper(),))
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")


def latest_date():
    with connect() as con:
        r = con.execute("SELECT MAX(date) FROM prices").fetchone()
    return r[0]


# ------------------------------------------------------------------ quotes cache
def quote_get(symbol, max_age_min=15):
    with connect() as con:
        r = con.execute("SELECT fetched_at, data FROM quotes WHERE symbol=?", (symbol.upper(),)).fetchone()
    if not r:
        return None
    age = (dt.datetime.now() - dt.datetime.fromisoformat(r[0])).total_seconds() / 60
    if max_age_min is not None and age > max_age_min:
        return None
    q = json.loads(r[1])
    q["fetched_at"] = r[0]
    return q


def quote_put(symbol, q):
    with _lock, connect() as con:
        con.execute("INSERT OR REPLACE INTO quotes VALUES (?,?,?)",
                    (symbol.upper(), dt.datetime.now().isoformat(timespec="seconds"), json.dumps(q, default=str)))


# ------------------------------------------------------------------ AI cache
def ai_get(symbol, model, day=None):
    day = day or str(dt.date.today())
    with connect() as con:
        r = con.execute("SELECT data, created_at FROM ai WHERE symbol=? AND day=? AND model=?",
                        (symbol.upper(), day, model)).fetchone()
    if not r:
        return None
    d = json.loads(r[0])
    d["cached_at"] = r[1]
    return d


def ai_put(symbol, model, data, day=None):
    with _lock, connect() as con:
        con.execute("INSERT OR REPLACE INTO ai VALUES (?,?,?,?,?)",
                    (symbol.upper(), day or str(dt.date.today()), model,
                     dt.datetime.now().isoformat(timespec="seconds"), json.dumps(data, default=str)))


def stats():
    with connect() as con:
        return {"prices": con.execute("SELECT COUNT(*) FROM prices").fetchone()[0],
                "days": con.execute("SELECT COUNT(DISTINCT date) FROM prices").fetchone()[0],
                "symbols": con.execute("SELECT COUNT(DISTINCT symbol) FROM prices").fetchone()[0],
                "quotes": con.execute("SELECT COUNT(*) FROM quotes").fetchone()[0],
                "ai_answers": con.execute("SELECT COUNT(*) FROM ai").fetchone()[0],
                "latest_day": latest_date(), "size_mb": round(DB.stat().st_size / 1e6, 1) if DB.exists() else 0}
