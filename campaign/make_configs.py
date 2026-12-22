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
import sys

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


def e9():
    """E9 (protocol v1.2, 11.2): TPSmax with k silent validators, E1 procedure unchanged.

    Faults from the run start (before the prewarm) to the end. k >= 2 is placed by position
    in the proposer order ("spread": at least two healthy proposers between faulty ones).
    Windows in time, not in proposer cycles: fine 240 s, coarse 60 s. The coarse search
    tolerates the latency of round changes (p95_stop 60 s, stationarity slack 14 s = one
    round-change interval + one period); the fine steps keep the E1 rule (slack = P).
    e9_n10_k0: the same windows without faults (drift control against E1 of 15-16.12).
    """
    cells = {"e9_n10_k0": (10, 0), "e9_n10_k1": (10, 1), "e9_n10_k2": (10, 2),
             "e9_n10_k3": (10, 3), "e9_n6_k1": (6, 1), "e9_n4_k1": (4, 1)}
    names = []
    for i, (name, (n, k)) in enumerate(cells.items()):
        cfg = json.load(open(os.path.join(CFG, f"e1_n{n}.json")))
        cfg["experiment"] = "E9" if k else "E9c"
        cfg["purpose"] = (f"TPSmax with {k} silent validator(s) (capacity factor psi)" if k
                          else "E9 control: E1 procedure with E9 windows, no faults")
        cfg["seed"] = 20270900 + i
        cfg["run_timeout_s"] = 10800
        st = cfg["load"]["steps"]
        st["fine"]["window_blocks"] = 120
        st["coarse"]["window_blocks"] = 30
        cfg["load"]["drain_max_s"] = 180
        # e9_n10_k2#1 (22.12.2026): coarse climbed to p95_stop while still "passing",
        # then fine never included txs again. Longer drain before / after a stall.
        st["fine"]["recover_s"] = 180
        st["fine"]["recover_s_after_stall"] = 300
        st["fine"]["stall_recovers"] = 2
        if k:
            st["coarse"].update({"p95_stop_s": 60.0, "stationarity_slack_s": 14.0})
            cfg["load"]["exclude_faulty_endpoints"] = True
            cfg["faults"] = [{"type": "silent", "at_s": 0, "ranks": [n - 1]} if k == 1 else
                             {"type": "silent", "at_s": 0, "pattern": "spread", "k": k}]
        write(name, cfg)
        names.append(name)
    return names


def e10():
    """E10 (protocol v1.2, 11.3): the controller (tau = 0.09, actuation A1) against an
    adversary that knows tau, T_min and w. E7 format: n = 10, 3 standby, 0.5 TPSmax."""
    on = 240
    def ph(*spec):
        return [dict(name=nm, duration_s=d, **({"skip_s": 30} if nm != "baseline" else {}))
                for nm, d in spec]
    scen = {}
    for per in (20, 60, 120):
        scen[f"e10_flap{per}"] = (
            ph(("baseline", on), ("fault", 720), ("recovery", 240)),
            [{"type": "flapping", "period_s": per, "ranks": [9], "at_s": on, "duration_s": 720}],
            "contract")
    scen["e10_exhaust"] = (
        ph(("baseline", on), ("k1", 180), ("k2", 180), ("k3", 180), ("k4", 360),
           ("recovery", 180)),
        [{"type": "silent", "ranks": [9 - j], "at_s": on + 180 * j,
          "duration_s": 900 - 180 * j} for j in range(4)],
        "contract")
    adj = (ph(("baseline", on), ("fault", 600), ("recovery", 300)),
           [{"type": "silent", "pattern": "adjacent", "k": 2, "at_s": on, "duration_s": 600}])
    scen["e10_adjacent_static"] = adj + ("shadow",)
    scen["e10_adjacent"] = adj + ("contract",)
    names = []
    for i, (name, (phases, faults, act)) in enumerate(scen.items()):
        write(name, {
            "experiment": "E10",
            "purpose": "controller vs adaptive adversary (flapping, pool exhaustion, "
                       "adjacent proposer positions)",
            "n": 10, "standby": 3, "seed": 20271000 + i, "target_rtt_ms": 80,
            "run_timeout_s": 3000, "besu": BESU, "load": load(10, phases), "pass_rule": RULE,
            "adaptive": dict(ADAPTIVE, tau=0.09, actuation=act),
            "faults": faults, "tail_s": 60})
        names.append(name)
    return names


