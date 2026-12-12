"""Schedule-only fallback adapters. Never supply player props or settlement IDs."""
import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/Toronto")

def _game(league, provider, game_id, away, home, time):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(v or "")) for v in (game_id, away, home)):
        raise ValueError("Invalid game identity")
    if not re.fullmatch(r"[0-9: APMET]+|TBD", time):
        raise ValueError("Invalid game time")
    return {"id": f"{provider}:{game_id}", "league": league,
            "matchup": f"{away} @ {home}", "time": time, "scheduleSource": provider}

def fallback_schedule(league, slate_date, fetch_json, fetch_text):
    iso = slate_date.isoformat()
    if league == "nba":
        data = fetch_json("https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json", timeout=10)
        schedule = data["leagueSchedule"]["gameDates"]
        if not isinstance(schedule, list) or not schedule:
            raise ValueError("NBA schedule unavailable")
        result = []
        for day in schedule:
            for game in day["games"]:
                start = datetime.fromisoformat(game["gameDateTimeUTC"].replace("Z", "+00:00"))
                if start.tzinfo is None:
                    raise ValueError("NBA start lacks timezone")
                if start.astimezone(ET).date() == slate_date:
                    result.append(_game("NBA", "nba", game["gameId"],
                        game["awayTeam"]["teamTricode"], game["homeTeam"]["teamTricode"],
                        start.astimezone(ET).strftime("%I:%M %p ET")))
        return result
    if league == "nhl":
        data = fetch_json(f"https://api-web.nhle.com/v1/schedule/{iso}", timeout=10)
        days = data["gameWeek"]
        day = next((d for d in days if d["date"] == iso), None)
        if day is None:
            raise ValueError("NHL response lacks requested date")
        return [_game("NHL", "nhl", g["id"], g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"],
                      datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00")).astimezone(ET).strftime("%I:%M %p ET"))
                for g in day["games"]]
    if league == "nfl":
        rows = csv.DictReader(io.StringIO(fetch_text(
            "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv", timeout=10)))
        if not {"gameday", "game_id", "away_team", "home_team", "gametime"}.issubset(rows.fieldnames or []):
            raise ValueError("NFL schedule schema invalid")
        return [_game("NFL", "nflverse", g["game_id"], g["away_team"], g["home_team"],
                      (g["gametime"] + " ET") if g["gametime"] else "TBD")
                for g in rows if g["gameday"] == iso]
    raise ValueError("Unsupported league")
