#!/usr/bin/env python3
"""E7b: static QBFT vs the controller with two override thresholds, on E7 fault_ramp.

Arms (all n = 10, one Poisson stream at 0.5 TPSmax_cap, silent validator rank 9 from t_1 = 240 s
and rank 8 from t_2 = t_1 + 360 s, both until t_1 + 720 s):
  Static   e7b_static_fault_ramp   controller in shadow mode (decisions logged, set unchanged)
  Tau14    e7_fault_ramp           rule (3), tau = 0.14 (one flag of ten = B 0.1 does not fire)
  Tau09    e7b_tau09_fault_ramp    rule (3), tau = 0.09 (one flag fires PROTECT)
Healthy reference: e7_baseline (tau = 0.14) and e7b_tau09_baseline (tau = 0.09), no faults.

Per run and phase (k1 = [t_1 + 90, t_2], k2 = [t_2 + 90, t_2 + 330]; 90 s = window of the
detector plus the actuation latency):
  p95        p95 inclusion latency (block timestamp - t_send) of the transactions committed in it
  healthy    share of 10 s steps whose p95 over the last 30 s is <= 5 s (the pass rule)
  t_healthy  seconds from the phase onset to the first step that stays healthy for 60 s (None: never)
  ratio      committed / offered transactions in the phase window
Healthy runs: PROTECT switches per hour and p95 of the whole run.
Output: data/processed/static_vs_adaptive.json and \\resSA* macros of numbers.tex.
"""
import argparse
import glob
import json
import os
import statistics
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines  # noqa: E402
from faults_an import generator_dir  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
ARMS = {"Static": "e7b_static_fault_ramp", "TauFourteen": "e7_fault_ramp",
        "TauNine": "e7b_tau09_fault_ramp"}
HEALTHY = {"TauFourteen": "e7_baseline", "TauNine": "e7b_tau09_baseline"}


def load(run_dir):
    gen = generator_dir(run_dir)
    blocks = _jlines(os.path.join(gen, "blocks.jsonl"))
    df = pd.read_csv(os.path.join(gen, "submissions.csv.gz"), usecols=["t_send", "ok", "block"])
    ts = {b["number"]: b["timestamp"] for b in blocks}
    sent = df.t_send.to_numpy(float)
    df = df[(df.ok == 1) & df.block.notna()]
    df = df.assign(bt=df.block.map(ts)).dropna(subset=["bt"])
    bt = df.bt.to_numpy(float)
    lat = (df.bt - df.t_send).clip(lower=0).to_numpy(float)
    o = np.argsort(bt)
    faults = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        faults += _jlines(os.path.join(d, "faults.jsonl"))
    sw = _jlines(os.path.join(gen, "switches.jsonl")) if os.path.exists(
        os.path.join(gen, "switches.jsonl")) else []
    return {"bt": bt[o], "lat": lat[o], "sent": np.sort(sent), "sw": sw,
            "applies": sorted(f["t"] for f in faults if f["event"] == "apply"),
            "blocks": blocks}


def p95(R, t0, t1, minimum=20):
    i, j = np.searchsorted(R["bt"], t0, "right"), np.searchsorted(R["bt"], t1, "right")
    return float(np.percentile(R["lat"][i:j], 95)) if j - i >= minimum else None


def phase(R, t_on, t0, t1):
    steps = [(t, p95(R, t - 30, t)) for t in np.arange(t0, t1, 10.0)]
    ok = [(t, v is not None and v <= 5.0) for t, v in steps]
    first = None
    for i, (t, h) in enumerate(ok):
        if len(ok[i:i + 6]) == 6 and all(x for _, x in ok[i:i + 6]):
            first = t - t_on
            break
    i, j = np.searchsorted(R["bt"], t0, "right"), np.searchsorted(R["bt"], t1, "right")
    s0, s1 = np.searchsorted(R["sent"], t0, "left"), np.searchsorted(R["sent"], t1, "right")
    return {"p95": p95(R, t0, t1),
            "healthy": sum(h for _, h in ok) / len(ok) if ok else None,
            "t_healthy": first,
            "ratio": (j - i) / (s1 - s0) if s1 > s0 else None}


