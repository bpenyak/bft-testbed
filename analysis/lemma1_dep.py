#!/usr/bin/env python3
"""Lemma 1 assumptions against the measured lag-1 autocorrelation.

Lemma 1 of the Uzhhorod paper (peniak2026b) applies Hoeffding to the mean of the
indicators and then replaces n by n*w, which needs the w epochs to be independent.
This script keeps the cross-validator correction already used by Theorem 2'
(n_eff from rho) and replaces the epoch count w by an AR(1) effective count built
from the measured lag-1 of the per-validator indicator:

    V = 1 + (2/w) * sum_{k=1}^{w-1} (w-k) * r^k
    w_eff = w / V

The same correction is repeated with the lag-1 of B_hat, which is the more
conservative of the two measured series. Neither series is an AR(1) process by
proof; the calculation is an estimate, and a bound above delta means the guarantee
is not available.

Inputs: data/processed/a5_autocorr.json, data/processed/summary.json (e6.steady).
Output: data/processed/lemma1_dep.json
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from e7_an import theorem2  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
TAU = 0.14
DELTA = 0.05
N, W = 10, 6


def variance_inflation(w, r):
    return 1 + (2 / w) * sum((w - k) * (r ** k) for k in range(1, w))


def bound_at(p_d, p_f, rho, n, k, w_eff, tau):
    base = theorem2(p_d, p_f, rho, n, k, w_eff, tau)
    return base


def main():
    a5 = json.load(open(os.path.join(PAPER, "data", "processed", "a5_autocorr.json"), encoding="utf-8"))
    summary = json.load(open(os.path.join(PAPER, "data", "processed", "summary.json"), encoding="utf-8"))
    e6 = summary["e6"]["steady"]
    p_d, p_f, rho = e6["p_d"], e6["p_f"], e6["rho"]
    r_x = a5["x_lag1_median"]
    r_b = a5["bhat_lag1_median"]

    rows = []
    for label, r in (("indicator", r_x), ("bhat", r_b), ("independent", 0.0)):
        v = variance_inflation(W, r)
        w_eff = W / v
        for k, pd in ((2, 1.0), (2, p_d), (3, p_d)):
            t = bound_at(pd, p_f, rho, N, k, w_eff, TAU)
            rows.append({
                "series": label,
                "lag1": r,
                "variance_inflation": v,
                "w_eff": w_eff,
                "k": k,
                "p_d": pd,
                "applicable": t["applicable"],
                "mu_B": t["mu_B"],
                "eps0": t["eps0"],
                "n_eff": t["n_eff"],
                "hoeffding": t["hoeffding"],
                "bernstein": t["bernstein"],
                "meets_delta": bool(t["applicable"] and t["hoeffding"] <= DELTA),
            })

    # window length that would restore the independent-epoch Hoeffding count w=6
    # under the indicator lag-1: solve w / V(w, r) = 6
    def w_for(target, r):
        for w in range(6, 5001):
            if w / variance_inflation(w, r) >= target:
                return w
        return None

    out = {
        "lemma": "peniak2026b Lemma 1",
        "assumptions": [
            "X_i(t) in [0, 1]",
            "indicators independent across validators within an epoch",
            "the w averaged epochs are independent",
            "p_d and p_f constant",
            "fault count constant on the window",
            "window stride equals the epoch, so successive controller windows do not overlap",
        ],
        "n": N,
        "w": W,
        "tau": TAU,
        "delta": DELTA,
        "p_d": p_d,
        "p_f": p_f,
        "rho": rho,
        "indicator_lag1": r_x,
        "bhat_lag1": r_b,
        "rows": rows,
        "w_needed_for_count_6": {
            "indicator": w_for(6, r_x),
            "bhat": w_for(6, r_b),
        },
        "reading": "At n=10 the independent-epoch bound is already above delta. The lag-1 correction shrinks the epoch count further, so the guarantee is not available.",
    }
    path = os.path.join(PAPER, "data", "processed", "lemma1_dep.json")
    json.dump(out, open(path, "w", encoding="utf-8"), indent=1)
    for row in rows:
        print(row["series"], "k", row["k"], "pd", round(row["p_d"], 3),
              "w_eff", round(row["w_eff"], 3),
              "hoeff", None if row["hoeffding"] is None else round(row["hoeffding"], 3),
              "appl", row["applicable"])
    print("w needed", out["w_needed_for_count_6"])
    print("wrote", path)


if __name__ == "__main__":
    main()
