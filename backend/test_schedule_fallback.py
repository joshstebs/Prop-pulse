import unittest
from datetime import date
from schedule_fallback import fallback_schedule

DAY = date(2026, 12, 12)

def unused(*args, **kwargs):
    raise AssertionError("unexpected fetch")

class ScheduleTests(unittest.TestCase):
    def test_nba_toronto_date(self):
        base = {"gameId": "123", "awayTeam": {"teamTricode": "TOR"}, "homeTeam": {"teamTricode": "BOS"}}
        games = [dict(base, gameDateTimeUTC="2026-12-13T02:00:00Z"),
                 dict(base, gameId="124", gameDateTimeUTC="2026-12-12T02:00:00Z")]
        result = fallback_schedule("nba", DAY, lambda *a, **k: {"leagueSchedule": {"gameDates": [{"games": games}]}}, unused)
        self.assertEqual([x["id"] for x in result], ["nba:123"])
    def test_nhl_exact_day(self):
        data = {"gameWeek": [{"date": "2026-12-11", "games": []}, {"date": "2026-12-12", "games": [{"id": 123, "awayTeam": {"abbrev": "TOR"}, "homeTeam": {"abbrev": "DET"}, "startTimeUTC": "2026-12-13T00:00:00Z"}]}]}
        result = fallback_schedule("nhl", DAY, lambda *a, **k: data, unused)
        self.assertEqual(result[0]["id"], "nhl:123")
    def test_nfl_date_filter(self):
        csv = "gameday,game_id,away_team,home_team,gametime\n2026-12-11,old,BUF,NYJ,20:00\n2026-12-12,new,BUF,MIA,13:00\n"
        result = fallback_schedule("nfl", DAY, unused, lambda *a, **k: csv)
        self.assertEqual([x["id"] for x in result], ["nflverse:new"])
    def test_missing_nhl_date_is_failure(self):
        with self.assertRaises(ValueError):
            fallback_schedule("nhl", DAY, lambda *a, **k: {"gameWeek": []}, unused)
    def test_reject_injected_identity(self):
        csv = "gameday,game_id,away_team,home_team,gametime\n2026-12-12,bad,<script>,MIA,13:00\n"
        with self.assertRaises(ValueError):
            fallback_schedule("nfl", DAY, unused, lambda *a, **k: csv)

if __name__ == "__main__":
    unittest.main()
