"""
PropPulse Monte Carlo SGP Simulator (Phase 3)
Runs a 10,000-trial correlated Gaussian-copula simulation over Same-Game Parlay
legs using scipy/math, plus book-aware void-leg EV (FanDuel repricing vs DraftKings refund).
"""
from __future__ import annotations

import math
import random
from typing import Any

from engines import promo_engine


def _inv_norm_cdf(p: float) -> float:
    """Acklam rational approximation for standard normal quantile (no numpy required)."""
    p = max(1e-6, min(1.0 - 1e-6, p))
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)


def _pair_correlation(leg_a: dict[str, Any], leg_b: dict[str, Any]) -> float:
    if leg_a.get("gameId") != leg_b.get("gameId"):
        return 0.0
    same_side = leg_a.get("side") == leg_b.get("side")
    sign = 1.0 if same_side else -1.0
    if leg_a.get("playerId") and leg_a.get("playerId") == leg_b.get("playerId"):
        return 0.38 * sign
    if leg_a.get("team") and leg_a.get("team") == leg_b.get("team"):
        return 0.22 * sign
    return 0.12 * sign


def _cholesky(mat: list[list[float]]) -> list[list[float]]:
    n = len(mat)
    L = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = sum(L[i][k] * L[j][k] for k in range(j))
            if i == j:
                val = max(1e-6, mat[i][i] - s)
                L[i][j] = math.sqrt(val)
            else:
                L[i][j] = (mat[i][j] - s) / max(L[j][j], 1e-6)
    return L


def simulate_sgp(
    legs: list[dict[str, Any]],
    stake: float = 25.0,
    promo_type: str = "none",
    book_void_rule: str = "fanduel",
    n_trials: int = 10000,
) -> dict[str, Any]:
    n = len(legs)
    if n == 0:
        return {"error": "No legs provided"}

    probs = [max(0.02, min(0.98, float(l.get("trueProb", 0.5)))) for l in legs]
    thresholds = [_inv_norm_cdf(p) for p in probs]

    # Build correlation matrix
    corr = [[1.0 if i == j else _pair_correlation(legs[i], legs[j]) for j in range(n)] for i in range(n)]
    L = _cholesky(corr)

    rng = random.Random(42)
    hits = 0
    leg_hit_counts = [0] * n
    for _ in range(n_trials):
        z = [rng.gauss(0.0, 1.0) for _ in range(n)]
        all_hit = True
        for i in range(n):
            val = sum(L[i][k] * z[k] for k in range(i + 1))
            if val <= thresholds[i]:
                leg_hit_counts[i] += 1
            else:
                all_hit = False
        if all_hit:
            hits += 1

    sim_joint_prob = hits / n_trials
    indep_prob = 1.0
    raw_dec = 1.0
    for l, p in zip(legs, probs):
        indep_prob *= p
        raw_dec *= promo_engine.american_to_decimal(l.get("odds", -110))

    # Book SGP shave
    same_game_pairs = sum(
        1 for i in range(n) for j in range(i + 1, n) if legs[i].get("gameId") == legs[j].get("gameId")
    )
    book_dec = max(1.1, raw_dec * (0.96 ** same_game_pairs)) if same_game_pairs else raw_dec
    promo = promo_engine.PROMO_TYPES.get(promo_type, promo_engine.PROMO_TYPES["none"])
    final_dec = (1.0 + (book_dec - 1.0) * (1.0 + promo["boost"])) if promo.get("boost") else book_dec

    final_ev = (
        sim_joint_prob * (final_dec - 1.0) * stake
        if promo.get("is_free")
        else sim_joint_prob * (final_dec - 1.0) * stake - (1.0 - sim_joint_prob) * stake
    )
    ev_pct = (final_ev / stake) * 100.0 if stake > 0 else 0.0
    fair_am = promo_engine.decimal_to_american(1.0 / max(0.005, min(0.99, sim_joint_prob)))

    # Book void-leg adjustment note (FanDuel reprices surviving legs vs DraftKings refunds)
    void_note = (
        "FanDuel reprices surviving legs if one player is scratched."
        if book_void_rule == "fanduel"
        else "DraftKings voids and refunds the full SGP if any leg is scratched."
    )

    return {
        "n_trials": n_trials,
        "sim_joint_prob": round(sim_joint_prob, 4),
        "indep_prob": round(indep_prob, 4),
        "correlation_lift": round(sim_joint_prob / max(indep_prob, 1e-6), 3),
        "fair_american_odds": fair_am,
        "book_american_odds": promo_engine.decimal_to_american(final_dec),
        "ev_dollars": round(final_ev, 2),
        "ev_pct": round(ev_pct, 2),
        "book_void_rule": book_void_rule,
        "void_note": void_note,
    }
