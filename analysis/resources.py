#!/usr/bin/env python3
"""E2: per-transaction and per-block resources of the validators (resources.csv) in the
fine E1 steps, and the cost polynomial T(n) = c0 + c1 n + c2 n^2 per resource.

Per step window and validator: CPU seconds of Besu, P2P bytes and packets sent (wg0).
At capacity (last fine step that passed the cap rule) the per-transaction cost of the
busiest validator is T_r(n); NNLS (relative residuals) gives c_j >= 0 and the M10 ratio
c2 n_r n_t / c0 (the d = 1 bound holds iff it is <= 1).
Usage: resources.py <run dir> ...  -> JSON
"""
import csv
import glob
import json
import os
import sys

import numpy as np
from scipy import optimize

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines  # noqa: E402
from faults_an import generator_dir  # noqa: E402

FIELDS = {"cpu_s": None, "p2p_out_bytes": "p2p_out_bytes", "p2p_out_pkts": "p2p_out_pkts",
          "p2p_in_bytes": "p2p_in_bytes"}


def read_res(path):
    with open(path) as f:
        return [{k: float(v) for k, v in r.items()} for r in csv.DictReader(f)]


def delta(rows, t0, t1, key):
    a = [r for r in rows if r["t"] <= t0]
    b = [r for r in rows if r["t"] <= t1]
    if not a or not b:
        return None
    if key == "cpu_s":
        return (b[-1]["besu_cpu_ticks"] - a[-1]["besu_cpu_ticks"]) / b[-1]["clk_tck"]
    return b[-1][key] - a[-1][key]


def run_steps(run_dir):
    gen = generator_dir(run_dir)
    cfg = json.load(open(os.path.join(gen, "config.json")))
    steps = [s for s in _jlines(os.path.join(gen, "steps.jsonl")) if s.get("phase", "fixed") in ("fine", "fixed")]
    vals = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        rp, rl = os.path.join(d, "rank"), os.path.join(d, "role")
        if os.path.exists(rl) and open(rl).read().strip() == "validator":
            vals.append((int(open(rp).read()), read_res(os.path.join(d, "resources.csv"))))
    out = []
    for s in steps:
        t0, t1 = s["window"]
        tx = (s["committed_tps"] or 0) * (t1 - t0)
        if tx <= 0:
            continue
        per = {}
        for key in FIELDS:
            v = [delta(rows, t0, t1, key) for _, rows in vals]
            v = [x for x in v if x is not None]
            if v:
                per[key] = {"max_per_tx": max(v) / tx, "mean_per_tx": float(np.mean(v)) / tx,
                            "max_per_block": max(v) / s["blocks"],
                            "max_util": (max(v) / (t1 - t0) / 4.0) if key == "cpu_s" else None}
        out.append({"lambda": s["lambda"], "pass_cap": s["pass_cap"],
                    "committed_tps": s["committed_tps"], "blocks": s["blocks"],
                    "tx_per_block": tx / s["blocks"], **per})
    return cfg["n"], out


def at_capacity(steps):
    ok = [s for s in steps if s["pass_cap"]]
    return ok[-1] if ok else None


def fit_cost(n, y):
    """NNLS of y = c0 + c1 n + c2 n^2 with relative residuals."""
    n, y = np.asarray(n, float), np.asarray(y, float)
    A = np.column_stack([n ** j / y for j in range(3)])
    c, _ = optimize.nnls(A, np.ones_like(y))
    return c


def summary(run_dirs, n_r=10, n_t=60):
    per_n = {}
    for d in run_dirs:
        try:
            n, steps = run_steps(d)
        except (OSError, KeyError, ValueError):
            continue
        cap = at_capacity(steps)
        if cap:
            per_n.setdefault(n, []).append(cap)
    res = {"per_n": {}, "fits": {}}
    ns = sorted(per_n)
    for key in FIELDS:
        y = []
        for n in ns:
            v = [c[key]["max_per_tx"] for c in per_n[n] if key in c]
            y.append(float(np.mean(v)) if v else None)
        if None in y or len(ns) < 3:
            continue
        c = fit_cost(ns, y)
        tn = c[0] + c[1] * n_r + c[2] * n_r ** 2
        res["fits"][key] = {"n": ns, "per_tx": y, "c": c.tolist(),
                            "cond_ratio": (c[2] * n_r * n_t / c[0]) if c[0] > 0 else float("inf"),
                            "quad_share_nr": c[2] * n_r ** 2 / tn if tn else None}
    for n in ns:
        res["per_n"][n] = {
            "runs": len(per_n[n]),
            "cpu_util_max": float(np.mean([c["cpu_s"]["max_util"] for c in per_n[n]
                                           if "cpu_s" in c])),
            "pkts_per_block": float(np.mean([c["p2p_out_pkts"]["max_per_block"] for c in per_n[n]
                                             if "p2p_out_pkts" in c])),
            "bytes_per_block": float(np.mean([c["p2p_out_bytes"]["max_per_block"]
                                              for c in per_n[n] if "p2p_out_bytes" in c]))}
    return res


if __name__ == "__main__":
    print(json.dumps(summary(sys.argv[1:]), indent=1))
