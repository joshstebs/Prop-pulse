"""Optional timestamped context from a local, owner-supplied JSON export."""

import json
import os
from datetime import datetime
from math import isfinite
from pathlib import Path


def load(now):
    path = os.getenv("PROPPULSE_CONTEXT_FILE")
    result = {}
    if not path:
        return result
    with Path(path).open() as f:
        rows = json.loads(f.read(2000000))
    for r in rows:
        stamp = datetime.fromisoformat(r["observedAt"])
        if not stamp.tzinfo or not 0 <= (now - stamp).total_seconds() <= 3600:
            continue
        result[str(r["gameId"]), str(r["playerId"])] = r
    return result


def effects(p, context):
    data = context.get((str(p["gameId"]), str(p["playerId"])), {})
    out = {}

    def signal(field, name, weight):
        ratio = data.get(field)
        if type(ratio) in (int, float) and isfinite(ratio) and 0 <= ratio <= 3:
            out[name] = weight * (ratio - 1)

    signal("lineupUsageRatio", "Lineup change", 0.3)
    if p["league"] == "NBA":
        signal("paceRatio", "Pace", 0.5)
    if p["league"] == "NHL":
        signal("powerPlayTimeRatio", "Power play", 0.15)
        if p["statKey"] == "PTS":
            signal("goalieGoalsAllowedRatio", "Goalie", 0.2)
    if p["league"] == "NFL":
        signal("redZoneShareRatio", "Red zone", 0.08)
        wind = data.get("windKmh")
        if (
            p["statKey"] != "RUSH_YDS"
            and data.get("outdoors") is True
            and type(wind) in (float, int)
            and 20 < wind < 200
        ):
            out["Wind"] = -0.002 * (wind - 20)
    return out
