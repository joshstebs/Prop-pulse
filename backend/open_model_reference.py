"""Optional independent CC BY 4.0 model prices; not bookmaker quotes."""
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/Toronto")
CREDIT = "Bet Better — https://betbetter.world (CC BY 4.0)"

def parse_model_reference(payload, league, day, now):
    updated = datetime.fromisoformat(payload["updatedUtc"].replace("Z", "+00:00"))
    if updated.tzinfo is None or not now-timedelta(hours=24) <= updated <= now+timedelta(minutes=5):
        raise ValueError("Model feed timestamp is stale or invalid")
    if not isinstance(payload.get("picks"), list):
        raise ValueError("Invalid model feed")
    result = []
    for row in payload["picks"][:200]:
        try:
            if row.get("locked") is not False:
                continue
            start = datetime.fromisoformat(row["gameTimeUtc"].replace("Z","+00:00"))
            p = float(row["modelProbabilityPct"])
            odds = float(row["fairOdds"])
            if start.tzinfo is None or start.astimezone(ET).date() != day or start <= now:
                continue
            if not 0 < p <= 100 or not math.isfinite(odds) or abs(100/p-odds) > .02:
                continue
            line = row.get("line")
            if line is not None and not math.isfinite(float(line)):
                continue
            result.append({"league":league.upper(),"game":str(row["game"])[:160],
                "startTime":start.isoformat(),"market":str(row["market"])[:80],
                "selection":str(row["selection"])[:100],"line":line,
                "fairDecimal":odds,"probabilityPct":p,"updatedAt":updated.isoformat(),
                "oddsKind":"external_model_estimate","attribution":CREDIT})
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return result
