# PSX Trading Assistant

Personal decision-support tool for the Pakistan Stock Exchange (PSX), with an optional bridge to the AKD Trade Cast desktop app.

## What it does
- **Morning brief** (`python main.py brief`, scheduled Mon–Fri 08:45 PKT via `python main.py schedule`):
  market regime (breadth, advance/decline, KSE-100), sector strength, company announcements
  (results, dividends, director/insider filings), business headlines and USD/PKR read by Gemini,
  combined into a BUY / SELL / HOLD plan with limit price, quantity and stop-loss.
- **Dashboard** (`python main.py ui` → http://127.0.0.1:8000, FastAPI backend + web frontend; API docs at /docs): today's plan, watchlist cards with charts,
  signals, Gemini review, order log.
- **Signals**: SMA trend, RSI, MACD, P/E, stop-loss / take-profit on holdings.
- **Trade Cast bridge** (`psx_bot/tradecast.py`, Java Access Bridge): auto-login (partial password),
  reading watch/log tables, opening order windows. Order filling is **test mode only** and every
  order needs manual approval.

## Daily learning loop
- `python main.py backtest` - data accuracy check + 2-year test + starting factor weights
- `python main.py evening` - grade picks (day 1 and final 5-day result vs the average share),
  update factor weights, write the next trading day's picks in plain language (scheduled 18:30)
- The dashboard also regenerates the report automatically at `brief.dashboard_refresh_at` (default 00:00)
  and has a **Generate report** button.

## Commands
| Command | What it does |
|---|---|
| `python main.py ui` | Dashboard: FastAPI backend + web frontend, http://127.0.0.1:8000 (API docs at `/docs`) |
| `python main.py brief` | Morning brief (news, economy, sectors, today's plan) |
| `python main.py evening` | Daily model report (grade, learn, pick) |
| `python main.py backtest` | Data check + historical test |
| `python main.py schedule` | Register the 08:45 and 18:30 Windows tasks |
| `python -m psx_bot.tradecast start` | Open AKD Trade Cast and auto-login |

## Data sources
PSX Data Portal (daily closing files, company pages, indices, screener), Dawn / Tribune /
Business Recorder RSS, open.er-api.com (USD/PKR), Gemini API.

## Setup
```
pip install -r requirements.txt
copy config.example.yaml config.yaml      # then edit watchlist / positions / limits
setx GEMINI_API_KEY "..."                 # optional, for AI review
setx AKD_USERNAME "..." & setx AKD_PASSWORD "..." & setx AKD_PIN "..."   # only for Trade Cast bridge
```
Secrets are read from environment variables only and are never stored in the repo.

## Safety
- `risk.dry_run: true` by default: order forms are filled but never submitted.
- Hard limits: max order value, max orders/day, PSX market hours, no selling more than you hold.
- Signals are **not backtested** yet. This is not investment advice.
