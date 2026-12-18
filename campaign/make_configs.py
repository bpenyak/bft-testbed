#!/usr/bin/env python3
"""Generate the fault-run configs (E4, E5-core; notes/EXPERIMENT_PROTOCOL.md 4b) and
append their entries to campaign/queue.json (block-randomised, after E1).

Load: one Poisson stream at lambda = 0.5 * median TPSmax_cap(n) of the valid E1 runs
(resolved by run/node.sh from branch campaign-data), split into phases.
Fault ranks are the highest ranks; rank 0 stays healthy as the block observer.
"""
import json
import os
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "configs", "runs")

BESU = {"block_period_s": 2, "request_timeout_s": 10,
        "extra_flags": ["--tx-pool-layer-max-capacity=400000000"]}
RULE = {"committed_ratio_min": 0.95, "p95_latency_max_s": 5.0, "reject_share_max": 0.01}


def load(n, phases, exclude=True):
    return {"senders": 6000, "processes": 3,
            "prewarm": {"lambda": 300, "duration_s": 60},
            "steps": {"mode": "phased", "lambda_frac": 0.5, "lambda_from": f"e1_n{n}",
                      "phases": phases},
            "transition_s": 15, "drain_max_s": 120, "max_inflight": 9000,
            "exclude_faulty_endpoints": exclude,
            "generator_cpu_max": 0.5, "generator_lag_max_s": 0.05}


def write(name, cfg):
    with open(os.path.join(CFG, f"{name}.json"), "w") as f:
        json.dump(cfg, f, indent=1)
        f.write("\n")


def e4():
    names = []
    for n in (4, 5, 6, 8, 10):
        f = (n - 1) // 3
        phases = [{"name": "baseline", "duration_s": 120},
                  {"name": f"crash_k{f}", "duration_s": 300, "skip_s": 30},
                  {"name": f"recover_k{f}", "duration_s": 240, "skip_s": 30},
                  {"name": f"crash_k{f + 1}", "duration_s": 300, "skip_s": 30},
                  {"name": f"recover_k{f + 1}", "duration_s": 420}]
        name = f"e4_n{n}"
        write(name, {
            "experiment": "E4",
            "purpose": "crash of k=f validators (liveness kept) then k=f+1 (halt) and recovery",
            "n": n, "seed": 20270500 + n, "target_rtt_ms": 80, "run_timeout_s": 3000,
            "besu": BESU, "load": load(n, phases), "pass_rule": RULE,
            "faults": [
                {"type": "crash", "ranks": list(range(n - f, n)), "at_s": 120, "duration_s": 300},
                {"type": "crash", "ranks": list(range(n - f - 1, n)), "at_s": 660,
                 "duration_s": 300}],
            "tail_s": 30})
        names.append(name)
    return names


def e5():
    phases = [{"name": "baseline", "duration_s": 150},
              {"name": "fault", "duration_s": 720, "skip_s": 30},
              {"name": "recovery", "duration_s": 210}]
    at, dur = 150, 720
    allr = list(range(10))
    cells = {
        "e5_silent_k1": (10, [{"type": "silent", "ranks": [9]}], True),
        "e5_silent_k3": (10, [{"type": "silent", "ranks": [7, 8, 9]}], True),
        "e5_silent_k4": (10, [{"type": "silent", "ranks": [6, 7, 8, 9]}], True),
        "e5_loss25_k1": (10, [{"type": "loss", "loss_pct": 25, "ranks": [9]}], True),
        "e5_loss25_k3": (10, [{"type": "loss", "loss_pct": 25, "ranks": [7, 8, 9]}], True),
        "e5_delay200_k1": (10, [{"type": "delay", "extra_ms": 200, "ranks": [9]}], True),
        "e5_selective_k1": (10, [{"type": "selective", "ranks": [9],
                                  "targets": [1, 2, 3, 4]}], True),
        "e5_leader_iso": (10, [{"type": "leader_isolation", "ranks": allr, "hold_s": 12}], False),
        "e5_partition55": (10, [{"type": "partition", "ranks": allr,
                                 "groups": [allr[:5], allr[5:]]}], False),
        "e5_flap20_k1": (10, [{"type": "flapping", "period_s": 20, "ranks": [9]}], True),
        "e5_skew5_k1": (10, [{"type": "clock_skew", "offset_s": 5, "ranks": [9]}], True),
        "e5n6_silent_k1": (6, [{"type": "silent", "ranks": [5]}], True),
        "e5n6_silent_k2": (6, [{"type": "silent", "ranks": [4, 5]}], True),
    }
    # Quorum loss doubles the QBFT round timer every round (10 s * 2^r), so the time to
    # the first block after the revert grows with the halt length: halts are kept short
    # and followed by a long recovery phase (pilot 49491470255: 155 s after a 120 s halt)
    halting = {"e5_silent_k4", "e5_partition55", "e5n6_silent_k2"}
    halt_dur = 240
    halt_phases = [{"name": "baseline", "duration_s": 150},
                   {"name": "fault", "duration_s": halt_dur, "skip_s": 30},
                   {"name": "recovery", "duration_s": dur + 210 - halt_dur}]
    names = []
    for i, (name, (n, faults, excl)) in enumerate(cells.items()):
        for f in faults:
            if f["type"] != "clock_skew":
                f.update({"at_s": at, "duration_s": halt_dur if name in halting else dur})
        write(name, {
            "experiment": "E5", "purpose": "E5-core cell (protocol 4b); labels for E6",
            "n": n, "seed": 20270600 + i, "target_rtt_ms": 80, "run_timeout_s": 2700,
            "besu": BESU, "load": load(n, halt_phases if name in halting else phases, excl),
            "pass_rule": RULE,
            "faults": faults, "tail_s": 30})
        names.append(name)
    return names


