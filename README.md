# Prop-pulse
AI sports prediction, prop research, projections, trends, and chat-based analysis.

# PropPulse

Mobile-first daily player props and Same-Game Parlay (SGP) builder powered by free public ESPN feeds (zero paid odds API keys required) and quantitative pricing engines extracted from BetIQ.

## Features

- **Zero-Key Daily Props & Injuries**: Automatically pulls live NBA, NFL, and NHL schedules, Last 10 player game logs, and injury reports from free public ESPN endpoints with 15-minute SQLite caching.
- **Interactive L5 / L10 Hit-Rate Charts**: Tap any player to view value-labeled hit/miss bar charts, W/L opponent tags, alternate lines, and a live `-` / `+` line stepper that recalculates hit rates, projections, and no-vig fair odds in real time.
- **Correlated SGP & Parlay Builder**: Detects Same-Game Parlays automatically, runs a 10,000-trial Gaussian-copula Monte Carlo simulation for correlated joint hit probabilities, and supports both FanDuel (void-leg repricing) and DraftKings (full refund) void rules.
- **BetIQ Math Engines**: Built-in 2-way devigging (`devig.py`), profit-boost and no-sweat EV lift scoring (`promo_engine.py`), and Quarter-Kelly stake sizing (`kelly.py`) capped at 5% of bankroll.
- **Bet Slip Scanner**: Paste multi-line sportsbook props directly (free, zero keys) or upload bet-slip screenshots via Claude Vision (requires both `PROPPULSE_VISION_OPT_IN=true` and `ANTHROPIC_API_KEY`) or local Tesseract OCR.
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

## Keyless research and market prices

Open a pregame slate to record the first forecast per version, league, game, player and market. Repeated loads never overwrite it. The player sheet explains the projection. Coverage measures input availability, not accuracy. The history window depends on the provider. The opponent estimate uses other available players' historical results, not a league-wide defensive ranking. Adjustments are provisional and capped. They have not been proven to beat the prior projection.

The sheet accepts current American prices from one book at a time. Pasted or locally scanned legs can also be matched by league, player and stat. Confirm the lines and current prices on the slip before importing. An inferred default price cannot enter the market rankings. Docker includes Tesseract. For non-Docker installations install the Tesseract executable separately for OCR. Text entry works without OCR.

- Price comparisons use the best currently recorded price for the selected side at the same line. The board defaults to the latest current line. Tap another book's line to compare there. The first observed line may differ from the sportsbook opener.
- A two-sided price uses the same book's no-vig probability. A single price uses the break-even probability. Edge is in percentage points. EV includes push probability. Prices expire after 15 minutes or at tipoff. A model-only price is a fair-odds estimate.
- Sorted edge and EV views exclude unpriced markets. The slip suppresses Kelly and actionable EV for unconfirmed, whole-line or combined prices. A pushed single is void. Mixed win/push tickets remain pending for manual repricing. Missing or ambiguous results stay pending.

### Optional local inputs

No live sportsbook provider is enabled by default. If you have a permitted price export, point PROPPULSE_MARKET_FILE at a local JSON array. Use the exact forecastId from /api/props/daily and replace the example time with the observation time including timezone. A feed label records provenance only. The app cannot authenticate the book or confirm execution.

```json
[{"forecast":"context-1|NBA|42|1|PTS","book":"Example","observedAt":"2026-12-14T19:00:00-05:00","line":21.5,"over":115,"under":-130}]
```

PROPPULSE_CONTEXT_FILE optionally points to a local array keyed by gameId and playerId. Records expire after an hour. Ratios are expected versus historical level, where 1 is unchanged. Omit unknowns. Supported fields include lineupUsageRatio, paceRatio (NBA), powerPlayTimeRatio and goalieGoalsAllowedRatio (NHL), redZoneShareRatio, outdoors and windKmh (NFL). Inputs apply when the slate is built. Refresh after changing the file.

```json
[{"gameId":"42","playerId":"1","observedAt":"2026-12-14T19:00:00-05:00","paceRatio":1.04}]
```

### Performance and validation

The Stats tab separates model, manual and feed results. Daily slate loads trigger background checks for unresolved games at most every 15 minutes per process, starting two hours after scheduled start. No always-on scheduler is required. Games never loaded pregame are not reconstructed. The dashboard uses decisions for accuracy and conditional Brier score, all completed values for mean absolute error, and one unit per priced model lean at the first quote per source for paper ROI. Actual ticket profit stays separate. An adjustment flagged for review increased average error over at least 50 results. This is a diagnostic, not causal evidence.

Set PROPPULSE_DB_PATH on persistent storage to retain history across container replacements. The default free deployment does not provision a persistent volume. The SQLite history is shared by users of this instance. Use the existing personal passcode for a private deployment.

Run from backend with Python 3.12. Choose a cutoff and candidate before examining the holdout. This example halves the minutes effect on stored forecasts without changing the running model.

```sh
python -m unittest discover -v
python backtest.py context-1 2027-02-01 Minutes 0.5
```

Compare holdout error, affected counts and multiple time windows before changing weights. Empty results mean no eligible outcomes yet. There is no automatic promotion or weight update.
