# PropPulse (Standalone v2 — Phases 1–4 Complete)

Mobile-first daily player props and Same-Game Parlay (SGP) builder powered by free ESPN public feeds (zero paid odds API keys required) and extracted BetIQ quantitative engines (`devig.py`, `promo_engine.py`, `sgp_ev_engine.py`, `kelly.py`, `fanduel_parser.py`, `nba_game_sim.py`, `nfl_game_sim.py`, `projection_engine.py`).

## What's Included
- **Phase 1 (Zero-Key Live Props & Injuries)**: `GET /api/props/daily` fetches live NBA, NFL, and NHL games, Last 10 player game logs, and injury reports from free ESPN endpoints with 15-minute SQLite caching.
- **Phase 2 (Real Book Lines Without API Burn)**: Built-in text bet-slip scanner (`POST /api/scan-slip/text`), optional screenshot OCR/Claude Vision scanner (`POST /api/scan-slip/image`), and optional cached TheOddsAPI support (`GET /api/odds/live`).
- **Phase 3 (Persistent Tracker, Auto-Settle & Monte Carlo SGP)**: Standard SQLite ticket & bankroll persistence (`backend/db.py`), ESPN box-score auto-settlement (`POST /api/tickets/auto-settle`), and a 10,000-trial correlated Gaussian-copula SGP simulator (`POST /api/sgp/simulate`).
- **Phase 4 (Installable Mobile PWA & Cloud Hosting)**: Web app manifest, service worker, app icons, optional `PROPPULSE_PASSCODE` lock, plus ready-to-deploy `Dockerfile`, `render.yaml`, and `railway.toml`.

## Run Locally
### Mac / Linux
```bash
bash START.sh
```
### Windows
Double-click `START.bat`.

Open `http://localhost:8000` in your browser.

## Install on Your Phone (PWA)
1. Deploy this folder to **Render** (Blueprint using `render.yaml`) or **Railway** (`railway.toml`), optionally setting `PROPPULSE_PASSCODE` in environment variables.
2. Open your deployed URL in Safari (iOS) or Chrome (Android).
3. Tap **Share -> Add to Home Screen** (iOS) or **Install App** (Android) to launch PropPulse full-screen like a native app.
