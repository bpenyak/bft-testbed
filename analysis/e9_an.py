#!/usr/bin/env python3
"""E9: capacity factor psi(n,k) = TPSmax(n,k) / TPSmax(n,0) with k silent validators.

TPSmax_cap of the valid runs (rep >= 1) of e9_n<n>_k<k> against the fault-free reference of
the same n: the valid E1 runs, for n = 10 pooled with the control e9_n10_k0 (same windows as
E9, run in the same blocks) unless the control differs from E1 (drift).
psi = exp(mean ln TPS_k - mean ln TPS_0); 90 % interval from Welch's t on the logs.
Hypotheses written down before the runs (EXPERIMENT_PROTOCOL.md 11.2):
  H1  psi = 1                       (CPU-bound; the block after a round change takes the backlog)
  H2  psi = (n-k) P / C_n           (throughput follows the block rate)
  H3  psi = 1 - k tau_r / C_n       (the pipeline idles during the round timeout)
with C_n = (n-2k) P + k (P + tau_r) for isolated faults.
Output: data/processed/e9.json and \\resPsi* macros of numbers.tex.
"""
import argparse
import json
import math
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
WORD = {1: "One", 2: "Two", 3: "Three", 4: "Four", 6: "Six", 10: "Ten"}
CELLS = [(10, 1), (10, 2), (10, 3), (6, 1), (4, 1)]
P, RT = 2.0, 10.0

# two-sided 90 % quantiles of Student's t (df 1..30); beyond: normal
T90 = [6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812, 1.796, 1.782,
       1.771, 1.761, 1.753, 1.746, 1.740, 1.734, 1.729, 1.725, 1.721, 1.717, 1.714, 1.711,
       1.708, 1.706, 1.703, 1.701, 1.699, 1.697]


def t90(df):
    return T90[min(max(int(df), 1), 30) - 1] if df < 31 else 1.645


def caps(recs, cfg):
    return [r["summary"]["tpsmax_cap"] for r in recs
            if r["config"] == cfg and r.get("valid") and r.get("rep", 1) >= 1
            and (r.get("summary") or {}).get("tpsmax_cap")]


def ratio(a, b):
    """exp(mean ln a - mean ln b) with a 90 % Welch interval; None if a sample is too small."""
    if len(a) < 2 or len(b) < 2:
        return None
    la, lb = [math.log(x) for x in a], [math.log(x) for x in b]
    va, vb = statistics.variance(la) / len(la), statistics.variance(lb) / len(lb)
    d, se = statistics.mean(la) - statistics.mean(lb), math.sqrt(va + vb)
    df = (va + vb) ** 2 / (va ** 2 / (len(la) - 1) + vb ** 2 / (len(lb) - 1)) if se else 1
    h = t90(df) * se
    return {"psi": math.exp(d), "lo": math.exp(d - h), "hi": math.exp(d + h),
            "runs": len(a), "ref_runs": len(b)}


def hypotheses(n, k):
    c = (n - 2 * k) * P + k * (P + RT)
    return {"H1": 1.0, "H2": (n - k) * P / c}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "e9.json"))
    ap.add_argument("--no-numbers", action="store_true")
    a = ap.parse_args()
    recs = json.load(open(os.path.join(a.raw, "results.json")))
    res, m = {"cells": {}}, {}
    ctrl, e1ten = caps(recs, "e9_n10_k0"), caps(recs, "e1_n10")
    drift = ratio(ctrl, e1ten)
    res["drift"] = drift
    pooled = not drift or drift["lo"] <= 1 <= drift["hi"]
    if drift:
        m["resPsiDrift"] = f"{drift['psi']:.2f}"
        m["resPsiDriftCI"] = f"[{drift['lo']:.2f}, {drift['hi']:.2f}]"
        m["resPsiCtrlRuns"] = str(len(ctrl))
    print("control vs E1:", drift, "-> reference:", "E1 + control" if pooled else "control only")
    for n, k in CELLS:
        ref = caps(recs, f"e1_n{n}")
        if n == 10:
            ref = ref + ctrl if pooled else ctrl
        cur = caps(recs, f"e9_n{n}_k{k}")
        r = ratio(cur, ref)
        h = hypotheses(n, k)
        res["cells"][f"{n},{k}"] = {"tps": cur, "ref": ref, "ratio": r, "hyp": h}
        key = f"resPsiN{WORD[n]}K{WORD[k]}"
        print(n, k, "runs", len(cur), [round(x) for x in cur], "ratio", r,
              {x: round(v, 2) for x, v in h.items()})
        if not r:
            continue
        m[key] = f"{r['psi']:.2f}"
        m[key + "CI"] = f"[{r['lo']:.2f}, {r['hi']:.2f}]"
        m[key + "Runs"] = str(r["runs"])
        m[key + "TPS"] = f"{math.exp(statistics.mean(math.log(x) for x in cur)):,.0f}".replace(
            ",", "\\,")
        m[key + "Phi"] = f"{h['H2']:.2f}"
        m[key + "Idle"] = f"{h['H3']:.2f}"
        # which hypotheses the interval excludes
        m[key + "Excl"] = ", ".join(x for x, v in h.items() if not r["lo"] <= v <= r["hi"]) or "none"
    json.dump(res, open(a.out, "w"), indent=1)
    if m and not a.no_numbers:
        update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                       "% --- E9 capacity under faults (analysis/e9_an.py) ---")
    for k_, v_ in m.items():
        print(k_, v_)


if __name__ == "__main__":
    main()