def e11():
    """E11 (protocol v1.2, 11.4): another configuration C, request timeout 4 s instead of 10.
    Predictions written down before the runs: inclusion p95 4.9 s (k = 1) and 5.4 s (k = 2,
    spread) at n = 10. Fault cells in the E5 format; e11_e1_n10_rt4: what the short timeout
    costs without faults (TPSmax, rounds > 0)."""
    besu = dict(BESU, request_timeout_s=4)
    phases = [{"name": "baseline", "duration_s": 150},
              {"name": "fault", "duration_s": 720, "skip_s": 30},
              {"name": "recovery", "duration_s": 210}]
    names = []
    for i, (name, fault) in enumerate({
            "e11_silent_k1_rt4": {"type": "silent", "ranks": [9]},
            "e11_silent_k2_rt4": {"type": "silent", "pattern": "spread", "k": 2}}.items()):
        write(name, {
            "experiment": "E11", "purpose": "latency model out of sample: request timeout 4 s",
            "n": 10, "seed": 20271100 + i, "target_rtt_ms": 80, "run_timeout_s": 2700,
            "besu": besu, "load": load(10, phases), "pass_rule": RULE,
            "faults": [dict(fault, at_s=150, duration_s=720)], "tail_s": 30})
        names.append(name)
    cfg = json.load(open(os.path.join(CFG, "e1_n10.json")))
    cfg.update({"experiment": "E11c", "seed": 20271110, "besu": dict(cfg["besu"], request_timeout_s=4),
                "purpose": "TPSmax(10) with request timeout 4 s (cost of the short timeout)"})
    write("e11_e1_n10_rt4", cfg)
    return names + ["e11_e1_n10_rt4"]


# Cells of protocol v1.2 kept out of the queue until their pilot passes. Pilot e9_n4_k1#0
# (run 50761987278, 21.12.2026) was invalid: with three usable RPC endpoints the offered rate
# stopped at about 2170 TPS (generator drops at max_inflight from lambda = 2200 on), every
# later step "passed" at that same operating point, and the search ran into the run timeout.
# e9_n6_k1 (five usable endpoints) is held with it until the cause is understood.
V12_HOLD = {"e9_n4_k1", "e9_n6_k1"}


def queue_v12(q, have):
    """Protocol v1.2 entries: E11 first, then E9, then E10 (chained by `requires`)."""
    rng = random.Random(20270503)
    new = []
    plan = [(e11(), 5, 3, lambda c: "e1_n10"),
            (e9(), 7, 5, lambda c: "e11_silent_k1_rt4" if "_n10_" in c else
             "e1_n" + c.split("_")[1][1:]),
            (e10(), 5, 3, lambda c: "e9_n10_k1")]
    for names, starts, need, req in plan:
        names = [c for c in names if c not in V12_HOLD]
        for rep in range(1, starts + 1):
            block = [{"config": c, "rep": rep, "requires": req(c)} for c in names]
            rng.shuffle(block)
            new += [e for e in block if (e["config"], e["rep"]) not in have]
        for c in names:
            q["need_valid"][c] = need
    q["need_valid"]["e9_n10_k0"] = 3
    if "v1.2" not in q.get("comment", ""):
        q["comment"] = (q.get("comment", "").rstrip() +
                        " v1.2 (21.12.2026): E11 (request timeout 4 s; 5 starts, 3 valid), then "
                        "E9 at n = 10 (TPSmax with k silent validators; 7 starts, 5 valid; control "
                        "e9_n10_k0: 3 valid), then E10 (controller vs adaptive adversary; "
                        "5 starts, 3 valid). Not queued: " + ", ".join(sorted(V12_HOLD)) +
                        " (pilot e9_n4_k1#0 invalid, see make_configs.V12_HOLD).").strip()
    return new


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
    if "--v12-queue" in sys.argv:             # configs are always written; queue only on request
        new += queue_v12(q, have)
    else:
        e9(), e10(), e11()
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
