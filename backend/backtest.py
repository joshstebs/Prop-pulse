"""Read-only replay of a fixed factor change against untouched future dates."""

import argparse
import json
import sqlite3
from datetime import date
from statistics import mean

from db import DEFAULT_DB_PATH


def replay(records, version, cutoff, factor, multiplier):
    groups = {}
    for p, actual in records:
        if p["version"] != version or actual is None:
            continue
        key = (p["league"], p["statLabel"])
        group = groups.setdefault(key, {"before": [], "holdout": []})
        base = p["factors"]["History"]
        effect = sum(
            v * (multiplier if k == factor else 1)
            for k, v in p["factors"].items()
            if k != "History"
        )
        candidate = round(min(1.35 * base, max(0.65 * base, base + effect)), 2)
        split = "holdout" if date.fromisoformat(p["slateDate"]) >= cutoff else "before"
        group[split].append(
            (
                abs(actual - p["projected"]),
                abs(actual - candidate),
                factor in p["factors"],
            )
        )
    for key, group in groups.items():
        for split, rows in group.items():
            if rows:
                original, candidate, affected = zip(*rows)
                yield {
                    "league": key[0],
                    "market": key[1],
                    "period": split,
                    "n": len(rows),
                    "affected": sum(affected),
                    "currentMAE": mean(original),
                    "candidateMAE": mean(candidate),
                }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("cutoff", type=date.fromisoformat)
    parser.add_argument("factor")
    parser.add_argument("multiplier", type=float)
    args = parser.parse_args()
    if args.factor == "History" or not 0 <= args.multiplier <= 2:
        parser.error("Choose an adjustment and multiplier from zero to two")
    with sqlite3.connect(
        DEFAULT_DB_PATH.resolve().as_uri() + "?mode=ro", uri=True
    ) as c:
        rows = c.execute("SELECT body,actual FROM forecasts WHERE actual IS NOT NULL")
        print(
            json.dumps(
                list(replay(((json.loads(p), y) for p, y in rows), **vars(args))),
                indent=2,
            )
        )
