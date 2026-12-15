"""Resolve only completed games and unambiguous player stats."""

import os
from datetime import datetime

from nflverse_provider import BASE, STATS, number

NFL = {
    "Passing Yards": ("passing", "PASS_YDS"),
    "Rushing Yards": ("rushing", "RUSH_YDS"),
    "Receiving Yards": ("receiving", "REC_YDS"),
    "Receptions": ("receiving", "REC"),
}
SPORT = {"NFL": "football/nfl", "NBA": "basketball/nba", "NHL": "hockey/nhl"}


def grade(leg, value):
    if value is None or leg.get("side") not in ("Over", "Under"):
        return "pending"
    if value == leg["line"]:
        return "push"
    return "won" if (value > leg["line"]) == (leg["side"] == "Over") else "lost"


def combine(outcomes):
    if "lost" in outcomes:
        return "lost"
    if not outcomes or "pending" in outcomes:
        return None
    if all(v == "push" for v in outcomes):
        return "void"
    # Partial pushes require the book's actual repricing.
    return "won" if all(v == "won" for v in outcomes) else None


def box_value(summary, leg):
    if not summary["header"]["competitions"][0]["status"]["type"]["completed"]:
        return None
    stat = leg["statLabel"]
    keys = {
        "Points": ["PTS"],
        "Rebounds": ["REB"],
        "Assists": ["AST"],
        "Pts+Reb+Ast": ["PTS", "REB", "AST"],
        "3-Pointers": ["3PT"],
        "Shots on Goal": ["S"],
        "Receptions": ["REC"],
    }.get(stat, ["YDS"] if stat in NFL else [])
    values = []
    for team in summary["boxscore"]["players"]:
        for cat in team["statistics"]:
            name = (cat.get("name") or cat.get("type") or "").lower()
            if stat in NFL and name != NFL[stat][0]:
                continue
            for row in cat["athletes"]:
                if row.get("didNotPlay") or row.get("notActive"):
                    continue
                athlete = row["athlete"]
                pid = str(leg.get("playerId", ""))
                if pid.isdigit() and athlete.get("id"):
                    if str(athlete["id"]) != pid:
                        continue
                elif athlete["displayName"].casefold() != leg["player"].casefold():
                    continue
                if len(cat["labels"]) != len(row["stats"]):
                    continue
                stats = dict(zip(cat["labels"], row["stats"]))
                if "SOG" in stats:
                    stats["S"] = stats["SOG"]
                if stat == "Points" and leg["league"] == "NHL" and "PTS" not in stats:
                    keys = ["G", "A"]
                if keys and all(k in stats for k in keys):
                    nums = [
                        number(str(stats[k]).split("-")[0] if k == "3PT" else stats[k])
                        for k in keys
                    ]
                    if None not in nums:
                        values.append(sum(nums))
    return values[0] if len(values) == 1 else None


class Results:
    def __init__(self, fetch, bulk):
        self.fetch, self.bulk = fetch, bulk
        self.cache = {}

    def once(self, key, fn):
        if key not in self.cache:
            self.cache[key] = None
            self.cache[key] = fn()
        return self.cache[key]

    def nfl(self, leg, gid):
        season = int(gid[:4])

        def load():
            games = self.bulk(
                "schedules",
                BASE + "schedules/games.csv",
                300,
                (
                    "game_id",
                    "gameday",
                    "gametime",
                    "season",
                    "week",
                    "away_team",
                    "home_team",
                    "game_type",
                ),
            )
            final = {
                r["game_id"]
                for r in games
                if number(r.get("away_score")) is not None
                and number(r.get("home_score")) is not None
            }
            rows = self.bulk(
                "stats_" + str(season),
                BASE + f"stats_player/stats_player_week_{season}.csv",
                3600,
                (
                    "player_id",
                    "player_display_name",
                    "position",
                    "game_id",
                    "team",
                    *STATS.values(),
                ),
            )
            return {
                (r["game_id"], r["player_id"]): r for r in rows if r["game_id"] in final
            }

        index = self.once(season, load)
        row = index[gid, leg["playerId"].removeprefix("nflverse:")]
        return number(row[STATS[NFL[leg["statLabel"]][1]]])

    def league_value(self, leg, gid):
        provider, game = gid.split(":")
        pid = leg["playerId"].removeprefix(provider + "-")
        if not game.isdigit() or not pid.isdigit():
            return None
        if provider == "nba":
            url = f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{game}.json"
            g = self.once(url, lambda: self.fetch(url))["game"]
            if g["gameStatus"] != 3 or str(g["gameId"]) != game:
                return None
            for side in ("homeTeam", "awayTeam"):
                for player in g[side]["players"]:
                    if (
                        str(player["personId"]) != pid
                        or str(player.get("played")) != "1"
                    ):
                        continue
                    stats = player["statistics"]
                    keys = {
                        "Points": ["points"],
                        "Rebounds": ["reboundsTotal"],
                        "Assists": ["assists"],
                        "3-Pointers": ["threePointersMade"],
                        "Pts+Reb+Ast": ["points", "reboundsTotal", "assists"],
                    }
                    return sum(number(stats[k]) for k in keys[leg["statLabel"]])
        if provider == "nhl":
            url = f"https://api-web.nhle.com/v1/gamecenter/{game}/boxscore"
            g = self.once(url, lambda: self.fetch(url))
            if g["gameState"] not in ("FINAL", "OFF") or str(g["id"]) != game:
                return None
            for side in ("homeTeam", "awayTeam"):
                for kind in ("forwards", "defense"):
                    for player in g["playerByGameStats"][side][kind]:
                        if str(player["playerId"]) == pid and player.get("toi") not in (
                            None,
                            "00:00",
                            "0:00",
                        ):
                            return number(
                                player[
                                    {"Points": "points", "Shots on Goal": "sog"}[
                                        leg["statLabel"]
                                    ]
                                ]
                            )
        return None

    def value(self, leg):
        try:
            gid = str(leg["gameId"])
            route = SPORT[leg["league"]]
            if gid.startswith("nflverse:"):
                return self.nfl(leg, gid.split(":")[1])
            if (
                gid.startswith(("nba:", "nhl:"))
                and os.getenv("PROPPULSE_APPROVED_LEAGUE_FEEDS", "").lower() == "true"
            ):
                return self.league_value(leg, gid)
            base = "https://site.api.espn.com/apis/site/v2/sports/" + route
            if not gid.isdigit():
                if not gid.startswith(("bx:", "nhl:", "nba:")):
                    return None
                day = datetime.fromisoformat(leg["slateDate"]).strftime("%Y%m%d")
                url = base + "/scoreboard?dates=" + day
                board = self.once(url, lambda: self.fetch(url))
                ids = [
                    e["id"] for e in board["events"] if e["shortName"] == leg["matchup"]
                ]
                if len(ids) != 1:
                    return None
                gid = ids[0]
            url = base + "/summary?event=" + gid
            return box_value(self.once(url, lambda: self.fetch(url)), leg)
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            IndexError,
            OverflowError,
        ):
            return None
