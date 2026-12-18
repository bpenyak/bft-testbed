#!/usr/bin/env python3
"""Adaptive controller vs static QBFT on data that already exist (no new runs).

Static arm:   e5_silent_k1  - silent validator (rank 9) from t_f = 150 s, lambda = 0.5 TPSmax,
              n = 10, no controller.
Adaptive arm: e7_fault_ramp - the same silent validator from t_f = 240 s at the same lambda,
              controller of Section 6 (PROTECT replaces it by a standby validator).
Reference:    e7_baseline   - no fault.
All three: one Poisson stream at 0.5 TPSmax_cap(10) (matrix.yaml / make_configs.py).

For every run the transactions are binned by the commit time (block timestamp) in 10 s steps;
a step is `healthy` if the p95 inclusion latency of the transactions committed in the last 30 s
is <= 5 s (the rule of the pass criterion). Per run: p95 over [t_f + 90 s, t_f + 360 s]
(adaptive arm: before the second fault), share of healthy steps in the same window, and the time
from t_f until the first healthy step that stays healthy for 60 s (None: never).
Output data/processed/static_vs_adaptive.json and \\resSA* macros of numbers.tex.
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


def tx_latencies(gen, blocks):
    df = pd.read_csv(os.path.join(gen, "submissions.csv.gz"), usecols=["t_send", "ok", "block"])
    df = df[(df.ok == 1) & df.block.notna()]
    ts = {b["number"]: b["timestamp"] for b in blocks}
    df = df.assign(bt=df.block.map(ts)).dropna(subset=["bt"])
    bt = df.bt.to_numpy(float)
    lat = (df.bt - df.t_send).clip(lower=0).to_numpy(float)
    o = np.argsort(bt)
    return bt[o], lat[o]


def analyse(run_dir, t_ref_from_fault=True):
    gen = generator_dir(run_dir)
    blocks = _jlines(os.path.join(gen, "blocks.jsonl"))
    faults = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        faults += _jlines(os.path.join(d, "faults.jsonl"))
    applies = sorted(f["t"] for f in faults if f["event"] == "apply")
    bt, lat = tx_latencies(gen, blocks)
    steps = _jlines(os.path.join(gen, "steps.jsonl"))
    t_end = max(b["timestamp"] for b in blocks)
    if t_ref_from_fault and applies:
        t_f = applies[0]
        t_stop = applies[1] if len(applies) > 1 else t_f + 360
        t_stop = min(t_stop, t_f + 360)
    else:                                    # no fault: a window of the same length after warm-up
        t_f = steps[0]["window"][0] + 240 if steps else bt[0] + 240
        t_stop = t_f + 360

    def p95(t0, t1):
        i, j = np.searchsorted(bt, t0, "right"), np.searchsorted(bt, t1, "right")
        return float(np.percentile(lat[i:j], 95)) if j - i >= 20 else None

    grid = np.arange(t_f, min(t_stop, t_end), 10.0)
    series = [(float(t), p95(t - 30, t)) for t in grid]
    healthy = [(t, v is not None and v <= 5.0) for t, v in series]
    win = [(t, h) for (t, h) in healthy if t >= t_f + 90]
    first = None
    for i, (t, h) in enumerate(healthy):
        if h and all(x for _, x in healthy[i:i + 6]) and len(healthy[i:i + 6]) == 6:
            first = t - t_f
            break
    sent = [e for e in _jlines(os.path.join(gen, "switches.jsonl"))
            if e["event"] == "actuation_effective"] if os.path.exists(
        os.path.join(gen, "switches.jsonl")) else []
    return {"run": os.path.basename(os.path.normpath(run_dir)),
            "p95_window_s": p95(t_f + 90, t_stop),
            "healthy_share": (sum(h for _, h in win) / len(win)) if win else None,
            "t_first_healthy_s": first,
            "actuation_after_onset_s": (sent[0]["t"] - t_f) if sent and applies else None,
            "n_steps": len(win)}


def run_dirs(raw, cfg):
    recs = json.load(open(os.path.join(raw, "results.json")))
    return [os.path.join(raw, cfg, str(r["run_id"])) for r in recs
            if r.get("valid") and r["config"] == cfg and r.get("run_id")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed",
                                                  "static_vs_adaptive.json"))
    a = ap.parse_args()
    arms = {"Static": ("e5_silent_k1", True), "Adaptive": ("e7_fault_ramp", True),
            "Healthy": ("e7_baseline", False)}
    res, m = {}, {}
    for arm, (cfg, from_fault) in arms.items():
        rows = [analyse(d, from_fault) for d in run_dirs(a.raw, cfg)]
        res[arm] = rows
        p = [r["p95_window_s"] for r in rows if r["p95_window_s"] is not None]
        h = [r["healthy_share"] for r in rows if r["healthy_share"] is not None]
        f = [r["t_first_healthy_s"] for r in rows]
        m[f"resSA{arm}Runs"] = str(len(rows))
        m[f"resSA{arm}P"] = f"{statistics.median(p):.1f}" if p else "n/a"
        m[f"resSA{arm}Pmin"] = f"{min(p):.1f}" if p else "n/a"
        m[f"resSA{arm}Pmax"] = f"{max(p):.1f}" if p else "n/a"
        m[f"resSA{arm}Healthy"] = f"{100 * statistics.median(h):.0f}\\,\\%" if h else "n/a"
        ok = [x for x in f if x is not None]
        m[f"resSA{arm}Recovered"] = f"{len(ok)}/{len(f)}"
        m[f"resSA{arm}TFirst"] = f"{statistics.median(ok):.0f}" if ok else "n/a"
        print(arm, cfg, len(rows), "p95", [round(x, 1) for x in p], "healthy",
              [round(x, 2) for x in h], "t_first", f, flush=True)
    json.dump(res, open(a.out, "w"), indent=1)
    update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                   "% --- static vs adaptive (analysis/static_vs_adaptive.py) ---")


if __name__ == "__main__":
    main()
