"""Immutable first-seen pregame forecasts, quotes and out-of-sample scoring."""

import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
from threading import Lock

import db
from forecast import probability
from grading import Results, grade

TTL = 900
_guard = Lock()
_last = 0


def init():
    with db._connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS forecasts(
          id TEXT PRIMARY KEY, start REAL, created REAL, body TEXT, actual REAL, checked REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS quotes(
          forecast TEXT REFERENCES forecasts(id), book TEXT, origin TEXT, observed REAL,
          line REAL, o INTEGER, u INTEGER, PRIMARY KEY(forecast,book,origin,observed));
        CREATE INDEX IF NOT EXISTS pending_finals ON forecasts(actual,checked,start);
        """)


def store_quote(c, key, q, now, origin):
    book = q["book"].strip()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,39}", book):
        raise ValueError("Enter a sportsbook name")
    line = q["line"]
    if type(line) not in (float, int) or not 0 <= line <= 2000 or line * 2 % 1:
        raise ValueError("Use a whole or half line")
    o, u = q.get("over"), q.get("under")
    if all(v is None for v in (o, u)) or any(
        v is not None and (type(v) != int or not 100 <= abs(v) <= 100000)
        for v in (o, u)
    ):
        raise ValueError("Enter American odds for at least one side")
    stamp = datetime.fromisoformat(q["observedAt"])
    if not stamp.tzinfo or not 0 <= now - stamp.timestamp() <= TTL:
        raise ValueError("Quote expired or future dated")
    row = c.execute("SELECT start FROM forecasts WHERE id=?", (key,)).fetchone()
    if not row or row["start"] <= now:
        raise ValueError("Market closed or unavailable")
    c.execute(
        "INSERT OR IGNORE INTO quotes VALUES(?,?,?,?,?,?,?)",
        (key, book, origin, stamp.timestamp(), line, o, u),
    )


def quotes(c, key):
    books, firsts = {}, {}
    for r in c.execute(
        "SELECT * FROM quotes WHERE forecast=? ORDER BY observed", (key,)
    ):
        k = (r["origin"], r["book"].casefold())
        first = firsts.setdefault(k, r)
        books[k] = dict(
            r, opening=first["line"], openOver=first["o"], openUnder=first["u"]
        )
    return sorted(books.values(), key=lambda x: x["observed"], reverse=True)


def capture(payload):
    now = time.time()
    incoming = defaultdict(list)
    path = os.getenv("PROPPULSE_MARKET_FILE")
    if path:
        try:
            with Path(path).open() as f:
                for q in json.loads(f.read(2000000)):
                    incoming[q["forecast"]].append(q)
        except (OSError, ValueError, TypeError, KeyError):
            payload["feedErrors"].append(
                {"league": "Market", "message": "Quote file unavailable"}
            )
    active = []
    with db._connect() as c:
        for p in payload["props"]:
            start = datetime.fromisoformat(p["startTime"]).timestamp()
            if start <= now:
                continue
            active.append(p)
            key = "|".join(
                str(p[k])
                for k in ("version", "league", "gameId", "playerId", "statKey")
            )
            p["forecastId"] = key
            c.execute(
                "INSERT OR IGNORE INTO forecasts(id,start,created,body) VALUES(?,?,?,?)",
                (key, start, now, json.dumps(p)),
            )
            for q in incoming[key]:
                try:
                    store_quote(c, key, q, now, "feed")
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    continue
            p["quotes"] = quotes(c, key)
    return dict(payload, props=active)


def settle(fetch, bulk, force=False):
    global _last
    if not _guard.acquire(False):
        return
    try:
        now = time.time()
        if not force and now - _last < 900:
            return
        _last = now
        with db._connect() as c:
            batch = c.execute(
                """SELECT id,body FROM forecasts WHERE actual IS NULL
                      AND start<? AND checked<? ORDER BY checked,start DESC LIMIT 400""",
                (now - 7200, now - 1800),
            ).fetchall()
        lookup = Results(fetch, bulk)
        for row in batch:
            value = lookup.value(json.loads(row["body"]))
            with db._connect() as c:
                c.execute(
                    "UPDATE forecasts SET actual=?,checked=? WHERE id=? AND actual IS NULL",
                    (value, now, row["id"]),
                )
    finally:
        _guard.release()


def decimal(odds):
    return 1 + (odds / 100 if odds > 0 else 100 / abs(odds))


def summary():
    groups = defaultdict(list)
    with db._connect() as c:
        first = {}
        for q in c.execute("SELECT * FROM quotes ORDER BY observed"):
            first.setdefault((q["forecast"], q["origin"]), q)
        for row in c.execute("SELECT * FROM forecasts ORDER BY start"):
            p = json.loads(row["body"])
            label = (p["version"], p["league"], p["statLabel"])
            # Freeze the first seen quote per source, separately from model-only accuracy.
            groups[label + ("model",)].append((p, row["actual"], None))
            for origin in ("manual", "feed"):
                q = first.get((row["id"], origin))
                if q:
                    groups[label + (origin,)].append((p, row["actual"], q))
    result = []
    for (version, league, market, origin), rows in groups.items():
        wins, prices, errors, baseline, briers, confidence = [], [], [], [], [], []
        effects = defaultdict(list)
        pushes = 0
        for p, y, q in rows:
            if y is None:
                continue
            line = q["line"] if q else p["line"]
            prob, _ = probability(p["projected"], p["std"], line)
            side = "Over" if prob >= 0.5 else "Under"
            outcome = grade({"side": side, "line": line}, y)
            errors.append(abs(y - p["projected"]))
            baseline.append(abs(y - p["baseline"]))
            for name, delta in p["factors"].items():
                if name != "History":
                    base = p["factors"]["History"]
                    without = min(
                        base * 1.35,
                        max(base * 0.65, sum(p["factors"].values()) - delta),
                    )
                    effects[name].append(abs(y - round(without, 2)) - errors[-1])
            if outcome == "push":
                pushes += 1
                continue
            wins.append(int(outcome == "won"))
            confidence.append(max(prob, 1 - prob))
            briers.append((prob - int(y > line)) ** 2)
            if q:
                odds = q["o" if side == "Over" else "u"]
                if odds:
                    prices.append(decimal(odds) * wins[-1] - 1)

        def avg(seq):
            return round(mean(seq), 4) if seq else None

        result.append(
            {
                "version": version,
                "league": league,
                "market": market,
                "origin": origin,
                "total": len(rows),
                "pending": len(rows) - len(errors),
                "pushes": pushes,
                "decisions": len(wins),
                "accuracy": avg(wins),
                "confidence": avg(confidence),
                "brier": avg(briers),
                "mae": avg(errors),
                "baseline": avg(baseline),
                "roi": avg(prices),
                "priced": len(prices),
                "factors": [
                    {
                        "name": k,
                        "n": len(v),
                        "gain": avg(v),
                        "review": len(v) >= 50 and mean(v) < 0,
                    }
                    for k, v in effects.items()
                ],
            }
        )
    return result
