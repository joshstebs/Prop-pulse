"""
PropPulse Standalone Backend (Phases 1 through 4 Complete)
- Phase 1: Live zero-key ESPN daily props + free injury filtering (/api/props/daily)
- Phase 2: Slip scanner (text + screenshot OCR/Vision) & optional TheOddsAPI (/api/scan-slip/*, /api/odds/live)
- Phase 3: Persistent SQLite tracker, ESPN auto-settlement & 10K Monte Carlo SGP sim (/api/tickets/*, /api/sgp/simulate)
- Phase 4: Installable mobile PWA routes + optional personal passcode gate (/api/auth/unlock)
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import db
import live_feeds
import research
from open_model_reference import parse_model_reference
from exchange_reference import parse_exchange_reference, URL as EXCHANGE_URL, ATTRIBUTION as EXCHANGE_CREDIT
from datetime import datetime
from zoneinfo import ZoneInfo
import sgp_simulator
import slip_scanner
from engines import promo_engine

db.init_db()
research.init()

app = FastAPI(title="PropPulse API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

MAX_SLIP_IMAGE_BYTES = 10 * 1024 * 1024

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

# Optional personal passcode session token (set PROPPULSE_PASSCODE env var on cloud hosts)
_SESSION_SECRET = os.environ.get("PROPPULSE_SESSION_SECRET") or secrets.token_hex(24)


def _expected_token() -> str:
    code = os.environ.get("PROPPULSE_PASSCODE", "").strip()
    if not code:
        return ""
    return hmac.new(_SESSION_SECRET.encode(), code.encode(), hashlib.sha256).hexdigest()


def verify_access(x_proppulse_token: str | None = Header(default=None)) -> None:
    expected = _expected_token()
    if not expected:
        return
    if not x_proppulse_token or not hmac.compare_digest(x_proppulse_token, expected):
        raise HTTPException(status_code=401, detail="Passcode required")


# ── Models ───────────────────────────────────────────────────────────────────

class UnlockRequest(BaseModel):
    passcode: str


class SettingsUpdate(BaseModel):
    bankroll: float | None = None
    odds_api_key: str | None = None


class SlipLeg(BaseModel):
    slateDate: str = ""
    priceSource: str = "model"
    legKey: str = ""
    propId: str = ""
    playerId: str = ""
    player: str
    team: str = ""
    headshot: str = ""
    league: str = "NBA"
    gameId: str = "custom"
    matchup: str = ""
    statLabel: str
    side: str
    line: float
    odds: int
    trueProb: float = 0.54


class TicketCreate(BaseModel):
    id: str | None = None
    createdAt: str | None = None
    hasSgp: bool = False
    odds: int
    decimalOdds: float
    promoLabel: str = "No Boost"
    stake: float
    potentialPayout: float
    status: str = "pending"
    profit: float = 0.0
    legs: list[SlipLeg]


class SettleRequest(BaseModel):
    outcome: str


class SimulateSgpRequest(BaseModel):
    legs: list[SlipLeg]
    stake: float = 25.0
    promoType: str = "none"
    bookVoidRule: str = "fanduel"
    nTrials: int = 10000


class ScanTextRequest(BaseModel):
    text: str
    league: str = "NBA"
    matchup: str = "Custom Game"


# ── Frontend & PWA Static Routes (Phase 4) ──────────────────────────────────

@app.get("/")
def serve_frontend():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse(FRONTEND_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    return FileResponse(FRONTEND_DIR / "sw.js", media_type="application/javascript")


@app.get("/icon-192.png")
def serve_icon_192():
    return FileResponse(FRONTEND_DIR / "icon-192.png", media_type="image/png")


@app.get("/icon-512.png")
def serve_icon_512():
    return FileResponse(FRONTEND_DIR / "icon-512.png", media_type="image/png")


# ── Health & Auth (Phase 4) ─────────────────────────────────────────────────

@app.get("/api/health")
def health():
    s = db.get_settings()
    return {
        "status": "ok",
        "version": "2.0.0",
        "paid_odds_api_required": False,
        "odds_api_enabled": s["odds_api_enabled"],
        "passcode_enabled": s["passcode_enabled"],
    }


@app.post("/api/auth/unlock")
def unlock(req: UnlockRequest):
    code = os.environ.get("PROPPULSE_PASSCODE", "").strip()
    if not code:
        return {"unlocked": True, "token": ""}
    # Compare bytes: compare_digest raises TypeError on non-ASCII str input.
    if not hmac.compare_digest(req.passcode.strip().encode("utf-8"), code.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid passcode")
    return {"unlocked": True, "token": _expected_token()}


# ── Phase 1: Live Zero-Key Daily Props & Injuries ───────────────────────────

@app.get("/api/props/daily", dependencies=[Depends(verify_access)])
def get_daily_props(
    background: BackgroundTasks,
    include_out: bool = Query(default=False),
    force_refresh: bool = Query(default=False),
):
    background.add_task(research.settle,live_feeds._fetch_json,live_feeds._bulk_rows)
    return research.capture(live_feeds.build_daily_props(include_out=include_out, force_refresh=force_refresh))


# ── Phase 2: Slip Scanner & Optional Odds API ───────────────────────────────

@app.post("/api/scan-slip/text", dependencies=[Depends(verify_access)])
def scan_slip_text(req: ScanTextRequest):
    legs = slip_scanner.parse_slip_text(req.text, default_league=req.league, default_matchup=req.matchup)
    return {"method": "text_parser", "count": len(legs), "legs": legs}


@app.post("/api/scan-slip/image", dependencies=[Depends(verify_access)])
async def scan_slip_image(file: UploadFile = File(...)):
    raw = await file.read(MAX_SLIP_IMAGE_BYTES + 1)
    if len(raw) > MAX_SLIP_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Screenshot is too large (10 MB max)")
    return slip_scanner.scan_slip_image_bytes(raw, content_type=file.content_type or "image/png")


@app.get("/api/odds/model-reference", dependencies=[Depends(verify_access)])
def get_model_reference(league: str = Query(default="nfl", pattern="^(nba|nfl|nhl)$"),
                        market: str = Query(default="picks", pattern="^(picks|best-bets|prop-bets)$")):
    # Explicitly separate from sportsbook lines and from the primary slate.
    now = datetime.now(ZoneInfo("America/Toronto"))
    cache_key = f"external_model_{league}_{market}_{now.date()}"
    cached = db.get_cache(cache_key, max_age_seconds=900)
    if cached is not None:
        payload = cached["payload"]
    else:
        try:
            payload = live_feeds._fetch_json(f"https://betbetter.world/{league}/{market}?format=json&free=1", timeout=8)
            parse_model_reference(payload, league, now.date(), now)
            db.set_cache(cache_key, {"payload":payload})
        except Exception:
            raise HTTPException(status_code=503, detail="Independent model feed unavailable")
    try:
        items = parse_model_reference(payload, league, now.date(), now)
    except Exception:
        raise HTTPException(status_code=503, detail="Independent model feed stale")
    return {"source":"Bet Better (CC BY 4.0)", "oddsKind":"external_model_estimate",
            "completeSlate":False, "marketFeed":market, "items":items}


@app.get("/api/odds/exchange-reference", dependencies=[Depends(verify_access)])
def get_exchange_reference(league: str = Query(default="nfl", pattern="^(nba|nfl|nhl)$")):
    now = datetime.now(ZoneInfo("America/Toronto"))
    try:
        cache_key = "sportsbookish_csv_v1"
        cached = db.get_cache(cache_key, max_age_seconds=3600)
        if cached is None:
            raw = live_feeds._fetch_text(EXCHANGE_URL, timeout=8)
            if len(raw) > 2000000:
                raise ValueError("Reference dataset too large")
            items = parse_exchange_reference(raw, league, now.date(), now)
            db.set_cache(cache_key, {"csv":raw})
        else:
            items = parse_exchange_reference(cached["csv"], league, now.date(), now)
    except Exception:
        raise HTTPException(status_code=503, detail="Exchange reference unavailable")
    return {"source":EXCHANGE_CREDIT,"oddsKind":"exchange_implied_reference",
            "completeSlate":False,"items":items}


@app.get("/api/odds/live", dependencies=[Depends(verify_access)])
def get_optional_live_odds(sport: str = Query(default="basketball_nba", pattern=r"^[a-z0-9_]{2,64}$")):
    # The sport key is placed in the provider URL path, so only plain sport keys are accepted.
    try:
        return live_feeds.fetch_optional_odds_api(sport_key=sport)
    except (OSError, ValueError):
        raise HTTPException(status_code=502, detail="Odds provider unavailable")


# ── Phase 3: Persistent Tickets, Settings, Auto-Settle & Monte Carlo SGP ────

@app.get("/api/settings", dependencies=[Depends(verify_access)])
def get_settings():
    return db.get_settings()


@app.put("/api/settings", dependencies=[Depends(verify_access)])
def put_settings(req: SettingsUpdate):
    if req.bankroll is not None and req.bankroll >= 10:
        db.update_setting("bankroll", str(round(req.bankroll, 2)))
    if req.odds_api_key is not None:
        db.update_setting("odds_api_key", req.odds_api_key.strip())
    return db.get_settings()


@app.get("/api/tickets", dependencies=[Depends(verify_access)])
def list_tickets():
    return {"tickets": db.list_tickets()}


@app.post("/api/tickets", dependencies=[Depends(verify_access)])
def create_ticket(req: TicketCreate):
    saved = db.create_ticket(req.model_dump())
    return {"ticket": saved}


@app.patch("/api/tickets/{ticket_id}/settle", dependencies=[Depends(verify_access)])
def settle_ticket(ticket_id: str, req: SettleRequest):
    res = db.settle_ticket(ticket_id, req.outcome)
    if not res:
        raise HTTPException(status_code=404, detail="Ticket not found or invalid outcome")
    return res


@app.delete("/api/tickets/{ticket_id}", dependencies=[Depends(verify_access)])
def remove_ticket(ticket_id: str):
    if not db.delete_ticket(ticket_id):
        raise HTTPException(status_code=404, detail="Ticket not found")
    return {"deleted": True, "id": ticket_id}


@app.post("/api/tickets/auto-settle", dependencies=[Depends(verify_access)])
def auto_settle():
    return live_feeds.auto_settle_pending_tickets()


@app.post("/api/sgp/simulate", dependencies=[Depends(verify_access)])
def simulate_sgp(req: SimulateSgpRequest):
    return sgp_simulator.simulate_sgp(
        legs=[l.model_dump() for l in req.legs],
        stake=req.stake,
        promo_type=req.promoType,
        book_void_rule=req.bookVoidRule,
        n_trials=min(25000, max(1000, req.nTrials)),
    )


@app.post("/api/market", dependencies=[Depends(verify_access)])
def add_quote(q: dict):
    with db._connect() as c:
        try:
            key = q["forecast"]
            if not isinstance(key,str):
                raise ValueError
            research.store_quote(c,key,q,datetime.now().timestamp(),"manual")
            return {"quotes":research.quotes(c,key)}
        except (ValueError,KeyError,AttributeError,TypeError,OverflowError) as exc:
            raise HTTPException(422,"Check book, price, line and quote time") from exc


@app.get("/api/performance", dependencies=[Depends(verify_access)])
def performance():
    return {"rows":research.summary()}
