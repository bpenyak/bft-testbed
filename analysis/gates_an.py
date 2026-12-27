#!/usr/bin/env python3
"""Close the leftover campaign gates from stored E1 journals.

Generator (S3, V3). On every scored fine step that passed the capacity rule the
generator must drop nothing and stay below half a core. The reported CPU maximum
is taken on those steps. Coarse search steps are recorded separately: one valid
run crossed half a core there, and that step was not scored. No separate E0
capacity run is in the archive, so the generator ceiling is not measured. The
capacity macro stores the highest offered rate on a step that still met the
generator gate; the text must call that a lower observation, not a ceiling.
The planned headroom is twice the geometric-mean TPSmax at n = 4.

Leader link (M10). Outgoing bytes of the busiest validator have a fitted constant
term of zero, so the ratio c2 n_r n_t / c0 is undefined and the link has to be
assessed directly. Campaign runs did not record iperf. The probe measured one
TCP flow, which is not the aggregate uplink of a validator. The direct bound at
60 validators is therefore not identified. The script reports the measured
egress at n = 10 capacity and the fitted bytes per transaction at n = 60.

Also recounts valid non-pilot runs with rep >= 1, the same rule as run_all.py.

Output: data/processed/gates.json and the matching macros of numbers.tex.
"""
import argparse
import csv
import json
import math
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
CPU_MAX = 0.5
N_R, N_T = 10, 60


def fmt_int(x):
    return "{:,.0f}".format(x).replace(",", "\\,")


def read_res(path):
    with open(path, encoding="utf-8") as f:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f)]


def delta_bytes(rows, t0, t1):
    a = [r for r in rows if r["t"] <= t0]
    b = [r for r in rows if r["t"] <= t1]
    if not a or not b:
        return None
    return b[-1]["p2p_out_bytes"] - a[-1]["p2p_out_bytes"]


def generator_dir(run_dir):
    for name in os.listdir(run_dir):
        role = os.path.join(run_dir, name, "role")
        if name.startswith("run-job-") and os.path.exists(role):
            if open(role, encoding="utf-8").read().strip() == "generator":
                return os.path.join(run_dir, name)
    return None


def egress_n10(raw, recs):
    rates = []
    for r in recs:
        if r.get("config") != "e1_n10" or not r.get("valid") or r.get("rep", 1) < 1:
            continue
        run_dir = os.path.join(raw, r["config"], str(r["run_id"]))
        gen = generator_dir(run_dir)
        vals = []
        for name in os.listdir(run_dir):
            role = os.path.join(run_dir, name, "role")
            if os.path.exists(role) and open(role, encoding="utf-8").read().strip() == "validator":
                vals.append(read_res(os.path.join(run_dir, name, "resources.csv")))
        steps = [json.loads(line) for line in open(os.path.join(gen, "steps.jsonl"), encoding="utf-8")]
        fine = [s for s in steps if s.get("phase", "fixed") in ("fine", "fixed") and s.get("pass_cap")]
        if not fine or not vals:
            raise SystemExit(f"no capacity window for {run_dir}")
        t0, t1 = fine[-1]["window"]
        outs = []
        for rows in vals:
            b = delta_bytes(rows, t0, t1)
            if b is not None and t1 > t0:
                outs.append(b / (t1 - t0))
        rates.append(max(outs))
    return rates


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--summary", default=os.path.join(PAPER, "data", "processed", "summary.json"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "gates.json"))
    ap.add_argument("--numbers", default=os.path.join(PAPER, "numbers.tex"))
    ap.add_argument("--no-numbers", action="store_true")
    a = ap.parse_args()

    recs = json.load(open(os.path.join(a.raw, "results.json"), encoding="utf-8"))
    valid = [r for r in recs if r.get("valid") and r.get("rep", 1) >= 1
             and not str(r.get("config", "")).startswith(("pilot", "check"))]
    e1 = [r for r in valid if str(r.get("config", "")).startswith("e1_n")]

    scored_cpu = []
    coarse_over = []
    offered_ok = []
    for r in e1:
        for s in r.get("steps") or []:
            cpu = s.get("generator_cpu")
            if s.get("generator_ok") and s.get("offered_tps") is not None:
                offered_ok.append(s["offered_tps"])
            if s.get("phase") == "coarse":
                if cpu is not None and cpu >= CPU_MAX:
                    coarse_over.append({"config": r["config"], "rep": r["rep"],
                                        "lambda": s.get("lambda"), "cpu": cpu,
                                        "pass_cap": s.get("pass_cap")})
                continue
            if s.get("pass_cap") and cpu is not None:
                scored_cpu.append(cpu)

    tps4 = [r["summary"]["tpsmax_cap"] for r in e1
            if r["config"] == "e1_n4" and (r.get("summary") or {}).get("tpsmax_cap")]
    geo4 = math.exp(sum(math.log(x) for x in tps4) / len(tps4))
    offered_max = max(offered_ok)
    cpu_max = max(scored_cpu)
    cpu_coarse = max(x["cpu"] for x in coarse_over) if coarse_over else None

    rates = egress_n10(a.raw, recs)
    summary = json.load(open(a.summary, encoding="utf-8"))
    fit = summary["e2"]["fits"]["p2p_out_bytes"]["c"]
    bytes_tx_60 = fit[0] + fit[1] * N_T + fit[2] * N_T ** 2

    res = {
        "valid_runs": len(valid),
        "e1_runs": len(e1),
        "scored_pass_steps": len(scored_cpu),
        "generator_cpu_max_scored": cpu_max,
        "generator_cpu_max_coarse": cpu_coarse,
        "coarse_steps_over_half_core": coarse_over,
        "offered_max_generator_ok": offered_max,
        "tpsmax4_geo": geo4,
        "headroom_vs_tpsmax4": offered_max / geo4,
        "headroom_required": 2.0,
        "e0_capacity_run": False,
        "egress_n10_bytes_per_s": rates,
        "egress_n10_mbit_median": statistics.median(rates) * 8 / 1e6,
        "egress_n10_mbit_max": max(rates) * 8 / 1e6,
        "bytes_per_tx_fit_n60": bytes_tx_60,
        "bytes_fit_c": fit,
        "link_bound_n60": None,
        "link_bound_reason": "campaign runs did not measure uplink bandwidth; probe iperf is one TCP flow",
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)

    m = {
        "resTotalRuns": str(len(valid)),
        "resGenCPUmax": f"{100 * cpu_max:.1f}\\,\\%",
        "resGenCPUcoarse": f"{100 * cpu_coarse:.1f}\\,\\%" if cpu_coarse is not None else "n/a",
        "resGenCapacity": fmt_int(offered_max),
        "resGenHeadroom": f"{offered_max / geo4:.2f}",
        "resLinkEgressNten": f"{statistics.median(rates) * 8 / 1e6:.1f}",
        "resBytesTxSixty": fmt_int(bytes_tx_60),
        "resLinkDirect": "not identified",
    }
    if not a.no_numbers:
        update_numbers(a.numbers, m, "% --- generator gate and leader link (analysis/gates_an.py) ---")
    for k, v in m.items():
        print(k, v)
    print("coarse over half core", len(coarse_over))
    print("headroom", f"{offered_max / geo4:.2f}", "required 2; 2x TPSmax(4)", f"{2 * geo4:.0f}")


if __name__ == "__main__":
    main()
