#!/usr/bin/env python3
"""E10: the controller (tau = 0.09, contract actuation) against an adaptive adversary.

Scenarios (all n = 10, s = 3 standby, lambda = 0.5 TPSmax):
  Flap20/60/120   one validator alternates silent / healthy with the given period
  Exhaust         four successive silent validators, 180 s apart (pool of three)
  Adjacent        two silent validators in adjacent positions of the proposer order
  AdjacentStatic  the same with the controller in shadow mode (static set)
Static references from the earlier campaign: e5_flap20_k1 (flapping, static set).

Per run, over the scenario [first fault applied, last fault reverted]:
  R          share of 10 s steps whose p95 inclusion latency over the last 30 s is <= 5 s
             (Definition 2 of the paper; same computation as unified.resilience)
  N_sw       mode switches of the controller; N_act: validator-set changes in effect
  pool       largest number of standby validators in the set; set_min: smallest set size
  p95        p95 inclusion latency over the scenario
  ratio      committed / offered transactions over the scenario
Output: data/processed/e10.json and \\resAdv* macros of numbers.tex.
"""
import argparse
import glob
import json
import os
import statistics
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines  # noqa: E402
from faults_an import generator_dir  # noqa: E402
from static_vs_adaptive import load, p95, run_dirs  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
ARMS = {"FlapTwenty": "e10_flap20", "FlapSixty": "e10_flap60", "FlapLong": "e10_flap120",
        "Exhaust": "e10_exhaust", "Adjacent": "e10_adjacent",
        "AdjacentStatic": "e10_adjacent_static", "FlapTwentyStatic": "e5_flap20_k1"}
L_REQ = 5.0


def scenario(run_dir):
    """(t_start, t_end) of the fault scenario from the applied faults and the config."""
    gen = generator_dir(run_dir)
    cfg = json.load(open(os.path.join(gen, "config.json")))
    ev = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        ev += _jlines(os.path.join(d, "faults.jsonl"))
    ap_ = sorted(e["t"] for e in ev if e["event"] == "apply")
    if not ap_:
        return cfg, None, None
    t0 = ap_[0]
    first = min(f["at_s"] for f in cfg["faults"])
    last = max(f["at_s"] + f.get("duration_s", 0) for f in cfg["faults"])
    return cfg, t0, t0 + (last - first)


def analyse(run_dir):
    cfg, t0, t1 = scenario(run_dir)
    if t0 is None:
        return None
    R = load(run_dir)
    n = cfg["n"]
    steps = [p95(R, t - 30, t) for t in np.arange(t0 + 10, t1 + 1e-6, 10.0)]
    ok = [v is not None and v <= L_REQ for v in steps]
    gen = generator_dir(run_dir)
    nodes = json.load(open(os.path.join(gen, "nodes.json")))
    rank_of = {x["address"].lower(): x["rank"] for x in nodes}
    vs_path = os.path.join(gen, "valsets.jsonl")
    vs = _jlines(vs_path) if os.path.exists(vs_path) else []
    sets = [[rank_of.get(a.lower(), -1) for a in v["validators"]] for v in vs]
    sw = [e for e in R["sw"] if e["event"] == "switch" and t0 - 5 <= e["t"] <= t1 + 120]
    eff = [e for e in R["sw"] if e["event"] == "actuation_effective" and t0 - 5 <= e["t"] <= t1 + 120]
    i, j = np.searchsorted(R["bt"], t0, "right"), np.searchsorted(R["bt"], t1, "right")
    s0, s1 = np.searchsorted(R["sent"], t0, "left"), np.searchsorted(R["sent"], t1, "right")
    gaps = np.diff(sorted(b["timestamp"] for b in R["blocks"] if t0 <= b["timestamp"] <= t1 + 60))
    return {"run": os.path.basename(run_dir), "T_s": t1 - t0,
            "R": sum(ok) / len(ok), "p95": p95(R, t0, t1),
            "ratio": (j - i) / (s1 - s0) if s1 > s0 else None,
            "N_sw": len(sw), "N_protect": sum(e["to"] == "PROTECT" for e in sw),
            "N_act": len(eff),
            "pool": max((sum(r >= n for r in s) for s in sets), default=0),
            "set_min": min((len(s) for s in sets), default=n),
            "set_final": sorted(sets[-1]) if sets else None,
            "gap_max_s": float(gaps.max()) if len(gaps) else None,
            "actuation": (cfg.get("adaptive") or {}).get("actuation")}


def med(v, fmt):
    v = [x for x in v if x is not None]
    return fmt.format(statistics.median(v)) if v else "n/a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "e10.json"))
    ap.add_argument("--no-numbers", action="store_true")
    ap.add_argument("--run", help="analyse one run directory and print the result")
    a = ap.parse_args()
    if a.run:
        print(json.dumps(analyse(a.run), indent=1))
        return
    res, m = {}, {}
    for arm, cfg in ARMS.items():
        rows = []
        for d in run_dirs(a.raw, cfg):
            try:
                r = analyse(d)
                if r:
                    rows.append(r)
            except Exception as exc:                        # noqa: BLE001
                print("skip", d, repr(exc))
        res[arm] = rows
        if not rows:
            continue
        key = f"resAdv{arm}"
        pct = lambda v: f"{100 * v:.0f}\\,\\%"                # noqa: E731
        m[key + "Runs"] = str(len(rows))
        m[key + "R"] = pct(statistics.median(r["R"] for r in rows))
        m[key + "RMin"] = pct(min(r["R"] for r in rows))
        m[key + "P"] = med([r["p95"] for r in rows], "{:.1f}")
        m[key + "Nsw"] = med([r["N_sw"] for r in rows], "{:.0f}")
        m[key + "NswMax"] = str(max(r["N_sw"] for r in rows))
        m[key + "Nact"] = med([r["N_act"] for r in rows], "{:.0f}")
        m[key + "Pool"] = str(max(r["pool"] for r in rows))
        m[key + "SetMin"] = str(min(r["set_min"] for r in rows))
        m[key + "Ratio"] = med([100 * r["ratio"] for r in rows if r["ratio"]], "{:.1f}") + "\\,\\%"
        print(arm, cfg, {k: v for k, v in m.items() if k.startswith(key)}, flush=True)
    json.dump(res, open(a.out, "w"), indent=1)
    if m and not a.no_numbers:
        update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                       "% --- E10 adaptive adversary (analysis/e10_an.py) ---")


if __name__ == "__main__":
    main()