def fault_run(d):
    R = load(d)
    t1 = R["applies"][0]
    t2 = R["applies"][1] if len(R["applies"]) > 1 else t1 + 360
    eff = [e for e in R["sw"] if e["event"] == "actuation_effective"]
    prot = [e for e in R["sw"] if e["event"] == "switch" and e["to"] == "PROTECT"]
    return {"run": os.path.basename(d), "k1": phase(R, t1, t1 + 90, t2),
            "k2": phase(R, t2, t2 + 90, t2 + 330),
            "first_protect_s": (prot[0]["t"] - t1) if prot else None,
            "first_effective_s": (eff[0]["t"] - t1) if eff else None,
            "n_protect": len(prot)}


def healthy_run(d):
    R = load(d)
    t0, t1 = R["bt"][0] + 120, R["bt"][-1]
    hours = (t1 - t0) / 3600
    prot = [e for e in R["sw"] if e["event"] == "switch" and e["to"] == "PROTECT"
            and e["t"] > t0]
    return {"run": os.path.basename(d), "p95": p95(R, t0, t1), "hours": hours,
            "n_protect": len(prot)}


def run_dirs(raw, cfg):
    recs = json.load(open(os.path.join(raw, "results.json")))
    # rep 0 = pilots and test runs: stored, never counted (EXPERIMENT_PROTOCOL.md)
    return [os.path.join(raw, cfg, str(r["run_id"])) for r in recs
            if r.get("valid") and r.get("rep", 1) >= 1 and r["config"] == cfg and r.get("run_id")
            and os.path.isdir(os.path.join(raw, cfg, str(r["run_id"])))]


def med(v, fmt="{:.1f}"):
    v = [x for x in v if x is not None]
    return fmt.format(statistics.median(v)) if v else "n/a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed",
                                                  "static_vs_adaptive.json"))
    a = ap.parse_args()
    res, m = {"fault_ramp": {}, "healthy": {}}, {}
    for arm, cfg in ARMS.items():
        rows = []
        for d in run_dirs(a.raw, cfg):
            try:
                rows.append(fault_run(d))
            except Exception as exc:
                print("skip", d, repr(exc))
        res["fault_ramp"][arm] = rows
        m[f"resSA{arm}Runs"] = str(len(rows))
        for ph in ("k1", "k2"):
            P = {"k1": "KOne", "k2": "KTwo"}[ph]
            col = lambda key: [r[ph][key] for r in rows]          # noqa: E731
            m[f"resSA{arm}{P}P"] = med(col("p95"))
            m[f"resSA{arm}{P}Healthy"] = (med([100 * x if x is not None else None
                                               for x in col("healthy")], "{:.0f}") + "\\,\\%")
            ok = [x for x in col("t_healthy") if x is not None]
            m[f"resSA{arm}{P}Recovered"] = f"{len(ok)}/{len(rows)}"
            m[f"resSA{arm}{P}THealthy"] = med(col("t_healthy"), "{:.0f}")
            m[f"resSA{arm}{P}Ratio"] = med([100 * x if x is not None else None
                                            for x in col("ratio")], "{:.1f}") + "\\,\\%"
        m[f"resSA{arm}FirstProtect"] = med([r["first_protect_s"] for r in rows], "{:.0f}")
        m[f"resSA{arm}FirstEffective"] = med([r["first_effective_s"] for r in rows], "{:.0f}")
        print(arm, cfg, len(rows), {k: v for k, v in m.items() if k.startswith(f"resSA{arm}")},
              flush=True)
    for arm, cfg in HEALTHY.items():
        rows = []
        for d in run_dirs(a.raw, cfg):
            try:
                rows.append(healthy_run(d))
            except Exception as exc:
                print("skip", d, repr(exc))
        res["healthy"][arm] = rows
        hours = sum(r["hours"] for r in rows)
        m[f"resSA{arm}HealthyRuns"] = str(len(rows))
        m[f"resSA{arm}HealthyHours"] = f"{hours:.1f}"
        m[f"resSA{arm}HealthyProtect"] = str(sum(r["n_protect"] for r in rows))
        m[f"resSA{arm}HealthyP"] = med([r["p95"] for r in rows])
        print("healthy", arm, cfg, len(rows), m[f"resSA{arm}HealthyProtect"], flush=True)
    json.dump(res, open(a.out, "w"), indent=1)
    update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                   "% --- E7b static vs adaptive (analysis/static_vs_adaptive.py) ---")


if __name__ == "__main__":
    main()
