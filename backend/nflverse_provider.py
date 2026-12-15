"""Keyless NFL statistics and reference odds from nflverse (CC BY 4.0).
No sportsbook quotes or player availability guarantees are implied.
"""
import csv
import io
import math
import re
import statistics
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/Toronto")
BASE = "https://github.com/nflverse/nflverse-data/releases/download/"
CREDIT = "nflverse (CC BY 4.0) — https://github.com/nflverse/nflverse-data"
STATS = {"PASS_YDS": "passing_yards", "RUSH_YDS": "rushing_yards",
         "REC_YDS": "receiving_yards", "REC": "receptions"}
MARKETS = {"QB": [("PASS_YDS", "Passing Yards", 150), ("RUSH_YDS", "Rushing Yards", 8)],
           "RB": [("RUSH_YDS", "Rushing Yards", 25), ("REC_YDS", "Receiving Yards", 10)],
           "WR": [("REC_YDS", "Receiving Yards", 25), ("REC", "Receptions", 2.5)],
           "TE": [("REC_YDS", "Receiving Yards", 25), ("REC", "Receptions", 2.5)]}

def rows(text, required):
    reader = csv.DictReader(io.StringIO(text))
    if not set(required).issubset(reader.fieldnames or []):
        raise ValueError("nflverse schema mismatch")
    return list(reader)

def number(v):
    try:
        n = float(v)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None

def safe(v):
    return str(v or "") if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(v or "")) else ""

def clean(v):
    return re.sub(r"[^\w .’'&-]", "", str(v or ""))[:100].replace("&", "and")

def reference_odds(row):
    fields = ("away_moneyline", "home_moneyline", "spread_line", "away_spread_odds",
              "home_spread_odds", "total_line", "over_odds", "under_odds")
    return {k: number(row.get(k)) for k in fields if number(row.get(k)) is not None}

def american(p):
    p = min(.95, max(.05, p))
    return round(-100*p/(1-p) if p >= .5 else 100*(1-p)/p)

def build_nflverse(slate_date, now, fetch_text, cached_rows):
    # Cached rows callback validates schemas and bounds the age of bulk downloads.
    schedules = cached_rows("schedules", BASE+"schedules/games.csv", 300,
                            ("game_id","gameday","gametime","season","week","away_team","home_team","game_type"))
    day_games = [r for r in schedules if r["gameday"] == slate_date.isoformat()
                 and r["game_type"] != "PRE"]
    games, props, warnings = [], [], []
    historical = {r["game_id"]: r for r in schedules if r.get("gameday", "") < slate_date.isoformat()
                  and number(r.get("home_score")) is not None and number(r.get("away_score")) is not None}
    for g in day_games:
        gid, away, home = (safe(g.get(k)) for k in ("game_id","away_team","home_team"))
        if not all((gid, away, home)):
            raise ValueError("Invalid NFL game identity")
        start = None
        try:
            start = datetime.fromisoformat(g["gameday"]+"T"+g["gametime"]).replace(tzinfo=ET)
        except (ValueError, TypeError):
            pass
        item = {"id":"nflverse:"+gid,"league":"NFL","matchup":away+" @ "+home,
                "time":start.strftime("%I:%M %p ET") if start else "TBD",
                "scheduleSource":"nflverse","startTime":start.isoformat() if start else None,
                "referenceOdds":reference_odds(g),"oddsSource":"nflverse schedule reference; book and quote time unknown",
                "attribution":CREDIT}
        games.append(item)
        if not start or start <= now or number(g.get("home_score")) is not None:
            continue
        season, week = int(g["season"]), int(g["week"])
        try:
            stats = cached_rows("stats_"+str(season), BASE+f"stats_player/stats_player_week_{season}.csv", 3600,
                                ("player_id","player_display_name","position","game_id","team",*STATS.values()))
            roster = cached_rows("roster_"+str(season), BASE+f"weekly_rosters/roster_weekly_{season}.csv", 1800,
                                 ("gsis_id","team","week","status"))
        except Exception as exc:
            warnings.append('Player history or roster unavailable for '+gid)
            continue
        volumes = {}
        for row in stats:
            for field in ("attempts","targets","carries"):
                k = row["game_id"],row["team"],field
                volumes[k] = volumes.get(k,0)+(number(row.get(field)) or 0)
        active = {}
        for r in roster:
            if r["week"] == str(week) and r["team"] in (away, home) and r["status"].upper() in ("ACT","ACTIVE"):
                pid = safe(r["gsis_id"])
                if pid:
                    active.setdefault(pid,set()).add(r["team"])
        if not active:
            warnings.append("Current-week active roster not available for "+gid)
            continue
        by_player = {}
        for r in stats:
            pid = safe(r["player_id"])
            h = historical.get(r["game_id"])
            if pid not in active or len(active[pid]) != 1 or not h or r["position"] not in MARKETS:
                continue
            if r["team"] not in (h["away_team"],h["home_team"]):
                continue
            by_player.setdefault(pid,{})[r["game_id"]] = r
        for pid, entries in by_player.items():
            recent = sorted(entries.values(), key=lambda r: historical[r["game_id"]]["gameday"])[-10:]
            if len(recent) < 5:
                continue
            latest = recent[-1]
            team = next(iter(active[pid]))
            if latest["team"] != team:
                continue
            name = clean(latest["player_display_name"])
            if not name:
                continue
            for key, label, minimum in MARKETS[latest["position"]]:
                values = [number(r[STATS[key]]) for r in recent]
                if any(v is None for v in values) or statistics.mean(values) < minimum:
                    continue
                avg = statistics.mean(values)
                line = math.floor(avg)+.5
                std = max(.8, statistics.stdev(values))
                p = .5*(1+math.erf((avg-line)/(std*math.sqrt(2))))
                logs = []
                for r,v in zip(recent,values):
                    h = historical[r["game_id"]]
                    opp = h["home_team"] if r["team"]==h["away_team"] else h["away_team"]
                    field = {"PASS_YDS":"attempts","RUSH_YDS":"carries"}.get(key,"targets")
                    total = volumes[r["game_id"],r["team"],field]
                    n = number(r.get(field))
                    logs.append({"date":h["gameday"],"opp":safe(opp),"val":v,
                                 "home":r["team"]==h["home_team"],
                                 "usage":n/total if total and n is not None else None})
                props.append({"id":f"nflverse_{gid}_{pid}_{key}","playerId":"nflverse:"+pid,
                              "player":name,"pos":latest["position"],"team":team,"teamName":team,"headshot":"",
                              "injuryStatus":"Game-day availability unverified","league":"NFL","gameId":item["id"],
                              "matchup":item["matchup"],"gameTime":item["time"],"statKey":key,"statLabel":label,
                              "line":line,"overOdds":american(p),"underOdds":american(1-p),
                              "projected":round(.6*avg+.4*statistics.mean(values[-5:]),1),"std":round(std,2),
                              "historyCount":len(entries), "seasonMean":statistics.mean(x for r in entries.values() if (x:=number(r[STATS[key]])) is not None),"games":logs,"statsSource":"nflverse","oddsKind":"model_estimate",
                              "attribution":CREDIT})
    return games, props, warnings
