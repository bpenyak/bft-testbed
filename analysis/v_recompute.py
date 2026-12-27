#!/usr/bin/env python3
"""A4: what the measured testbed does to the simulation objective V.

V = E[alpha*TPS - beta*E - gamma*Risk], alpha=1, beta=0.3, gamma=2, with
p95 latency <= 5 s. The Uzhhorod values are simulation outputs. This script
does not recalibrate SimPy and does not emit a point V for n=60.

The simulation TPS is served demand, not capacity. The static trace peaks
below every measured TPSmax at n=4..10, including the lowest valid run.
On those sizes the demand is therefore not cut by the measured capacity.
The latency constraint is checked on the E1 steps whose offered load is at
most the simulation maximum. Energy and risk stay simulation quantities.
PBFT and PoS capacities were not measured, so the adaptive gain is not
remeasured. At n=60 only the lower bound exists, and B2 is below the
simulation mean demand.

Output: data/processed/v_recompute.json and an updated A4 block of
data/processed/dissertation_a4_a6.json.
"""
import csv
import json
import math
import os
import statistics

PAPER = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SIM = r"C:\pol\_external\adaptive_consensus_paper\results"
ALPHA, BETA, GAMMA = 1.0, 0.3, 2.0
L_REQ = 5.0


def load_csv(name):
    with open(os.path.join(SIM, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sim_summary(rows):
    tps = [float(r["tps"]) for r in rows]
    lat = [float(r["latency"]) for r in rows]
    energy = [float(r["energy"]) for r in rows]
    ordered = sorted(lat)
    p95 = ordered[int(0.95 * (len(ordered) - 1))]
    mean_tps = statistics.mean(tps)
    mean_e = statistics.mean(energy)
    return {
        "rows": len(rows),
        "mean_tps": mean_tps,
        "max_tps": max(tps),
        "mean_latency_s": statistics.mean(lat),
        "p95_latency_s": p95,
        "mean_energy": mean_e,
        "throughput_minus_energy": ALPHA * mean_tps - BETA * mean_e,
    }


def geo(vals):
    return math.exp(sum(math.log(x) for x in vals) / len(vals))


def main():
    static = sim_summary(load_csv("exp1_static.csv"))
    adaptive = sim_summary(load_csv("exp1_adaptive.csv"))
    summary = json.load(open(os.path.join(PAPER, "data", "processed", "summary.json"), encoding="utf-8"))
    recs = json.load(open(os.path.join(PAPER, "data", "raw", "campaign", "results.json"), encoding="utf-8"))
    demand_max = static["max_tps"]

    per_n = {}
    for n_s, vals in summary["e1"]["runs"].items():
        n = int(n_s)
        steps = []
        runs_over = []
        for r in recs:
            if r.get("config") != f"e1_n{n}" or not r.get("valid") or r.get("rep", 1) < 1:
                continue
            over = False
            for s in r.get("steps") or []:
                lam = s.get("lambda")
                p95 = s.get("latency_p95_s")
                if lam is None or lam > demand_max:
                    continue
                finite = isinstance(p95, (int, float)) and math.isfinite(p95)
                steps.append({"rep": r["rep"], "lambda": lam, "p95": p95 if finite else None,
                              "phase": s.get("phase")})
                if (not finite) or p95 > L_REQ:
                    over = True
            if over:
                runs_over.append(r["rep"])
        finite = [s["p95"] for s in steps if s["p95"] is not None]
        per_n[str(n)] = {
            "runs": len(vals),
            "tpsmax_geo": geo(vals),
            "tpsmax_min": min(vals),
            "demand_max_below_min_tpsmax": demand_max < min(vals),
            "steps_at_or_below_demand_max": len(steps),
            "steps_p95_le_5": sum(1 for p in finite if p <= L_REQ),
            "p95_median": statistics.median(finite) if finite else None,
            "p95_max": max(finite) if finite else None,
            "runs_with_latency_violation": runs_over,
            "l5_defined_runs": len(summary["e1"]["runs_l5"].get(n_s, [])),
        }

    b2 = summary["e1"]["fit_d2"]["B_lcb"]
    result = {
        "weights": {"alpha": ALPHA, "beta": BETA, "gamma": GAMMA},
        "published": {"static_tps": 726.5, "static_V": 696.5, "adaptive_tps": 958.7, "adaptive_V": 928.6},
        "simulation_static": static,
        "simulation_adaptive": adaptive,
        "published_V_matches_tps_minus_energy": {
            "static": abs((726.5 - 0.3 * 100.0) - 696.5) < 0.05,
            "adaptive": abs((958.7 - 0.3 * 100.4) - 928.6) < 0.05,
        },
        "measured": per_n,
        "n60": {
            "B2_lcb": b2,
            "simulation_mean_demand": static["mean_tps"],
            "bound_below_simulation_mean": b2 < static["mean_tps"],
            "point_V": None,
        },
        "not_recomputed": [
            "full V, because energy and risk stay simulation quantities",
            "adaptive gain, because Besu runs neither PoS nor PBFT",
            "point V at n=60, because only a lower bound was certified",
            "SimPy calibration to measured TPSmax",
        ],
    }
    out = os.path.join(PAPER, "data", "processed", "v_recompute.json")
    json.dump(result, open(out, "w", encoding="utf-8"), indent=1)

    diss_path = os.path.join(PAPER, "data", "processed", "dissertation_a4_a6.json")
    diss = json.load(open(diss_path, encoding="utf-8"))
    diss["A4"]["recompute"] = {
        "simulation_static_max_tps": static["max_tps"],
        "simulation_static_p95_s": static["p95_latency_s"],
        "demand_below_measured_capacity_at_every_n": all(
            row["demand_max_below_min_tpsmax"] for row in per_n.values()),
        "latency_holds_on_measured_steps": all(
            not row["runs_with_latency_violation"] for row in per_n.values()),
        "n60_B2_lcb": b2,
        "n60_point_V": None,
        "adaptive_gain_remeasured": False,
        "file": "data/processed/v_recompute.json",
    }
    json.dump(diss, open(diss_path, "w", encoding="utf-8"), indent=2)

    print("static mean/max", round(static["mean_tps"], 2), round(static["max_tps"], 1),
          "p95", round(static["p95_latency_s"], 3))
    print("adaptive mean", round(adaptive["mean_tps"], 2),
          "tps-energy", round(adaptive["throughput_minus_energy"], 2))
    for n, row in per_n.items():
        print("n", n, "min TPSmax", round(row["tpsmax_min"], 1),
              "steps", row["steps_at_or_below_demand_max"],
              "p95<=5", row["steps_p95_le_5"],
              "max p95", None if row["p95_max"] is None else round(row["p95_max"], 2),
              "violations", row["runs_with_latency_violation"])
    print("n60 B2", round(b2, 1), "below sim mean", b2 < static["mean_tps"])


if __name__ == "__main__":
    main()
