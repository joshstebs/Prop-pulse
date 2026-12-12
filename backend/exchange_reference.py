"""SportsBookISH published CC BY 4.0 CSV: exchange-implied probabilities only."""
import csv
import io
import math
from datetime import datetime, timedelta

URL = "https://hyder.me/api/data/daily-odds-csv"
ATTRIBUTION = "SportsBookISH (CC BY 4.0) — https://sportsbookish.com/data"

def parse_exchange_reference(text, league, day, now):
    reader = csv.DictReader(io.StringIO(text))
    required = {"source","league","event_title","event_slug","start_time","side","kalshi_implied","generated_at"}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError("SportsBookISH schema mismatch")
    result, seen = [], set()
    for row in reader:
        if row["source"] != "sports" or row["league"] != league:
            continue
        try:
            start = datetime.fromisoformat(row["start_time"].replace("Z","+00:00"))
            asof = datetime.fromisoformat(row["generated_at"].replace("Z","+00:00"))
            p = float(row["kalshi_implied"])
            if not math.isfinite(p) or not 0 < p < 1:
                continue
            if start.tzinfo is None or asof.tzinfo is None:
                continue
            if not now-timedelta(hours=2) <= asof <= now+timedelta(minutes=5):
                continue
            if start <= now or start.astimezone(now.tzinfo).date() != day:
                continue
            key = (row["event_slug"],start.isoformat(),row["side"])
            if not all(key) or key in seen or not row["event_title"]:
                continue
            seen.add(key)
            result.append({"league":league.upper(),"game":row["event_title"][:160],
                "startTime":start.isoformat(),"selection":row["side"][:100],
                "market":"Exchange event contract","impliedProbability":p,
                "indicativeDecimal":round(1/p,3),"snapshotAt":asof.isoformat(),
                "oddsKind":"exchange_implied_reference","attribution":ATTRIBUTION})
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            continue
        if len(result)>=100:
            break
    return result
