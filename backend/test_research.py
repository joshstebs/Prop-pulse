import json
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import db
import forecast
import grading
import research
from schedule_fallback import ET


def slate():
    now = datetime.now(ET)
    start = now.replace(hour=23, minute=59, second=59)
    rows = [
        {
            "val": i + 15,
            "usage": i + 20,
            "date": (now - timedelta(days=10 - i)).date().isoformat(),
            "opp": "ABC",
            "home": i % 2 == 0,
        }
        for i in range(10)
    ]
    p = {
        "id": "nba_1_PTS",
        "playerId": "1",
        "player": "Sample Player",
        "team": "BOS",
        "league": "NBA",
        "teamName": "Boston",
        "pos": "PG",
        "gameId": "42",
        "matchup": "BOS @ NYK",
        "gameTime": "11:59 PM ET",
        "statKey": "PTS",
        "statLabel": "Points",
        "statsSource": "fixture",
        "projected": 20.5,
        "std": 3,
        "line": 19.5,
        "injuryStatus": "",
        "games": rows,
    }
    return forecast.enrich(
        {
            "slateDate": now.date().isoformat(),
            "games": [
                {
                    "id": "42",
                    "league": "NBA",
                    "matchup": p["matchup"],
                    "startTime": start.isoformat(),
                    "time": p["gameTime"],
                }
            ],
            "props": [p],
            "feedErrors": [],
            "scheduleSources": {},
        },
        now,
    )


def box(name="rushing", val="-2"):
    return {
        "header": {"competitions": [{"status": {"type": {"completed": True}}}]},
        "boxscore": {
            "players": [
                {
                    "statistics": [
                        {
                            "name": name,
                            "labels": ["YDS"],
                            "athletes": [{"athlete": {"id": "1"}, "stats": [val]}],
                        }
                    ]
                }
            ]
        },
    }


class ModelTests(unittest.TestCase):
    def test_push(self):
        self.assertEqual(grading.grade({"side": "Under", "line": 10}, 10), "push")
        self.assertEqual(grading.combine(["push"]), "void")
        self.assertIsNone(grading.combine(["won", "push"]))
        self.assertEqual(grading.combine(["lost", "push"]), "lost")

    def test_yards(self):
        leg = {"statLabel": "Rushing Yards", "playerId": "1", "league": "NFL"}
        self.assertEqual(grading.box_value(box(), leg), -2)
        self.assertIsNone(grading.box_value(box("passing"), leg))
        self.assertIsNone(grading.box_value(box(val="--"), leg))

    def test_nflverse(self):
        def bulk(key, *args):
            return [
                {
                    "game_id": "2026_01_X_Y",
                    "home_score": "0",
                    "away_score": "3",
                    "player_id": "1",
                    "passing_yards": "258",
                }
            ]

        result = grading.Results(None, bulk)
        self.assertEqual(
            result.value(
                {
                    "league": "NFL",
                    "gameId": "nflverse:2026_01_X_Y",
                    "playerId": "nflverse:1",
                    "statLabel": "Passing Yards",
                }
            ),
            258,
        )

    def test_forecast(self):
        p = slate()["props"][0]
        self.assertIn("Minutes", p["factors"])
        self.assertIn("Back-to-back", p["factors"])
        self.assertIn("Road split", p["factors"])
        self.assertNotIn("Pace", p["factors"])
        self.assertEqual(forecast.minutes("PT23M30.00S"), 23.5)
        self.assertAlmostEqual(forecast.probability(10, 3, 10)[0], 0.5)
        self.assertGreater(forecast.probability(10, 3, 10)[1], 0)
        self.assertAlmostEqual(forecast.probability(10, 3, 10.5)[1], 0)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = patch.object(db, "DEFAULT_DB_PATH", Path(tmp.name) / "test.db")
        override.start()
        self.addCleanup(override.stop)
        db.init_db()
        research.init()
        self.key = research.capture(slate())["props"][0]["forecastId"]
        self.q = {
            "book": "Book A",
            "observedAt": datetime.now(ET).isoformat(),
            "line": 19.5,
            "over": 115,
            "under": -125,
        }

    def test_freeze_and_close(self):
        changed = slate()
        changed["props"][0]["projected"] = 999
        research.capture(changed)
        with db._connect() as c:
            rows = c.execute("SELECT body FROM forecasts").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(json.loads(rows[0][0])["projected"], 999)
            c.execute("UPDATE forecasts SET start=0")
            with self.assertRaises(ValueError):
                research.store_quote(c, self.key, self.q, time.time(), "manual")

    def test_validation(self):
        with db._connect() as c:
            for override in [
                {"over": 99},
                {"line": 1.2},
                {"under": None, "over": None},
                {"observedAt": (datetime.now(ET) - timedelta(minutes=16)).isoformat()},
            ]:
                with self.assertRaises(ValueError):
                    research.store_quote(
                        c, self.key, self.q | override, time.time(), "manual"
                    )

    def test_paper_roi_and_open(self):
        with db._connect() as c:
            research.store_quote(c, self.key, self.q, time.time(), "manual")
            research.store_quote(
                c,
                self.key,
                self.q | {"line": 21, "observedAt": datetime.now(ET).isoformat()},
                time.time(),
                "manual",
            )
            self.assertEqual(research.quotes(c, self.key)[0]["opening"], 19.5)
            c.execute("UPDATE forecasts SET actual=24")
        groups = {r["origin"]: r for r in research.summary()}
        self.assertIsNone(groups["model"]["roi"])
        self.assertEqual(groups["manual"]["roi"], 1.15)
        self.assertEqual(groups["manual"]["decisions"], 1)

    def test_unresolved(self):
        self.assertEqual(research.summary()[0]["pending"], 1)
        self.assertIsNone(research.summary()[0]["accuracy"])


