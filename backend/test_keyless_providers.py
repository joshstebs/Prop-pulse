import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo
from nflverse_provider import build_nflverse, reference_odds, rows
from open_model_reference import parse_model_reference
from exchange_reference import parse_exchange_reference

DAY=date(2026,12,12)
NOW=datetime(2026,12,12,12,tzinfo=ZoneInfo("America/Toronto"))

def game(i, day, time="20:00", final=False):
    return dict(game_id=f"g{i}",gameday=day,gametime=time,season="2026",week=str(i),
                away_team="BUF",home_team="MIA",game_type="REG",
                home_score="20" if final else "",away_score="21" if final else "",
                away_moneyline="-120",home_moneyline="110",total_line="45.5")
def stat(i):
    return dict(player_id="p1",player_display_name="Sample Player",position="QB",
                game_id=f"g{i}",team="BUF",passing_yards="220",rushing_yards="15",
                receiving_yards="0",receptions="0")

class KeylessTests(unittest.TestCase):
    def setUp(self):
        self.games=[game(i,f"2026-11-{i:02}",final=True) for i in range(1,7)]+[game(14,DAY.isoformat())]
        self.stats=[stat(i) for i in range(1,7)]+[stat(14)]
        self.roster=[dict(gsis_id="p1",team="BUF",week="14",status="ACT")]
    def bulk(self,key,*args):
        return self.games if key=="schedules" else self.stats if key.startswith("stats") else self.roster
    def test_current_slate_and_completed_history(self):
        g,p,w=build_nflverse(DAY,NOW,None,self.bulk)
        self.assertEqual(len(g),1)
        self.assertEqual(g[0]["referenceOdds"]["away_moneyline"],-120)
        self.assertTrue(p)
        self.assertEqual(len(p[0]["games"]),6)
        self.assertEqual(p[0]["oddsKind"],"model_estimate")
        self.assertEqual(p[0]["gameId"],"nflverse:g14")
        self.assertFalse(w)
    def test_roster_required(self):
        self.roster=[]
        g,p,w=build_nflverse(DAY,NOW,None,self.bulk)
        self.assertEqual(len(g),1)
        self.assertFalse(p)
        self.assertTrue(w)
    def test_started_game_not_projected(self):
        self.games[-1]["gametime"]="11:00"
        g,p,w=build_nflverse(DAY,NOW,None,self.bulk)
        self.assertEqual(len(g),1)
        self.assertFalse(p)
    def test_history_outage_keeps_schedule(self):
        def bulk(key,*args):
            if key!="schedules": raise OSError("offline")
            return self.games
        g,p,w=build_nflverse(DAY,NOW,None,bulk)
        self.assertEqual(len(g),1)
        self.assertFalse(p)
        self.assertTrue(w)
    def test_odds_missing_and_nonfinite(self):
        self.assertEqual(reference_odds({"away_moneyline":"nan","home_moneyline":"","total_line":"45.5"}),{"total_line":45.5})
    def test_csv_schema(self):
        with self.assertRaises(ValueError):
            rows("wrong\n1\n",["game_id"])
    def test_model_locked_stale_and_date_filter(self):
        p={"updatedUtc":"2026-12-12T16:00:00Z","picks":[]}
        row={"locked":False,"gameTimeUtc":"2026-12-13T02:00:00Z","modelProbabilityPct":50,
             "fairOdds":2,"game":"A @ B","market":"Head to Head","selection":"A","line":None}
        p["picks"]=[row,dict(row,locked=True),dict(row,gameTimeUtc="2026-12-14T02:00:00Z")]
        result=parse_model_reference(p,"nba",DAY,NOW)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["oddsKind"],"external_model_estimate")
        p["updatedUtc"]="2026-12-10T16:00:00Z"
        with self.assertRaises(ValueError):
            parse_model_reference(p,"nba",DAY,NOW)

class ExchangeReferenceTests(unittest.TestCase):
    def test_only_fresh_future_today_unique_valid_rows(self):
        header="source,league,event_title,event_slug,start_time,side,kalshi_implied,generated_at\n"
        valid="sports,nba,A at B,a-b,2026-12-13T01:00:00Z,A,0.55,2026-12-12T16:30:00Z\n"
        old=valid.replace("16:30","12:30")
        other=valid.replace(",nba,",",nhl,")
        started=valid.replace("2026-12-13T01:00","2026-12-12T16:00")
        bad=valid.replace("0.55","nan")
        nextday=valid.replace("2026-12-13T01:00","2026-12-14T01:00")
        rows=parse_exchange_reference(header+valid+valid+old+other+started+bad+nextday,"nba",DAY,NOW)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["oddsKind"],"exchange_implied_reference")
        self.assertEqual(rows[0]["impliedProbability"],.55)
        self.assertEqual(rows[0]["indicativeDecimal"],1.818)

    def test_unknown_schema(self):
        with self.assertRaises(ValueError):
            parse_exchange_reference("foo,bar\n1,2","nba",DAY,NOW)

if __name__=="__main__":
    unittest.main()
