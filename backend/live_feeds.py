"""
PropPulse Live Feeds & Auto-Settlement Engine (Phases 1, 2 & 3)
- Zero paid odds API keys required: fetches NBA, NFL, NHL scoreboards,
  Last 10 player game logs, and injury reports from free ESPN + Sleeper endpoints.
- Optional TheOddsAPI integration if user supplies ODDS_API_KEY (aggressively cached).
- Free ESPN box-score auto-settlement for pending tickets.
"""
from __future__ import annotations

import json
import logging
import os
import math
import statistics
import urllib.request
from datetime import datetime, timezone
from typing import Any

import db
from schedule_fallback import ET, fallback_schedule
from nflverse_provider import build_nflverse, rows as nflverse_rows

UA = "PropPulse/2.0 (+https://proppulse-dl6w.onrender.com)"


def _fetch_json(url: str, timeout: int = 10) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_text(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8-sig")


def _bulk_rows(key, url, ttl, required):
    cache_key = "bulk_nflverse_v1_" + key
    cached = db.get_cache(cache_key, max_age_seconds=ttl)
    if cached is not None and isinstance(cached.get("rows"), list):
        return cached["rows"]
    result = nflverse_rows(_fetch_text(url, timeout=15), required)
    if not result:
        raise ValueError("Empty bulk dataset")
    # Only retain fields actually needed by the adapter to bound SQLite size.
    extra = {"home_score", "away_score", "away_moneyline", "home_moneyline",
             "spread_line", "away_spread_odds", "home_spread_odds", "total_line",
             "over_odds", "under_odds"} if key == "schedules" else set()
    result = [{k: row.get(k, "") for k in set(required) | extra} for row in result]
    db.set_cache(cache_key, {"rows": result})
    return result


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _round_half(val: float) -> float:
    return math.floor(val) + 0.5


def _prob_to_american(p: float) -> int:
    p = max(0.05, min(0.95, p))
    return int(round(-100.0 * p / (1.0 - p))) if p >= 0.5 else int(round(100.0 * (1.0 - p) / p))


def fetch_injuries_map(sport: str, league: str) -> dict[str, str]:
    """Fetch free ESPN injury report keyed by normalized player display name."""
    cache_key = f"injuries_{league}"
    cached = db.get_cache(cache_key, max_age_seconds=1800)
    if cached is not None:
        return cached
    out: dict[str, str] = {}
    try:
        url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/injuries"
        data = _fetch_json(url, timeout=8)
        for team_entry in data.get("injuries", []):
            for item in team_entry.get("injuries", []):
                ath = item.get("athlete", {})
                name = (ath.get("displayName") or "").strip().lower()
                status = (item.get("status") or "").strip()
                if name and status:
                    out[name] = status
    except Exception:
        pass
    db.set_cache(cache_key, out)
    return out


def _parse_gamelog(sport: str, league: str, athlete_id: str) -> list[dict[str, Any]]:
    url = f"https://site.web.api.espn.com/apis/common/v3/sports/{sport}/{league}/athletes/{athlete_id}/gamelog"
    data = _fetch_json(url, timeout=8)
    names = data.get("names", [])
    events_meta = data.get("events", {})
    rows: list[dict[str, Any]] = []
    for st in data.get("seasonTypes", []):
        for cat in st.get("categories", []):
            for ev in cat.get("events", []):
                eid = ev.get("eventId")
                stats = ev.get("stats", [])
                if len(stats) != len(names):
                    continue
                d = dict(zip(names, stats))
                meta = events_meta.get(eid, {})
                opp = meta.get("opponent", {}).get("abbreviation", "OPP")
                at_vs = meta.get("atVs", "vs")
                dt = (meta.get("gameDate") or "")[:10]

                def g(k: str) -> float:
                    try:
                        return float(d.get(k, 0))
                    except Exception:
                        return 0.0

                if league == "nba":
                    mins = g("minutes")
                    if mins <= 0:
                        continue
                    pts, reb, ast = g("points"), g("totalRebounds"), g("assists")
                    fg3_raw = str(d.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0"))
                    fg3 = float(fg3_raw.split("-")[0]) if "-" in fg3_raw else 0.0
                    rows.append({"date": dt, "opp": f"{at_vs} {opp}", "PTS": pts, "REB": reb, "AST": ast, "PRA": pts + reb + ast, "3PM": fg3})
                elif league == "nfl":
                    rows.append({
                        "date": dt,
                        "opp": f"{at_vs} {opp}",
                        "PASS_YDS": g("passingYards"),
                        "RUSH_YDS": g("rushingYards"),
                        "REC_YDS": g("receivingYards"),
                        "REC": g("receptions"),
                    })
                elif league == "nhl":
                    pts = g("goals") + g("assists")
                    rows.append({"date": dt, "opp": f"{at_vs} {opp}", "SOG": g("shotsTotal"), "PTS": pts, "G": g("goals"), "A": g("assists")})
                if len(rows) >= 10:
                    return list(reversed(rows))
    return list(reversed(rows))


from concurrent.futures import ThreadPoolExecutor
import re
import gzip


def _league_json(url, timeout=6):
    key = "league_v1_" + url
    cached = db.get_cache(key, max_age_seconds=600)
    if cached is not None:
        return cached
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        data = json.loads(raw)
    db.set_cache(key, data)
    return data


def _parallel(items, work):
    def safe(item):
        try:
            return work(item)
        except Exception as exc:
            logging.getLogger(__name__).warning("league stats failed %s: %s", str(item)[:20], exc)
            return []
    with ThreadPoolExecutor(max_workers=5) as pool:
        return [row for batch in pool.map(safe, items) for row in batch]


def _bx_nba(day):
    """Use dated Ball Exclusives schedules and completed prior games only."""
    from datetime import timedelta
    from hashlib import sha256
    from schedule_fallback import _game
    base = "https://ballexclusives.com/wp-json/btl-data/v1/"

    def slate(date):
        stamp = date.strftime("%Y%m%d")
        data = _league_json(base + "slate?league=nba&date=" + stamp)
        if data.get("stale") or data["date"] != stamp or data["league"] != "nba":
            raise ValueError("Invalid NBA slate")
        result = []
        for row in data["games"]:
            start = datetime.fromisoformat(row["start"].replace("Z", "+00:00"))
            if not start.tzinfo or start.astimezone(ET).date() != date or not str(row["id"]).isdigit():
                continue
            if date < day and row["state"] != "post":
                continue
            if "postpon" in row["detail"].lower() or "cancel" in row["detail"].lower():
                continue
            game = _game("NBA", "bx", row["id"], row["away"]["abbr"], row["home"]["abbr"],
                         start.astimezone(ET).strftime("%I:%M %p ET"))
            result.append((date,game))
        return result

    games = [g for _,g in slate(day)]
    teams = {t:g for g in games for t in g["matchup"].split(" @ ")}
    if not teams:
        return [], []
    import csv
    import io
    import zipfile
    year = day.year - int(day.month < 7)
    season = f"{year}-{(year+1)%100:02}"
    key = "bx_history_" + season
    cached = db.get_cache(key, max_age_seconds=7200)
    if not cached:
        prefix = "https://ballexclusives.com/wp-content/uploads/btl-data/seasons/"
        url = prefix + f"nba-{season}/btl-nba-{season}.zip"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":UA}), timeout=15) as response:
            raw = response.read(25000001)
        if len(raw)>25000000:
            raise ValueError("Season archive exceeds limit")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            info = next(f for f in archive.infolist() if f.filename.split("/")[-1]=="players.csv")
            if info.file_size > 20000000:
                raise ValueError("Player table exceeds limit")
            with archive.open(info) as stream:
                reader = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"))
                logging.getLogger(__name__).warning("NBA league feed columns %s", reader.fieldnames)
                rows = list(reader)
        cached = {"rows":rows}
        db.set_cache(key,cached)
    history = {}
    selected = {}
    for raw in cached["rows"]:
        r = {k.lower():v for k,v in raw.items() if k}
        team = r.get("team_abbr")
        if team not in teams:
            continue
        date = datetime.fromisoformat(r["date"][:10]).date()
        if not 0 < (day-date).days <= 45:
            continue
        try:
            pts, reb, ast = [int(r[k]) for k in ("pts","reb","ast")]
            threes = int(r["3pt"].split("-")[0])
        except (KeyError,ValueError,AttributeError):
            continue
        name = "".join(c for c in (r.get("player") or r.get("player_name") or r.get("name") or "") if c.isalpha() or c in " .-’'")[:72]
        opp = r.get("opponent_abbr","")
        if not name or not re.fullmatch("[A-Z]{2,4}",opp):
            continue
        row = {"date":date.isoformat(),"opp":opp,"PTS":pts,"REB":reb,"AST":ast,"PRA":pts+reb+ast,"3PM":threes}
        history.setdefault((team,name), {})[row["date"]] = (r.get("position"),row)
        selected[team] = max(date,selected.get(team,date))
    players = []
    for (team,name),entries in history.items():
        if len(entries)<5 or max(entries)!=selected[team].isoformat() or (day-selected[team]).days>7:
            continue
        game = teams[team]
        pid = "bx-" + sha256((team+"|"+name).encode()).hexdigest()[:16]
        players.append(dict(id=pid, name=name, pos=re.sub("[^A-Z-]", "", entries[max(entries)][0] or "")[:6],
                            team=team, teamName=team, headshot="", injuryStatus="Unverified",
                            league="NBA", gameId=game["id"], matchup=game["matchup"],
                            gameTime=game["time"], logs=[entries[d][1] for d in sorted(entries)[-10:]]))
    return games, players


def _league_players(league, games, day):
    teams = {team: game for game in games for team in game["matchup"].split(" @ ")}
    if not teams:
        return []
    def player(team, pid, name, pos, logs):
        game = teams[team]
        name = "".join(c for c in name if c.isalpha() or c in " .-'’")[:72]
        if not name or not str(pid).isdigit() or len(logs) < 5:
            return []
        return [dict(id=f"{league}-{pid}", name=name, pos=re.sub("[^A-Z-]", "", pos or "")[:6],
                     team=team, teamName=team, headshot="", injuryStatus="Unverified",
                     league=league.upper(), gameId=game["id"], matchup=game["matchup"],
                     gameTime=game["time"], logs=logs[-10:])]

    if league == "nhl":
        base = "https://api-web.nhle.com/v1"
        year = day.year - int(day.month < 7)
        season = f"{year}{year+1}"
        def leaders(team):
            skaters = _league_json(f"{base}/club-stats/{team}/{season}/2")["skaters"]
            return [(team, p) for p in sorted(skaters, key=lambda x: x["points"], reverse=True)
                    if p["gamesPlayed"] >= 5][:2]

        def history(pair):
            team, p = pair
            pid = int(p["playerId"])
            data = _league_json(f"{base}/player/{pid}/game-log/{season}/2")
            rows = {}
            for g in data["gameLog"]:
                date = datetime.fromisoformat(g["gameDate"]).date()
                if date >= day or g.get("teamAbbrev") != team:
                    continue
                opp = g["opponentAbbrev"]
                if not re.fullmatch("[A-Z]{2,4}", opp):
                    continue
                rows[date] = dict(date=date.isoformat(), opp=opp, SOG=int(g["shots"]), PTS=int(g["points"]))
            name = p["firstName"]["default"] + " " + p["lastName"]["default"]
            return player(team, pid, name, p["positionCode"], [rows[d] for d in sorted(rows)])
        return _parallel(_parallel(teams, leaders), history)

    schedule = _league_json("https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json", timeout=15)
    recent = {t: [] for t in teams}
    for block in schedule["leagueSchedule"]["gameDates"]:
        for g in block["games"]:
            gid = str(g["gameId"])
            if g.get("gameStatus") != 3 or not re.fullmatch("00[2456][0-9]{7}", gid):
                continue
            date = datetime.fromisoformat(g["gameDateTimeUTC"].replace("Z", "+00:00")).astimezone(ET).date()
            if not 0 < (day-date).days <= 45:
                continue
            for side in ("homeTeam", "awayTeam"):
                team = g[side]["teamTricode"]
                if team in teams:
                    recent[team].append((date, gid))
    selected = {t: sorted(set(g), reverse=True)[:10] for t,g in recent.items()}

    def box(pair):
        date, gid = pair
        g = _league_json(f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{gid}.json")["game"]
        if g["gameStatus"] != 3 or str(g["gameId"]) != gid:
            return []
        rows = []
        for side, other in (("homeTeam", "awayTeam"), ("awayTeam", "homeTeam")):
            team, opp = g[side]["teamTricode"], g[other]["teamTricode"]
            if pair not in selected.get(team, []) or not re.fullmatch("[A-Z]{2,4}", opp):
                continue
            for p in g[side]["players"]:
                if str(p.get("played")) != "1":
                    continue
                s = p["statistics"]
                points, reb, ast = int(s["points"]), int(s["reboundsTotal"]), int(s["assists"])
                row = {"date":date.isoformat(), "opp":opp, "PTS":points, "REB":reb,
                       "AST":ast, "PRA":points+reb+ast, "3PM":int(s["threePointersMade"])}
                rows.append((team, p["personId"], p["name"], p.get("position"), row))
        return rows

    history = {}
    for team, pid, name, pos, row in _parallel(sorted(set().union(*selected.values())), box):
        history.setdefault((team,pid), {})[row["date"]] = (name,pos,row)
    result = []
    for (team,pid), entries in history.items():
        if max(entries) != selected[team][0][0].isoformat():
            continue
        name, pos, _ = entries[max(entries)]
        result.extend(player(team,pid,name,pos,[entries[d][2] for d in sorted(entries)]))
    return result


def _project(league, sport, athletes, all_props, source):
    for a in athletes:
        try:
            logs = a.get("logs") or _parse_gamelog(sport, league, a["id"])
        except Exception:
            continue
        if len(logs) < 5:
            continue

        if league == "nba":
            candidates = [("PTS", "Points", 12.0), ("REB", "Rebounds", 4.5), ("AST", "Assists", 3.5), ("PRA", "Pts+Reb+Ast", 18.0), ("3PM", "3-Pointers", 1.5)]
        elif league == "nfl":
            if a["pos"] == "QB":
                candidates = [("PASS_YDS", "Passing Yards", 150.0), ("RUSH_YDS", "Rushing Yards", 8.0)]
            elif a["pos"] == "RB":
                candidates = [("RUSH_YDS", "Rushing Yards", 25.0), ("REC_YDS", "Receiving Yards", 10.0)]
            else:
                candidates = [("REC_YDS", "Receiving Yards", 25.0), ("REC", "Receptions", 2.5)]
        else:
            candidates = [("SOG", "Shots on Goal", 1.8), ("PTS", "Points", 0.6)]

        for stat_key, stat_label, min_avg in candidates:
            vals = [g.get(stat_key, 0.0) for g in logs]
            avg10 = statistics.mean(vals)
            if avg10 < min_avg:
                continue
            avg5 = statistics.mean(vals[-5:])
            std10 = statistics.stdev(vals) if len(vals) > 1 else max(1.0, avg10 * 0.25)
            line = 0.5 if (league == "nhl" and stat_key == "PTS" and avg10 < 1.3) else _round_half(avg10)
            proj = round(0.6 * avg10 + 0.4 * avg5, 2 if league == "nhl" else 1)
            mkt_p = max(0.35, min(0.65, _norm_cdf((avg10 - line) / max(std10, 0.8))))
            all_props.append({
                "id": f"{league}_{a['id']}_{stat_key}",
                "playerId": a["id"],
                "player": a["name"],
                "pos": a["pos"],
                "team": a["team"],
                "teamName": a["teamName"],
                "headshot": a["headshot"],
                "injuryStatus": a["injuryStatus"],
                "league": a["league"],
                "gameId": a["gameId"],
                "matchup": a["matchup"],
                "gameTime": a["gameTime"],
                "statKey": stat_key,
                "statLabel": stat_label,
                "line": line,
                "overOdds": _prob_to_american(min(0.92, mkt_p * 1.045)),
                "underOdds": _prob_to_american(min(0.92, (1.0 - mkt_p) * 1.045)),
                "oddsKind": "model_estimate",
                "statsSource": source,
                "projected": proj,
                "std": round(std10, 2),
                "games": [{"date": g["date"], "opp": g["opp"], "val": g[stat_key]} for g in logs],
            })

def build_daily_props(include_out: bool = False, force_refresh: bool = False) -> dict[str, Any]:
    slate_date = datetime.now(ET).date()
    cache_key = f"daily_props_v5_{slate_date.isoformat()}_out_{int(include_out)}"
    if not force_refresh:
        cached = db.get_cache(cache_key, max_age_seconds=300)
        if cached and cached.get("slateDate") == slate_date.isoformat():
            return cached

    leagues = [
        ("basketball", "nba", 6, 10),
        ("football", "nfl", 3, 6),
        ("hockey", "nhl", 5, 8),
    ]
    all_games: list[dict[str, Any]] = []
    all_props: list[dict[str, Any]] = []
    feed_errors: list[dict[str, str]] = []
    schedule_sources: dict[str, str] = {}

    for sport, league, max_games, max_players in leagues:
        if league == "nfl":
            try:
                games, props, warnings = build_nflverse(slate_date, datetime.now(ET), _fetch_text, _bulk_rows)
                all_games.extend(games)
                all_props.extend(props)
                schedule_sources["NFL"] = "nflverse"
                for warning in warnings:
                    feed_errors.append({"league":"NFL","message":warning})
                continue
            except Exception as exc:
                logging.getLogger(__name__).warning("nflverse failed: %s", exc)
                feed_errors.append({"league":"NFL","message":"nflverse unavailable; trying ESPN"})
        try:
            sb = _fetch_json(f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard?dates={slate_date:%Y%m%d}", timeout=10)
            if not isinstance(sb.get("events"), list):
                raise ValueError("Invalid ESPN scoreboard")
            schedule_sources[league.upper()] = "ESPN"
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:300]
            feed_errors.append({"league": league.upper(), "message": message})
            logging.getLogger(__name__).warning(
                "ESPN scoreboard fetch failed for %s/%s: %s",
                sport, league, message,
            )
            try:
                if league in ("nba","nhl") and os.getenv("PROPPULSE_APPROVED_LEAGUE_FEEDS", "").lower() != "true":
                    raise ValueError("Independent league feed permission not confirmed")
                if league == "nba":
                    try:
                        games, players = _bx_nba(slate_date)
                        if games and not players:
                            feed_errors[-1]["message"] = "NBA history unavailable"
                        _project(league, sport, players, all_props, "Ball Exclusives")
                        all_games.extend(games)
                        schedule_sources["NBA"] = "Ball Exclusives"
                        logging.getLogger(__name__).warning("NBA league feed %d games %d players", len(games), len(players))
                        if players or not games:
                            feed_errors.pop()
                        continue
                    except Exception as bx_error:
                        logging.getLogger(__name__).warning("NBA alternate failed: %s", bx_error)
                games = fallback_schedule(league, slate_date, _league_json, _fetch_text)
                all_games.extend(games)
                schedule_sources[league.upper()] = {"nba": "NBA", "nhl": "NHL", "nfl": "nflverse"}[league]
                if league in ("nba", "nhl"):
                    players = _league_players(league, games, slate_date)
                    before = len(all_props)
                    _project(league, sport, players, all_props, league.upper())
                    logging.getLogger(__name__).warning("%s league feed %d games %d estimates", league, len(games), len(all_props)-before)
                    if len(all_props) > before or not games:
                        feed_errors.pop()
                    else:
                        feed_errors[-1]["message"] = "No qualifying player logs"
            except Exception as fallback_exc:
                logging.getLogger(__name__).warning("Schedule fallback failed for %s: %s", league, fallback_exc)
                feed_errors[-1]["message"] += "; alternate feed unavailable"
            continue

        injuries = fetch_injuries_map(sport, league)
        athletes: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, ev in enumerate(sb["events"]):
            try:
                start = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                if start.tzinfo is None or start.astimezone(ET).date() != slate_date:
                    continue
                comp = ev["competitions"][0]
            except (KeyError, ValueError, TypeError, IndexError):
                continue
            short_name = ev.get("shortName", "")
            status_detail = comp.get("status", {}).get("type", {}).get("shortDetail", "")
            all_games.append({
                "id": ev.get("id"),
                "league": league.upper(),
                "matchup": short_name,
                "time": status_detail,
            })
            if index >= max_games:
                continue
            for c in comp.get("competitors", []):
                t = c.get("team", {})
                for ldr in c.get("leaders", []):
                    for item in ldr.get("leaders", [])[:1]:
                        ath = item.get("athlete", {})
                        aid = ath.get("id")
                        if aid and aid not in seen_ids:
                            seen_ids.add(aid)
                            name = ath.get("displayName", "")
                            inj_status = injuries.get(name.lower(), "")
                            if not include_out and inj_status.lower() in ("out", "injured reserve", "ir"):
                                continue
                            athletes.append({
                                "id": aid,
                                "name": name,
                                "pos": ath.get("position", {}).get("abbreviation", ""),
                                "team": t.get("abbreviation", ""),
                                "teamName": t.get("displayName", ""),
                                "headshot": ath.get("headshot", ""),
                                "gameId": ev.get("id"),
                                "matchup": short_name,
                                "gameTime": status_detail,
                                "injuryStatus": inj_status,
                                "league": league.upper(),
                            })

        _project(league, sport, athletes[:max_players], all_props, "ESPN")

    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "slateDate": slate_date.isoformat(),
        "scheduleSources": schedule_sources,
        "source": "nflverse, Ball Exclusives, league feeds and ESPN; player prices are model estimates, not live sportsbook quotes",
        "feedErrors": feed_errors,
        "games": all_games,
        "props": all_props,
    }
    # Cache partial results briefly to avoid hammering an unavailable provider.
    db.set_cache(cache_key, payload)
    return payload


def fetch_optional_odds_api(sport_key: str = "basketball_nba") -> dict[str, Any]:
    """Optional Phase 2 TheOddsAPI fetcher (cached 60 min, Ontario-friendly books)."""
    api_key = db.get_saved_odds_api_key()
    if not api_key:
        return {"enabled": False, "message": "No ODDS_API_KEY configured. Running in zero-key mode."}
    cache_key = f"oddsapi_{sport_key}"
    cached = db.get_cache(cache_key, max_age_seconds=3600)
    if cached:
        return {"enabled": True, "cached": True, **cached}
    url = (
        f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        f"?apiKey={api_key}&regions=us&markets=h2h,spreads,totals"
        f"&bookmakers=fanduel,draftkings,betmgm,pinnacle&oddsFormat=american"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=12) as resp:
        remaining = resp.headers.get("x-requests-remaining", "unknown")
        events = json.loads(resp.read().decode("utf-8"))
    result = {"sport": sport_key, "remaining_credits": remaining, "events_count": len(events), "events": events[:15]}
    db.set_cache(cache_key, result)
    return {"enabled": True, "cached": False, **result}


def auto_settle_pending_tickets() -> dict[str, Any]:
    """Phase 3: Check final ESPN box scores and settle pending tickets automatically."""
    tickets = [t for t in db.list_tickets() if t["status"] == "pending"]
    if not tickets:
        return {"checked": 0, "settled": 0, "details": []}

    league_sport = {"NBA": ("basketball", "nba"), "NFL": ("football", "nfl"), "NHL": ("hockey", "nhl")}
    stat_label_to_keys = {
        "Points": ["PTS"],
        "Rebounds": ["REB"],
        "Assists": ["AST"],
        "Pts+Reb+Ast": ["PTS", "REB", "AST"],
        "3-Pointers": ["3PT"],
        "Shots on Goal": ["SOG"],
        "Passing Yards": ["YDS"],
        "Rushing Yards": ["YDS"],
        "Receiving Yards": ["YDS"],
        "Receptions": ["REC"],
    }

    summary_cache: dict[str, dict[str, Any]] = {}
    settled_details = []

    for ticket in tickets:
        leg_outcomes = []
        for leg in ticket.get("legs", []):
            lg = (leg.get("league") or "").upper()
            gid = str(leg.get("gameId") or "")
            if lg not in league_sport or not gid.isdigit():
                leg_outcomes.append("pending")
                continue
            sport, league = league_sport[lg]
            cache_k = f"{league}_{gid}"
            if cache_k not in summary_cache:
                try:
                    summary_cache[cache_k] = _fetch_json(
                        f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/summary?event={gid}",
                        timeout=8,
                    )
                except Exception:
                    summary_cache[cache_k] = {}

            summ = summary_cache[cache_k]
            comp = summ.get("header", {}).get("competitions", [{}])[0]
            completed = comp.get("status", {}).get("type", {}).get("completed", False)
            if not completed:
                leg_outcomes.append("pending")
                continue

            # Search player in boxscore
            target_name = (leg.get("player") or "").strip().lower()
            found_val = None
            for team_box in summ.get("boxscore", {}).get("players", []):
                for cat in team_box.get("statistics", []):
                    labels = cat.get("labels", [])
                    for ath_entry in cat.get("athletes", []):
                        aname = (ath_entry.get("athlete", {}).get("displayName") or "").strip().lower()
                        if aname == target_name:
                            stats = ath_entry.get("stats", [])
                            if len(stats) == len(labels):
                                smap = dict(zip(labels, stats))
                                keys = stat_label_to_keys.get(leg.get("statLabel"), [])
                                if keys and all(k in smap for k in keys):
                                    total = 0.0
                                    for k in keys:
                                        raw_v = str(smap[k]).split("-")[0]
                                        try:
                                            total += float(raw_v)
                                        except Exception:
                                            pass
                                    found_val = total
            if found_val is None:
                leg_outcomes.append("pending")
            else:
                line = float(leg.get("line", 0))
                side = leg.get("side", "Over")
                hit = (found_val > line) if side == "Over" else (found_val < line)
                leg_outcomes.append("won" if hit else "lost")

        if "lost" in leg_outcomes:
            res = db.settle_ticket(ticket["id"], "lost")
            settled_details.append({"id": ticket["id"], "status": "lost", "profit": res["profit"] if res else 0})
        elif leg_outcomes and all(o == "won" for o in leg_outcomes):
            res = db.settle_ticket(ticket["id"], "won")
            settled_details.append({"id": ticket["id"], "status": "won", "profit": res["profit"] if res else 0})

    return {"checked": len(tickets), "settled": len(settled_details), "details": settled_details}
