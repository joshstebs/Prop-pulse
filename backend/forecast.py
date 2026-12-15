"""Keyless, deterministic pregame model. All adjustments are hypotheses."""

import re
from collections import defaultdict
from datetime import date, datetime
from math import erf, isfinite, sqrt
from statistics import mean

import context_inputs
from schedule_fallback import ET

VERSION = "context-1"


def minutes(raw):
    match = re.fullmatch(r"(?:PT)?(\d+(?:\.\d+)?)(?:[M:](\d+(?:\.\d+)?)S?)?", str(raw))
    return float(match[1]) + float(match[2] or 0) / 60 if match else None


def probability(mu, sigma, line):
    # Conditional on a decision. Integer lines can push.
    cdf = lambda x: 0.5 * (1 + erf((x - mu) / (max(0.75, sigma) * sqrt(2))))
    high, low = int(line // 1) + 0.5, int(-(-line // 1)) - 0.5
    win, loss = 1 - cdf(high), cdf(low)
    return min(0.94, max(0.06, win / (win + loss))), max(0, 1 - win - loss)


def kickoff(game, day):
    try:
        if game.get("startTime"):
            dt = datetime.fromisoformat(game["startTime"])
            return dt.astimezone(ET) if dt.tzinfo else None
        return datetime.strptime(
            day + " " + game["time"], "%Y-%m-%d %I:%M %p ET"
        ).replace(tzinfo=ET)
    except (ValueError, TypeError, KeyError):
        return None


def enrich(payload, now):
    games = {g["id"]: g for g in payload["games"]}
    try:
        context = context_inputs.load(now)
    except (KeyError, ValueError, TypeError, OSError):
        context = {}
        payload["feedErrors"].append(
            {"league": "Context", "message": "Context file unavailable"}
        )
    pool = defaultdict(list)
    props = []
    for p in payload["props"]:
        game = games.get(p["gameId"], {})
        start = kickoff(game, payload["slateDate"])
        if (
            not start
            or start <= now
            or start.date().isoformat() != payload["slateDate"]
        ):
            continue
        p["startTime"] = start.isoformat()
        p["slateDate"] = payload["slateDate"]
        p["modelLine"] = p["line"]
        p["version"] = VERSION
        p["baseline"] = p["projected"]
        props.append(p)
        # Opponent residuals from other players only, normalized to player level.
        for g in p["games"]:
            opponent = g["opp"].split()[-1] if g["opp"].strip() else ""
            pool[p["league"], p["statKey"], opponent].append(
                (p["playerId"], g["date"], g["val"] / max(1, p["baseline"]) - 1)
            )
    for p in props:
        rows = p["games"]
        vals = [r["val"] for r in rows]
        avg = mean(vals)
        season = p.pop("seasonMean", None)
        base = season if season is not None else avg
        effects = {"History": round(base, 3)}

        def add(label, fraction, bound=0.08, effects=effects, base=base):
            if isfinite(fraction):
                effects[label] = round(max(-bound, min(bound, fraction)) * base, 3)

        add(
            "Recent form",
            (0.6 * avg + 0.4 * mean(vals[-5:]) - base) / max(1, base) * len(vals) / 15,
            0.18,
        )
        teams = p["matchup"].split(" @ ")
        if len(teams) == 2 and p["team"] in teams:
            home = p["team"] == teams[1]
            opp = teams[0] if home else teams[1]
            other = [
                (d, v)
                for pid, d, v in pool[p["league"], p["statKey"], opp]
                if pid != p["playerId"]
            ]
            if len(other) >= 6 and len({d for d, v in other}) >= 3:
                add(
                    "Opponent sample",
                    sum(max(-1, min(1, v)) for d, v in other) / (len(other) + 20),
                )
            split = [r["val"] for r in rows if r.get("home") is home]
            if 3 <= len(split) < len(rows):
                add(
                    "Home split" if home else "Road split",
                    0.18 * (mean(split) - avg) / max(1, avg),
                    0.05,
                )
        usage = [g.get("usage") for g in rows]
        if all(v is not None and v >= 0 for v in usage) and mean(usage) > 0:
            add(
                {"NFL": "Opportunity share", "NBA": "Minutes", "NHL": "Ice time"}[
                    p["league"]
                ],
                (mean(usage[-3:]) / mean(usage) - 1) * 0.4,
                0.1,
            )
        try:
            gap = (
                date.fromisoformat(p["slateDate"])
                - date.fromisoformat(rows[-1]["date"])
            ).days
            if p["league"] != "NFL" and gap == 1:
                add("Back-to-back", -0.025)
        except ValueError:
            pass
        total = games[p["gameId"]].get("referenceOdds", {}).get("total_line")
        if p["league"] == "NFL" and total:
            add("Game total", 0.2 * (total / 45 - 1), 0.05)
        if (p.get("injuryStatus") or "").lower() in ("questionable", "doubtful"):
            add("Availability risk", -0.05)
        for name, value in context_inputs.effects(p, context).items():
            add(name, value, 0.06)
        p["factors"] = effects
        p["historyCount"] = p.get("historyCount", len(rows))
        p["projected"] = round(
            min(1.35 * base, max(0.65 * base, sum(effects.values()))), 2
        )
        p["sample"] = len(rows)
        p["coverage"] = (
            "Limited"
            if len(rows) < 8 or len(effects) < 3
            else "Moderate"
            if len(effects) < 5
            else "Broad"
        )
        p["line"] = p["modelLine"]
        p["probability"], p["pushProbability"] = probability(
            p["projected"], p["std"], p["line"]
        )
        prob = p["probability"]
        p["overOdds"] = round(
            -100 * prob / (1 - prob) if prob > 0.5 else 100 * (1 - prob) / prob
        )
        p["underOdds"] = -p["overOdds"] if prob != 0.5 else 100
    payload["props"] = props
    return payload