class ReplayTests(unittest.TestCase):
    def test_replay(self):
        from datetime import date

        from backtest import replay

        p = slate()["props"][0]
        rows = [
            (p | {"slateDate": "2026-02-01"}, 20),
            (p | {"slateDate": "2026-03-01"}, 25),
            (p, None),
        ]
        results = list(replay(rows, p["version"], date(2026, 3, 1), "Minutes", 0))
        self.assertEqual([r["n"] for r in results], [1, 1])
        self.assertEqual(results[-1]["period"], "holdout")

    def test_context(self):
        from context_inputs import effects

        p = {"gameId": "1", "playerId": "2", "league": "NFL", "statKey": "PASS_YDS"}
        weather = {"outdoors": True, "windKmh": 35}
        self.assertLess(effects(p, {("1", "2"): weather})["Wind"], 0)
        self.assertNotIn(
            "Wind", effects(p, {("1", "2"): weather | {"outdoors": False}})
        )


class LeagueTests(unittest.TestCase):
    @patch.dict("os.environ", {"PROPPULSE_APPROVED_LEAGUE_FEEDS": "true"})
    def test_league_finals(self):
        nba = {
            "game": {
                "gameId": "21",
                "gameStatus": 3,
                "homeTeam": {
                    "players": [
                        {"personId": "7", "played": "1", "statistics": {"assists": 6}}
                    ]
                },
            }
        }
        nhl = {
            "id": 22,
            "gameState": "OFF",
            "playerByGameStats": {
                "homeTeam": {"forwards": [{"playerId": 8, "toi": "23:01", "sog": 4}]}
            },
        }
        lookup = grading.Results(lambda url: nba if "nba.com" in url else nhl, None)
        self.assertEqual(
            lookup.value(
                {
                    "league": "NBA",
                    "playerId": "nba-7",
                    "gameId": "nba:21",
                    "statLabel": "Assists",
                }
            ),
            6,
        )
        self.assertEqual(
            lookup.value(
                {
                    "league": "NHL",
                    "playerId": "nhl-8",
                    "gameId": "nhl:22",
                    "statLabel": "Shots on Goal",
                }
            ),
            4,
        )
        nba["game"]["gameStatus"] = 2
        self.assertIsNone(
            lookup.value(
                {
                    "league": "NBA",
                    "playerId": "nba-7",
                    "gameId": "nba:21",
                    "statLabel": "Assists",
                }
            )
        )
