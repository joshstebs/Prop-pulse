"""
PropPulse SQLite Database Layer (Phase 3)
Uses standard Python sqlite3 (compatible with all Python 3.10+ environments,
no brittle SQLite 3.51.3 version lock).
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(os.environ.get("PROPPULSE_DB_PATH", Path(__file__).resolve().parent.parent / "data" / "proppulse.db"))


def _connect() -> sqlite3.Connection:
    DEFAULT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DEFAULT_DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                has_sgp INTEGER NOT NULL DEFAULT 0,
                odds INTEGER NOT NULL,
                decimal_odds REAL NOT NULL,
                promo_label TEXT NOT NULL DEFAULT 'No Boost',
                stake REAL NOT NULL,
                potential_payout REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                profit REAL NOT NULL DEFAULT 0.0,
                legs_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS api_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                fetched_at REAL NOT NULL
            );
            """
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            ("bankroll", "500.0", now),
        )


def get_settings() -> dict[str, Any]:
    with _connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    raw = {r["key"]: r["value"] for r in rows}
    return {
        "bankroll": float(raw.get("bankroll", 500.0)),
        "odds_api_enabled": bool(os.environ.get("ODDS_API_KEY") or raw.get("odds_api_key")),
        "passcode_enabled": bool(os.environ.get("PROPPULSE_PASSCODE")),
    }


def update_setting(key: str, value: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, str(value), now),
        )


def get_saved_odds_api_key() -> str:
    env_key = os.environ.get("ODDS_API_KEY", "").strip()
    if env_key:
        return env_key
    with _connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='odds_api_key'").fetchone()
    return row["value"].strip() if row and row["value"] else ""


def list_tickets() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tickets ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        out.append(
            {
                "id": r["id"],
                "createdAt": r["created_at"][:10],
                "hasSgp": bool(r["has_sgp"]),
                "odds": r["odds"],
                "decimalOdds": r["decimal_odds"],
                "promoLabel": r["promo_label"],
                "stake": r["stake"],
                "potentialPayout": r["potential_payout"],
                "status": r["status"],
                "profit": r["profit"],
                "legs": json.loads(r["legs_json"]),
            }
        )
    return out


def create_ticket(ticket: dict[str, Any]) -> dict[str, Any]:
    tid = ticket.get("id") or f"bet_{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    created_at = ticket.get("createdAt") or datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO tickets
            (id, created_at, has_sgp, odds, decimal_odds, promo_label, stake, potential_payout, status, profit, legs_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tid,
                created_at,
                1 if ticket.get("hasSgp") else 0,
                int(ticket["odds"]),
                float(ticket["decimalOdds"]),
                str(ticket.get("promoLabel", "No Boost")),
                float(ticket["stake"]),
                float(ticket["potentialPayout"]),
                str(ticket.get("status", "pending")),
                float(ticket.get("profit", 0.0)),
                json.dumps(ticket.get("legs", [])),
            ),
        )
    ticket["id"] = tid
    ticket["createdAt"] = created_at[:10]
    return ticket


def settle_ticket(ticket_id: str, outcome: str) -> dict[str, Any] | None:
    if outcome not in ("won", "lost", "void", "pending"):
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not row:
            return None
        stake = float(row["stake"])
        payout = float(row["potential_payout"])
        if outcome == "won":
            profit = round(payout - stake, 2)
        elif outcome == "lost":
            profit = round(-stake, 2)
        else:
            profit = 0.0
        conn.execute(
            "UPDATE tickets SET status=?, profit=? WHERE id=?",
            (outcome, profit, ticket_id),
        )
    return {
        "id": ticket_id,
        "status": outcome,
        "profit": profit,
    }


def delete_ticket(ticket_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM tickets WHERE id=?", (ticket_id,))
        return cur.rowcount > 0


def get_cache(cache_key: str, max_age_seconds: int) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc).timestamp()
    with _connect() as conn:
        row = conn.execute("SELECT payload_json, fetched_at FROM api_cache WHERE cache_key=?", (cache_key,)).fetchone()
    if not row:
        return None
    if (now - float(row["fetched_at"])) > max_age_seconds:
        return None
    try:
        return json.loads(row["payload_json"])
    except Exception:
        return None


def set_cache(cache_key: str, payload: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc).timestamp()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO api_cache (cache_key, payload_json, fetched_at) VALUES (?, ?, ?) "
            "ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json, fetched_at=excluded.fetched_at",
            (cache_key, json.dumps(payload), now),
        )
