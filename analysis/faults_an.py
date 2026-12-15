#!/usr/bin/env python3
"""E4/E5: liveness, throughput and recovery of one fault run (phased load).

Per phase: committed TPS / offered, p95 latency, blocks, blocks with round > 0, longest
gap between blocks. Per fault revert: time to the first block after the revert
(liveness) and until the committed rate over 30 s is back to >= 0.9 lambda (throughput).
Usage: faults_an.py <run dir with run-job-*>  -> JSON
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines, decode_extra, load_run  # noqa: E402


def generator_dir(run_dir):
    import glob
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        p = os.path.join(d, "role")
        if os.path.exists(p) and open(p).read().strip() == "generator":
            return d
    return None


def rolling_rate(blocks, t, win=30.0):
    tx = sum(b["tx"] for b in blocks if t - win < b["timestamp"] <= t)
    return tx / win


def analyse(run_dir):
    cfg, blocks, rank_addr, faults = load_run(run_dir)
    gen = generator_dir(run_dir)
    steps = _jlines(os.path.join(gen, "steps.jsonl"))
    blocks = sorted(blocks, key=lambda b: b["number"])
    rt = cfg["besu"]["request_timeout_s"]
    lam = cfg["load"]["steps"].get("lambda")
    phases = []
    for s in steps:
        t0, t1 = s["window"]
        bs = [b for b in blocks if t0 <= b["timestamp"] <= t1]
        ts = [b["timestamp"] for b in bs]
        gaps = [y - x for x, y in zip(ts, ts[1:])]
        edge = [b["timestamp"] for b in blocks if b["timestamp"] <= t0][-1:] + ts
        phases.append({
            "phase": s["phase"], "window": s["window"], "committed_tps": s["committed_tps"],
            "offered_tps": s["offered_tps"], "committed_ratio": s["committed_ratio"],
            "p95_s": s["latency_p95_s"], "blocks": len(bs),
            "round_gt0": sum(1 for b in bs if decode_extra(b["extra_data"])[1] > 0),
            "max_gap_s": max([y - x for x, y in zip(edge, edge[1:])] + [t1 - edge[-1]]
                             if edge else [t1 - t0]),
            "halted": bool(not bs or max(gaps + [0]) > 3 * rt or t1 - ts[-1] > 3 * rt)})
    recov = []
    summary = json.load(open(os.path.join(gen, "run_summary.json")))
    t0 = summary["t0"]                      # stream start = origin of the fault schedule
    ends = sorted((t0 + f["at_s"] + f["duration_s"], f["type"])
                  for f in cfg.get("faults", []) if f.get("duration_s"))
    for t_rev, typ in ends:
        after = [b for b in blocks if b["timestamp"] > t_rev]
        live = after[0]["timestamp"] - t_rev if after else None
        tps_back = None
        if lam:
            for b in after:
                if rolling_rate(blocks, b["timestamp"]) >= 0.9 * lam and b["timestamp"] - t_rev >= 30:
                    tps_back = b["timestamp"] - t_rev
                    break
        recov.append({"t_revert": t_rev, "type": typ, "first_block_s": live,
                      "throughput_back_s": tps_back})
    return {"run": os.path.basename(os.path.normpath(run_dir)), "config": cfg.get("config"),
            "experiment": cfg.get("experiment"), "n": cfg["n"], "lambda": lam,
            "tpsmax_ref": cfg["load"]["steps"].get("tpsmax_ref"),
            "faults": cfg.get("faults"), "phases": phases, "recovery": recov}


if __name__ == "__main__":
    print(json.dumps(analyse(sys.argv[1]), indent=1))