ADAPTIVE = {"tau": 0.14, "t_min_s": 20, "conf_min": 0.70, "w": 6, "dt_s": 10, "theta": 0.5,
            "actuation": "contract"}


def e7():
    scen = {
        "e7_baseline": (0.5, [{"name": "steady", "duration_s": 1200}], []),
        "e7_fault_ramp": (0.5, [{"name": "baseline", "duration_s": 240},
                                {"name": "k1", "duration_s": 360, "skip_s": 30},
                                {"name": "k2", "duration_s": 360, "skip_s": 30},
                                {"name": "recovery", "duration_s": 480}],
                          [{"type": "silent", "ranks": [9], "at_s": 240, "duration_s": 720},
                           {"type": "silent", "ranks": [8], "at_s": 600, "duration_s": 360}]),
        "e7_load_osc": (0.7, [{"name": f"{'high' if i % 2 == 0 else 'low'}{i // 2 + 1}",
                               "duration_s": 120, "rate_factor": 1.0 if i % 2 == 0 else 0.43}
                              for i in range(10)], []),
    }
    names = []
    for i, (name, (frac, phases, faults)) in enumerate(scen.items()):
        ld = load(10, phases)
        ld["steps"]["lambda_frac"] = frac
        write(name, {
            "experiment": "E7", "purpose": "adaptive controller, rule (3), actuation A1 (D1)",
            "n": 10, "standby": 3, "seed": 20270700 + i, "target_rtt_ms": 80,
            "run_timeout_s": 3000, "besu": BESU, "load": ld, "pass_rule": RULE,
            "adaptive": ADAPTIVE, "faults": faults, "tail_s": 60})
        names.append(name)
    return names


def e7b():
    """E7b (notes/EXPERIMENT_PROTOCOL.md, ABC plan): the twin of E7 fault_ramp without actuation
    (static QBFT, controller in shadow mode: decisions logged, validator set never changed) and
    the controller with the override threshold below 1/n (tau = 0.09: one flagged validator of
    ten is enough for PROTECT) on fault_ramp and on the healthy baseline run."""
    ramp = json.load(open(os.path.join(CFG, "e7_fault_ramp.json")))
    base = json.load(open(os.path.join(CFG, "e7_baseline.json")))
    out = {}
    for name, src, tau, act, seed in (
            ("e7b_static_fault_ramp", ramp, 0.14, "shadow", 20270801),
            ("e7b_tau09_fault_ramp", ramp, 0.09, "contract", 20270802),
            ("e7b_tau09_baseline", base, 0.09, "contract", 20270803)):
        cfg = json.loads(json.dumps(src))
        cfg["experiment"] = "E7b"
        cfg["purpose"] = {"shadow": "static QBFT twin of e7_fault_ramp (controller in shadow mode)",
                          "contract": f"rule (3) with tau = {tau} (below 1/n)"}[act]
        cfg["seed"] = seed
        cfg["adaptive"] = dict(ADAPTIVE, tau=tau, actuation=act)
        write(name, cfg)
        out[name] = cfg
    return list(out)


def main():
    qpath = os.path.join(ROOT, "campaign", "queue.json")
    q = json.load(open(qpath))
    have = {(e["config"], e["rep"]) for e in q["entries"]}
    rng = random.Random(20270501)
    new = []
    faults = e4() + e5()
    adaptive = e7()
    # E4/E5: 3 valid needed, one start in reserve; E7: up to 7 starts, 5 valid (protocol 4)
    plan = [(faults, 4, 3), (adaptive, 7, 5)]
    for names, starts, need in plan:
        for rep in range(1, starts + 1):
            block = [{"config": c, "rep": rep, "requires": "e1_n" + str(json.load(
                open(os.path.join(CFG, f"{c}.json")))["n"])} for c in names]
            rng.shuffle(block)
            new += [e for e in block if (e["config"], e["rep"]) not in have]
        for c in names:
            q["need_valid"][c] = need
    rng_b = random.Random(20270502)           # separate stream: older shuffles stay unchanged
    names_b = e7b()
    for rep in range(1, 8):
        block = [{"config": c, "rep": rep, "requires": "e1_n10"} for c in names_b]
        rng_b.shuffle(block)
        new += [e for e in block if (e["config"], e["rep"]) not in have]
    for c in names_b:
        q["need_valid"][c] = 5
    q["entries"] += new
    if "E7b" not in q.get("comment", ""):       # keep the notes added by hand in earlier phases
        q["comment"] = (q.get("comment", "").rstrip() +
                        " E7b (static twin of fault_ramp, tau=0.09 on fault_ramp and baseline): "
                        "7 starts, stop at 5 valid (19.12.2026, ABC plan).").strip()
    with open(qpath, "w") as f:
        json.dump(q, f, indent=1)
        f.write("\n")
    print(f"{len(names)} configs, {len(new)} new queue entries")


if __name__ == "__main__":
    main()
