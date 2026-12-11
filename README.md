# Prop-pulse
AI sports prediction, prop research, projections, trends, and chat-based analysis.

# PropPulse

Mobile-first daily player props and Same-Game Parlay (SGP) builder powered by free public ESPN feeds (zero paid odds API keys required) and quantitative pricing engines extracted from BetIQ.

## Features

- **Zero-Key Daily Props & Injuries**: Automatically pulls live NBA, NFL, and NHL schedules, Last 10 player game logs, and injury reports from free public ESPN endpoints with 15-minute SQLite caching.
- **Interactive L5 / L10 Hit-Rate Charts**: Tap any player to view value-labeled hit/miss bar charts, W/L opponent tags, alternate lines, and a live `-` / `+` line stepper that recalculates hit rates, projections, and no-vig fair odds in real time.
- **Correlated SGP & Parlay Builder**: Detects Same-Game Parlays automatically, runs a 10,000-trial Gaussian-copula Monte Carlo simulation for correlated joint hit probabilities, and supports both FanDuel (void-leg repricing) and DraftKings (full refund) void rules.
- **BetIQ Math Engines**: Built-in 2-way devigging (`devig.py`), profit-boost and no-sweat EV lift scoring (`promo_engine.py`), and Quarter-Kelly stake sizing (`kelly.py`) capped at 5% of bankroll.
- **Bet Slip Scanner**: Paste multi-line sportsbook props directly (free, zero keys) or upload bet-slip screenshots via Claude Vision (`ANTHROPIC_API_KEY`) or local Tesseract OCR.
- **Persistent Tracker & Auto-Settlement**: Logs tickets and bankroll to standard SQLite across devices, tracks Win Rate, ROI, streak, and cumulative P/L, and auto-grades pending tickets against final ESPN box scores.
- **Installable Mobile PWA**: Ships with a web manifest, service worker, app icons, and an optional personal passcode lock (`PROPPULSE_PASSCODE`) for hosting on the web.

## Tech Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, standard SQLite (`WAL` mode)
- **Frontend**: Responsive single-page PWA (Tailwind CSS, Chart.js, Lucide Icons)
- **Math & Simulation**: Extracted BetIQ modules (`devig.py`, `promo_engine.py`, `sgp_ev_engine.py`, `kelly.py`, `fanduel_parser.py`, `nba_game_sim.py`, `nfl_game_sim.py`, `projection_engine.py`) plus a 10,000-trial correlated SGP simulator (`sgp_simulator.py`)

## Project Structure

```text
PropPulse-Standalone/
├── backend/
│   ├── app.py              # FastAPI server (23 endpoints + PWA static routes)
│   ├── db.py               # SQLite persistence for tickets, settings, and cache
│   ├── live_feeds.py       # Free ESPN daily props, injuries, and box-score auto-settle
│   ├── sgp_simulator.py    # 10K-trial correlated Monte Carlo SGP engine
│   ├── slip_scanner.py     # Text parser + optional Vision/OCR screenshot scanner
│   └── engines/            # Extracted BetIQ quantitative modules
├── frontend/
│   ├── index.html          # Mobile-first PropPulse UI wired to FastAPI
│   ├── manifest.json       # PWA install manifest
│   ├── sw.js               # Service worker
│   └── icon-192.png / icon-512.png
├── Dockerfile              # Production container build
├── railway.toml            # Railway deployment config
├── render.yaml             # Render Blueprint config
├── DESIGN.md               # Design token specification
├── START.sh / START.bat    # One-click local launchers
└── requirements.txt
