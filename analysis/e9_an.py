#!/usr/bin/env python3
"""E9: capacity factor psi(n,k) = TPSmax(n,k) / TPSmax(n,0) with k silent validators.

TPSmax_cap of the valid runs (rep >= 1) of e9_n<n>_k<k> against the fault-free reference of
the same n: the valid E1 runs, for n = 10 pooled with the control e9_n10_k0 (same windows as
E9, run in the same blocks) unless the control differs from E1 (drift).
psi = exp(mean ln TPS_k - mean ln TPS_0); 90 % interval from Welch's t on the logs.
Hypotheses written down before the runs (EXPERIMENT_PROTOCOL.md 11.2):
  H1  psi = 1                       (CPU-bound; the block after a round change takes the backlog)
  H2  psi = (n-k) P / C_n           (throughput follows the block rate; the protocol's former
                                     H3, 1 - k tau_r / C_n, is the same number because
                                     C_n = (n-k) P + k tau_r, so it is not a separate hypothesis)
with C_n = (n-2k) P + k (P + tau_r) for isolated faults. The measured psi is reported with its
position between the two, (psi - H2) / (1 - H2).
How the search ended is reported per cell from the first step that failed the capacity rule:
  lost       share of the transactions sent in its window that were never included (after the
             drain); reported as a number, no threshold;
  stalled    the p95 latency of the second half of the window is not finite, i.e. more than 5 %
             of the transactions sent in that half were never included (block production
             stopped or fell far behind: seen in the pilots at k = 1 and k = 3);
  by_margin  the step kept the committed ratio and every transaction was included in time for a
             finite p95, and it failed only because the p95 of the second half exceeded that of
             the first by more than the stationarity slack. Half-window p95 differs by up to
             4 s between halves of passing steps in the pilots, so such a fail can be noise.
These are descriptive, not validity gates. Note: `committed_tps` of a step is
tx / (last - first block timestamp in the window) (metrics/ledger_counter.py), so the
committed ratio of a failing step does not show a stall at the end of its window.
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
# 25.12.2026: reps 5-7 of the n=4 silent cell passed the gates, but their windows
# overlapped another run of the same cell. They stay in the archive and out of psi.
OVERLAP_EXCLUDE = {("e9_n4_k1", 5), ("e9_n4_k1", 6), ("e9_n4_k1", 7)}


def counted(r):
    return (r.get("valid") and r.get("rep", 1) >= 1
            and (r.get("config"), r.get("rep")) not in OVERLAP_EXCLUDE)

# two-sided 90 % quantiles of Student's t (df 1..30); beyond: normal
T90 = [6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812, 1.796, 1.782,
       1.771, 1.761, 1.753, 1.746, 1.740, 1.734, 1.729, 1.725, 1.721, 1.717, 1.714, 1.711,
       1.708, 1.706, 1.703, 1.701, 1.699, 1.697]


def t90(df):
    return T90[min(max(int(df), 1), 30) - 1] if df < 31 else 1.645


def caps(recs, cfg):
    return [r["summary"]["tpsmax_cap"] for r in recs
            if r["config"] == cfg and counted(r)
            and (r.get("summary") or {}).get("tpsmax_cap")]


def finite(x):
    return isinstance(x, (int, float)) and math.isfinite(x)


def first_fail(rec):
    """The step that ended the capacity search of one run (see the module docstring), or None."""
    lam = (rec.get("summary") or {}).get("first_fail_cap_lambda")
    steps = [s for s in rec.get("steps") or [] if s.get("lambda") == lam and not s.get("pass_cap")]
    if lam is None or not steps:
        return None
    s = max(steps, key=lambda x: x["window"][1] - x["window"][0])      # the fine step if both
    lost = s.get("not_included", 0) / s["sent"] if s.get("sent") else 0.0
    a, b = s.get("latency_p95_first_half_s"), s.get("latency_p95_second_half_s")
    stalled = not finite(b)
    by_margin = (not stalled and bool(s.get("committed_ok")) and not s.get("stationary")
                 and s.get("fail_reason_cap") == "capacity")
    return {"lambda": lam, "lost": lost, "stalled": stalled, "by_margin": by_margin,
            "p95_second_minus_first_s": (b - a) if finite(a) and finite(b) else None,
            "blocks": s.get("blocks"), "committed_ratio": s.get("committed_ratio")}


def fails(recs, cfg):
    out = [first_fail(r) for r in recs
           if r["config"] == cfg and counted(r)]
    return [x for x in out if x]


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
        fl = fails(recs, f"e9_n{n}_k{k}")
        res["cells"][f"{n},{k}"] = {"tps": cur, "ref": ref, "ratio": r, "hyp": h, "first_fail": fl}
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
        m[key + "Pos"] = f"{(r['psi'] - h['H2']) / (1 - h['H2']):.2f}"
        if fl:
            m[key + "Stalled"] = f"{sum(x['stalled'] for x in fl)}/{len(fl)}"
            m[key + "Margin"] = f"{sum(x['by_margin'] for x in fl)}/{len(fl)}"
            m[key + "Lost"] = f"{100 * statistics.median(x['lost'] for x in fl):.0f}\\,\\%"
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
