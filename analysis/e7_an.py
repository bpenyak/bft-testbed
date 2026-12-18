#!/usr/bin/env python3
"""E7: the adaptive controller against Theorems 1-2 and the recovery bound of the
Uzhhorod paper.

Per run (switches.jsonl, valsets.jsonl, faults.jsonl, blocks.jsonl of the generator):
  N_sw        mode switches; bound floor(T / T_min) + 1 (Theorem 1)
  T_recov     fault onset that makes the faulty share of the current validator set
              exceed tau -> new validator set without the faulty validators in effect;
              bound T_min + w * dt (plus the measured actuation latency, reported apart)
  p_miss      share of epochs with true faulty share > tau, window filled (w*dt after
              onset), and mode != PROTECT
  cost        committed rate over 30 s around the actuation, relative to the baseline
Theorem 2 bound: theorem2(p_d, p_f, rho, n, k, w, tau) with p_d, p_f, rho from E6.
Usage: e7_an.py <run dir>  -> JSON
"""
import bisect
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines, fault_intervals  # noqa: E402
from faults_an import generator_dir, rolling_rate  # noqa: E402


def theorem2(p_d, p_f, rho, n, k, w, tau):
    mu = (p_d * k + p_f * (n - k)) / n
    eps = mu - tau
    if eps <= 0:
        return {"mu_B": mu, "eps0": eps, "hoeffding": 1.0, "bernstein": 1.0,
                "n_eff": None, "applicable": False}
    n_eff = n / (1 + (n - 1) * rho) if rho > 0 else n
    var = (k * p_d * (1 - p_d) + (n - k) * p_f * (1 - p_f)) / n
    return {"mu_B": mu, "eps0": eps, "n_eff": n_eff, "sigma2_B": var, "applicable": True,
            "hoeffding": math.exp(-2 * n_eff * w * eps ** 2),
            "bernstein": math.exp(-(n_eff * w * eps ** 2 / 2) / (var + eps / 3))}


def analyse(run_dir):
    gen = generator_dir(run_dir)
    cfg = json.load(open(os.path.join(gen, "config.json")))
    ad = cfg["adaptive"]
    tau, t_min, w, dt = ad["tau"], ad["t_min_s"], ad["w"], ad["dt_s"]
    sw = _jlines(os.path.join(gen, "switches.jsonl"))
    vs = _jlines(os.path.join(gen, "valsets.jsonl"))
    blocks = sorted(_jlines(os.path.join(gen, "blocks.jsonl")), key=lambda b: b["number"])
    nodes = json.load(open(os.path.join(gen, "nodes.json")))
    rank_of = {x["address"].lower(): x["rank"] for x in nodes}
    import glob
    faults = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        faults += _jlines(os.path.join(d, "faults.jsonl"))
    iv = fault_intervals(faults)
    heights = [v["height"] for v in vs]

    def valset(h):
        i = bisect.bisect_right(heights, h) - 1
        return vs[i]["validators"] if i >= 0 else []

    def faulty_at(t):
        return {r for r, lst in iv.items() for (a, b, _) in lst if a <= t < b}

    epochs = [e for e in sw if e["event"] == "epoch"]
    switches = [e for e in sw if e["event"] == "switch"]
    eff = [e for e in sw if e["event"] == "actuation_effective"]
    sent = [e for e in sw if e["event"] == "actuation_sent"]
    T = (epochs[-1]["t"] - epochs[0]["t"]) if len(epochs) > 1 else 0.0
    # epochs with the true faulty share above tau
    over, missed = 0, 0
    for e in epochs:
        cur = valset(e["head"])
        bad = [a for a in cur if rank_of.get(a) in faulty_at(e["t"])]
        share = len(bad) / len(cur) if cur else 0.0
        if share > tau:
            # the share last rose when the latest of the active faults began
            onset = max(a for a2 in bad for (a, b, _) in iv[rank_of[a2]] if a <= e["t"] < b)
            if e["t"] - onset >= w * dt:
                over += 1
                missed += e["mode"] != "PROTECT"
    # recovery: onset of share > tau (truth) -> effective set without the faulty ones
    recov = []
    starts = sorted({a for lst in iv.values() for (a, _, _) in lst if a != float("-inf")})
    for t_on in starts:
        f_now = faulty_at(t_on + 1)
        nb = [b for b in blocks if b["timestamp"] <= t_on]
        if not nb:
            continue
        cur = valset(nb[-1]["number"])
        if not cur or sum(rank_of.get(a) in f_now for a in cur) / len(cur) <= tau:
            continue
        done = next((x for x in eff if x["t"] > t_on and
                     not any(rank_of.get(a) in f_now for a in x["target"])), None)
        recov.append({"onset": t_on, "faulty_ranks": sorted(f_now),
                      "T_recov_s": (done["t"] - t_on) if done else None,
                      "actuation_latency_s": done.get("latency_s") if done else None})
    # baseline = steady part of the fault-free baseline phase: the 150 s that end 30 s before
    # the first fault (excludes the lambda=300 prewarm and the phase transition). Without a
    # fault there is no reference point: the cost is not defined.
    t_f = starts[0] if starts else None
    base = ([b for b in blocks if t_f - 180 < b["timestamp"] < t_f - 30] if t_f else [])
    base_rate = (sum(b["tx"] for b in base) / (base[-1]["timestamp"] - base[0]["timestamp"])
                 if len(base) > 2 else None)
    cost = []
    for x in eff:
        r = rolling_rate(blocks, x["t"] + 15, 30.0)
        cost.append({"t": x["t"], "rate": r,
                     "relative_drop": (1 - r / base_rate) if base_rate else None})
    return {"run": os.path.basename(os.path.normpath(run_dir)), "config": cfg.get("config"),
            "T_s": T, "N_sw": len(switches), "N_sw_bound": math.floor(T / t_min) + 1 if T else 1,
            "switches": [{k: s[k] for k in ("t", "frm", "to", "B")} for s in switches],
            "actuations": len(sent), "effective": len(eff),
            "actuation_latency_s": [x["latency_s"] for x in eff],
            "recovery": recov, "T_recov_bound_s": t_min + w * dt,
            "epochs_over_tau": over, "epochs_missed": missed,
            "p_miss_emp": (missed / over) if over else None,
            "baseline_rate": base_rate, "switch_cost": cost,
            "controller_errors": next((e.get("errors") for e in sw if e["event"] == "stop"), None)}


if __name__ == "__main__":
    print(json.dumps(analyse(sys.argv[1]), indent=1))
