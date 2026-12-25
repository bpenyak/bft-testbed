#!/usr/bin/env python3
"""Run driver on the load-generator node (rank = n).

  senders  write the genesis alloc for the run's sender accounts
  run      wait for the chain, publish the run start, execute the load steps,
           evaluate every step online (M2-M3) and stop after `stop_after_fail`
           failed steps; write steps.jsonl, submissions.csv.gz, run_summary.json
Env: SHARE (HTTP-served directory), OUT (artifact directory).
"""
import argparse
import csv
import gzip
import json
import math
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from analysis.tpsmax import summarize  # noqa: E402
from load import loadgen  # noqa: E402
from metrics.ledger_counter import BlockPoller, evaluate_step, rpc  # noqa: E402

BALANCE = hex(10 ** 24)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S', time.gmtime())} driver] {msg}", flush=True)


def atomic_json(path, obj):
    with open(path + ".tmp", "w") as f:
        json.dump(obj, f)
    os.replace(path + ".tmp", path)


def load_cfg(path):
    with open(path) as f:
        return json.load(f)


def expand_steps(load):
    s = load["steps"]
    if isinstance(s, list):
        return s
    out, lam = [], s["start"]
    while lam <= s["max"]:
        out.append(lam)
        lam += s["step"]
    return out


def faulty_ranks(cfg):
    # Faults that hit every validator (leader isolation, partition) exclude nobody.
    return sorted({r for f in cfg.get("faults", [])
                   if f["type"] not in ("leader_isolation", "partition")
                   for r in f.get("ranks", [])})


PATTERNS = {
    # positions in the proposer order (validators sorted by address), before the offset
    "spread": lambda n, k: [round(j * n / k) for j in range(k)],   # as far apart as possible
    "adjacent": lambda n, k: list(range(k)),                        # one run of k
    "fhf": lambda n, k: [2 * j for j in range(k)],                  # one healthy in between
}


def resolve_patterns(cfg, nodes):
    """Faults placed by position in the proposer order instead of by rank (protocol v1.2).

    {"pattern": "spread"|"adjacent"|"fhf", "k": K} gets "ranks" (and "positions"): the pattern
    is shifted cyclically, starting from a seed-dependent offset, until it avoids the observer
    and the ranks of the other faults. Returns True if the config changed.
    """
    n = cfg["n"]
    addr = {x["rank"]: x["address"].lower() for x in nodes if x["rank"] < n}
    order = sorted(addr, key=lambda r: addr[r])                  # position -> rank
    observer = cfg.get("observer_rank", 0)
    changed = False
    for i, f in enumerate(cfg.get("faults", [])):
        if not f.get("pattern"):
            continue
        base = PATTERNS[f["pattern"]](n, f["k"])
        taken = {r for g in cfg["faults"] if g is not f for r in g.get("ranks", [])}
        for off in range(n):
            o = (cfg["seed"] + i + off) % n
            ranks = [order[(p + o) % n] for p in base]
            if observer not in ranks and not taken & set(ranks) and len(set(ranks)) == f["k"]:
                break
        else:
            raise SystemExit(f"fault {i}: pattern {f['pattern']} cannot be placed")
        f["ranks"] = sorted(ranks)
        f["positions"] = sorted((p + o) % n for p in base)
        log(f"fault {i}: pattern {f['pattern']} k={f['k']} -> positions {f['positions']}, "
            f"ranks {f['ranks']}")
        changed = True
    return changed


def cmd_senders(a):
    cfg = load_cfg(a.config)
    keys = loadgen.sender_keys(cfg["seed"], cfg["load"]["senders"])
    alloc = {addr: {"balance": BALANCE} for addr in loadgen.addresses(keys)}
    with open(a.out, "w") as f:
        json.dump(alloc, f)
    log(f"{len(alloc)} sender accounts in genesis alloc")


class CpuSampler(threading.Thread):
    """System CPU utilisation of this machine, sampled every second (gate V3)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.samples, self._halt = [], threading.Event()

    @staticmethod
    def _read():
        with open("/proc/stat") as f:
            v = [int(x) for x in f.readline().split()[1:]]
        idle = v[3] + v[4]
        return sum(v), idle

    def run(self):
        prev = self._read()
        while not self._halt.wait(1.0):
            cur = self._read()
            dt, di = cur[0] - prev[0], cur[1] - prev[1]
            self.samples.append((time.time(), 1 - di / dt if dt else 0.0))
            prev = cur

    def mean(self, t0, t1):
        xs = [u for t, u in self.samples if t0 <= t <= t1]
        return sum(xs) / len(xs) if xs else None


def wait_for_chain(endpoints, n, timeout=600):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            heights = [int(rpc(u, "eth_blockNumber"), 16) for u in endpoints]
            peers = [int(rpc(u, "net_peerCount"), 16) for u in endpoints]
            if min(heights) >= 3 and min(peers) >= n - 1:
                return heights, peers
        except Exception:
            pass
        time.sleep(2)
    raise SystemExit("chain did not start: not all validators produce blocks with full peering")


def drain(poller, rows, window, min_s, max_s):
    """Wait >= min_s and until the accepted transactions of the window are included
    (or max_s), so that a high but steady latency is not mistaken for non-inclusion."""
    t_start = time.time()
    hashes = [r["hash"] for r in rows if r["ok"] and window[0] <= r["t_send"] <= window[1]]
    while True:
        waited = time.time() - t_start
        if waited >= max_s:
            break
        if waited >= min_s:
            with poller.lock:
                missing = sum(1 for h in hashes if h not in poller.tx_block)
            if missing <= 0.001 * len(hashes):
                break
        time.sleep(1)
    return round(time.time() - t_start, 1)


def write_submissions(rows, poller, lam, step_idx, writer):
    for r in rows:
        r["block"] = poller.tx_block.get(r["hash"]) if r["ok"] else None
        writer.writerow([step_idx, lam, f"{r['t_sched']:.6f}", f"{r['t_send']:.6f}",
                         "" if r["t_resp"] is None else f"{r['t_resp']:.6f}", int(r["ok"]),
                         r["v"], "" if r["block"] is None else r["block"], r["err"]])


def cmd_run(a):
    cfg = load_cfg(a.config)
    out, share = os.environ["OUT"], os.environ["SHARE"]
    with open(os.path.join(share, "peers.json")) as f:
        peers = {int(k): v for k, v in json.load(f).items()}
    n, load, rule = cfg["n"], cfg["load"], cfg["pass_rule"]
    if any(f.get("pattern") for f in cfg.get("faults", [])):
        with open(os.path.join(share, "nodes.json")) as f:
            resolve_patterns(cfg, json.load(f))
        atomic_json(a.config, cfg)         # report.py and the analysis read the resolved ranks
    endpoints_all = [f"http://{peers[r]}:8545" for r in range(n)]
    excluded = faulty_ranks(cfg) if load.get("exclude_faulty_endpoints") else []
    targets = [r for r in range(n) if r not in excluded]
    endpoints = [endpoints_all[r] for r in targets]

    keys = loadgen.sender_keys(cfg["seed"], load["senders"])
    senders = [{"key": k, "endpoint": i % len(endpoints), "nonce": 0, "retired": False}
               for i, k in enumerate(keys)]

    heights, npeers = wait_for_chain(endpoints_all, n)
    log(f"chain up: heights {heights}, peers {npeers}")
    observer = endpoints_all[cfg.get("observer_rank", 0)]
    poller = BlockPoller(observer, os.path.join(out, "blocks.jsonl"))
    poller.start()
    cpu = CpuSampler()
    cpu.start()
    controller = None
    if cfg.get("adaptive"):
        from controller import Controller
        with open(os.path.join(share, "nodes.json")) as f:
            nodes = json.load(f)                       # all Besu nodes: rank, address
        controller = Controller(cfg, poller,
                                {x["address"].lower(): f"http://{peers[x['rank']]}:8545"
                                 for x in nodes},
                                [x["address"] for x in sorted(nodes, key=lambda x: x["rank"])],
                                observer, out)

    plan = load["steps"]
    phased = isinstance(plan, dict) and plan.get("mode") == "phased"

    def publish_start(t):
        # Fault schedules (faults.py on the validators) count from t0.
        # "faults": ranks of the faults placed by pattern (faults.py cannot resolve them)
        atomic_json(os.path.join(share, "run_start.json"), {
            "t0": t, "config": cfg.get("name"),
            "faults": {str(i): f["ranks"] for i, f in enumerate(cfg.get("faults", []))
                       if f.get("pattern")}})
        log(f"run start t0={t:.3f}")

    t0 = time.time() + 5
    if not phased:
        publish_start(t0)
        time.sleep(max(0.0, t0 - time.time()))

    period = cfg["besu"]["block_period_s"]
    steps_path = os.path.join(out, "steps.jsonl")
    sub_file = gzip.open(os.path.join(out, "submissions.csv.gz"), "wt", newline="")
    sub_writer = csv.writer(sub_file)
    sub_writer.writerow(["step", "lambda", "t_sched", "t_send", "t_resp", "ok", "endpoint",
                         "block", "err"])
    tmp = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "load")
    os.makedirs(tmp, exist_ok=True)
    evaluated = []
    pw = load.get("prewarm")
    if pw:
        # A cold JVM imports large blocks slowly and a high first step snowballs into
        # ever larger blocks; warm Besu up at moderate load first (not evaluated).
        log(f"prewarm: lambda={pw['lambda']} for {pw['duration_s']} s")
        _, paths = loadgen.run_step(pw["lambda"], pw["duration_s"], senders, endpoints, tmp,
                                    "prewarm", load["processes"], cfg["seed"],
                                    load.get("max_inflight", 4000),
                                    limit_per_host=load.get("limit_per_host", 64))
        for p in paths:
            os.remove(p)
        time.sleep(load["transition_s"])
    def step(j, lam, phase, warmup_s, window_blocks, slack=None):
        # slack: stationarity slack of this step (E9 coarse windows hold few proposer
        # cycles, so a round-change gap in one half must not read as a growing queue)
        head_before = poller.head()
        window_s = window_blocks * period
        log(f"step {j} ({phase}): lambda={lam}")
        t_step, paths = loadgen.run_step(lam, warmup_s + window_s, senders, endpoints,
                                         tmp, f"s{j}", load["processes"], cfg["seed"],
                                         load.get("max_inflight", 4000),
                                         limit_per_host=load.get("limit_per_host", 64))
        window = (t_step + warmup_s, t_step + warmup_s + window_s)
        rows = loadgen.read_submissions(paths)
        drained = drain(poller, rows, window, load["transition_s"], load.get("drain_max_s", 60))
        with poller.lock:
            blocks = list(poller.blocks.values())
        write_submissions(rows, poller, lam, j, sub_writer)
        ev = evaluate_step(lam, window, blocks, rows,
                           dict(rule, stationarity_slack_s=slack if slack is not None
                                else rule.get("stationarity_slack_s", period)))
        ev["drain_s"] = drained
        lags = sorted(r["t_send"] - r["t_sched"] for r in rows if not r["gen_drop"])
        ev["step"], ev["phase"] = j, phase
        ev["generator_lag_p99_s"] = lags[int(0.99 * (len(lags) - 1))] if lags else None
        ev["generator_cpu"] = cpu.mean(*window)
        ev["senders_retired"] = sum(1 for s in senders if s["retired"])
        ev["generator_ok"] = (ev["gen_drops"] == 0 and ev["offered_within_4sigma"]
                              and (ev["generator_cpu"] or 0) < load.get("generator_cpu_max", 0.5)
                              and (ev["generator_lag_p99_s"] or 0) < load.get("generator_lag_max_s", 0.05))
        evaluated.append(ev)
        with open(steps_path, "a") as f:
            f.write(json.dumps(ev) + "\n")
        log(f"step {j}: committed={ev['committed_tps']} p95={ev['latency_p95_s']} "
            f"reject={ev['reject_share']} cap={ev['pass_cap']} l5={ev['pass_l5']} "
            f"gen_ok={ev['generator_ok']}")
        for p in paths:
            os.remove(p)
        poller.prune_before(head_before)
        return ev

    def exhausted():
        if sum(1 for s in senders if s["retired"]) > 0.5 * len(senders):
            log("more than half of the senders retired: stopping")
            return True
        return False

    j = 0
    if phased:
        # One continuous Poisson stream at fixed lambda; t0 = stream start, so the
        # phases (baseline, fault, recovery, ...) line up with the fault schedule.
        lam, phases = plan["lambda"], plan["phases"]
        total = sum(p["duration_s"] for p in phases)
        profile, off = [], 0
        for p in phases:                       # optional per-phase rate_factor (E7)
            profile.append([off, p.get("rate_factor", 1.0)])
            off += p["duration_s"]
        log(f"phased run: lambda={lam}, {[p['name'] for p in phases]}, {total} s")
        if controller is not None:
            controller.start()
        t0, paths = loadgen.run_step(lam, total, senders, endpoints, tmp, "ph",
                                     load["processes"], cfg["seed"],
                                     load.get("max_inflight", 4000), on_start=publish_start,
                                     profile=profile if any(f != 1.0 for _, f in profile) else None,
                                     limit_per_host=load.get("limit_per_host", 64))
        rows = loadgen.read_submissions(paths)
        drain(poller, rows, (t0 + total - phases[-1]["duration_s"], t0 + total),
              load["transition_s"], load.get("drain_max_s", 60))
        with poller.lock:
            blocks = list(poller.blocks.values())
        write_submissions(rows, poller, lam, 0, sub_writer)
        lags = sorted(r["t_send"] - r["t_sched"] for r in rows if not r["gen_drop"])
        lag99 = lags[int(0.99 * (len(lags) - 1))] if lags else None
        t = t0
        for k, ph in enumerate(phases):
            window = (t + ph.get("skip_s", 0), t + ph["duration_s"])
            t += ph["duration_s"]
            sub = [r for r in rows if window[0] <= r["t_sched"] <= window[1]]
            ev = evaluate_step(lam * ph.get("rate_factor", 1.0), window, blocks, sub,
                               dict(rule, stationarity_slack_s=rule.get("stationarity_slack_s", period)))
            ev.update({"step": k, "phase": ph["name"], "generator_lag_p99_s": lag99,
                       "generator_cpu": cpu.mean(*window),
                       "senders_retired": sum(1 for s in senders if s["retired"])})
            ev["generator_ok"] = (ev["gen_drops"] == 0 and ev["offered_within_4sigma"]
                                  and (ev["generator_cpu"] or 0) < load.get("generator_cpu_max", 0.5)
                                  and (lag99 or 0) < load.get("generator_lag_max_s", 0.05))
            evaluated.append(ev)
            with open(steps_path, "a") as f:
                f.write(json.dumps(ev) + "\n")
            log(f"phase {ph['name']}: committed={ev['committed_tps']} p95={ev['latency_p95_s']} "
                f"ratio={ev['committed_ratio']}")
        for p in paths:
            os.remove(p)
    elif isinstance(plan, dict) and plan.get("mode") == "adaptive":
        # Coarse search for the range (short windows), then fine steps of
        # step_frac * L from start_frac * L, where L is the last healthy coarse pass;
        # TPSmax comes from the fine phase only (windows of >= 100 blocks, M1).
        # Campaign failures 15.12.2026: coarse kept "passing" deep into overload
        # (e1_n6#2 to λ=6000 with gen_ok=false), then fine never recovered; fine also
        # hit max_steps still passing (e1_n8#3) → limited_by=not_reached → V5 false.
        c, fz = plan["coarse"], plan["fine"]
        p95_stop = c.get("p95_stop_s", 15.0)
        last_ok, lam = None, c["start"]
        while lam <= c["max"]:
            ev = step(j, lam, "coarse", c["warmup_s"], c["window_blocks"],
                      c.get("stationarity_slack_s"))
            j += 1
            if exhausted():
                break
            p95 = ev.get("latency_p95_s")
            healthy = (ev["pass_cap"] and ev["generator_ok"]
                       and p95 is not None and p95 < p95_stop)
            if healthy:
                last_ok = lam
            # Stop once capacity, generator, or latency say we left the usable range;
            # do not keep climbing on a short-window backlog that still "passes".
            if (not ev["pass_cap"] or not ev["generator_ok"]
                    or p95 is None or p95 >= p95_stop):
                break
            lam += c["step"]
        base = last_ok or c["start"]
        log(f"coarse range: last healthy pass {last_ok}; fine steps of {fz['step_frac']} x {base}")
        cool = fz.get("cooldown_s", 90)
        time.sleep(cool)
        # Drain the tx pool at a light rate so fine windows are not dominated by
        # backlog left from the coarse overshoot.
        recover_lam = int(fz.get("recover_lambda", min(500, max(100, base // 5))))
        recover_s = int(fz.get("recover_s", 60))

        def wait_chain(tag, min_blocks=8, timeout_s=180):
            # e9_n10_k0#1 (22.12.2026): after coarse lambda=2500 the fine windows held
            # 3-9 blocks in 240 s. Reloading a stalled chain does not restore it; wait
            # until blocks resume, with no offered load.
            h0 = poller.head()
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                got = poller.head() - h0
                if got >= min_blocks:
                    log(f"{tag}: chain resumed (+{got} blocks)")
                    return True
                time.sleep(period)
            log(f"{tag}: chain still slow (+{poller.head() - h0} blocks in {timeout_s} s)")
            return False

        if recover_s > 0:
            idle = int(fz.get("idle_before_recover_s", 60))
            if idle > 0:
                log(f"idle before recover: {idle} s with no load")
                time.sleep(idle)
            wait_chain("before recover")
            log(f"recover before fine: lambda={recover_lam} for {recover_s} s")
            _, paths = loadgen.run_step(recover_lam, recover_s, senders, endpoints, tmp,
                                        "recover", load["processes"], cfg["seed"],
                                        load.get("max_inflight", 4000),
                                        limit_per_host=load.get("limit_per_host", 64))
            for p in paths:
                os.remove(p)
            time.sleep(load["transition_s"])
            wait_chain("after recover")
        # Upwards from start_frac * L until the first failure; if the first fine step
        # already fails, downwards until the first pass. Do not stop merely because
        # max_steps is hit while still passing — keep going until a capacity fail or
        # the coarse absolute max, so V5 gets limited_by=capacity.
        fails, frac, sign = 0, fz["start_frac"], 1
        max_steps = fz.get("max_steps", 20)
        k = 0
        stall_recovers = 0
        max_stall_recovers = int(fz.get("stall_recovers", 2))
        while k < max_steps:
            lam = int(round(base * frac))
            if lam < c["start"] or lam > c["max"]:
                break
            ev = step(j, lam, "fine", fz["warmup_s"], fz["window_blocks"])
            j += 1
            k += 1
            if exhausted():
                break
            p95 = ev.get("latency_p95_s")
            # not_included > 0 alone is a normal capacity miss (pilots); stall = chain
            # stopped producing a finite inclusion latency or a committed ratio.
            # Under k silent validators a healthy 240 s window can hold ~20 blocks
            # (e9_n10_k3#1), well below window_blocks=120. A stalled chain held 3-9.
            blocks = ev.get("blocks") or 0
            stalled = (not ev["pass_cap"] and (
                ev.get("committed_ratio") is None
                or p95 is None
                or (isinstance(p95, float) and not math.isfinite(p95))
                or blocks < 10))
            # Hard stall (e9_n10_k2#1, 22.12.2026): after a coarse climb that still
            # "passed", fine steps stop including txs. Walking lambda down on a dead
            # chain yields no fine pass and V5 false. Re-drain and retry the same step.
            if stalled and recover_s > 0 and stall_recovers < max_stall_recovers:
                stall_recovers += 1
                extra = int(fz.get("recover_s_after_stall", max(recover_s, 180)))
                log(f"fine stall at lambda={lam}; recover {stall_recovers}/"
                    f"{max_stall_recovers} at lambda={recover_lam} for {extra} s")
                time.sleep(cool)
                wait_chain(f"stall recover {stall_recovers}")
                _, paths = loadgen.run_step(recover_lam, extra, senders, endpoints, tmp,
                                            f"recover_stall{stall_recovers}",
                                            load["processes"], cfg["seed"],
                                            load.get("max_inflight", 4000),
                                            limit_per_host=load.get("limit_per_host", 64))
                for p in paths:
                    os.remove(p)
                time.sleep(load["transition_s"])
                wait_chain(f"after stall recover {stall_recovers}")
                k -= 1
                continue
            if stalled and stall_recovers >= max_stall_recovers:
                # e9_n10_k1#6 (23.12.2026): fine started at 2550, three attempts kept
                # committed ratio near 1 but p95 stayed infinite, and the search stopped
                # with no fine pass. The same abort left k1#5 with no TPSmax after the
                # chain produced 0 blocks at 1700. If nothing fine has passed yet, the
                # failed lambda is above the capacity this run can still measure: search
                # down. Stop only when a fine pass already exists, so a later stall
                # cannot erase it.
                fine_passed = any(e.get("pass_cap") for e in evaluated if e.get("phase") == "fine")
                if not fine_passed and sign > 0:
                    log(f"fine still stalled at lambda={lam} after {stall_recovers} recovers; search down")
                    sign = -1
                    stall_recovers = 0
                    frac += sign * fz["step_frac"]
                    if frac <= 0:
                        break
                    continue
                log(f"fine still stalled at lambda={lam} after {stall_recovers} recovers; stop")
                break
            if k == 1 and not ev["pass_cap"] and stall_recovers == 0 and recover_s > 0:
                # First fine step failed without a hard stall: still drain once before
                # searching down (coarse overshoot can leave a dirty pool).
                stall_recovers = 1
                extra = int(fz.get("recover_s_after_stall", max(recover_s, 180)))
                log(f"first fine step failed; recover at lambda={recover_lam} for {extra} s")
                time.sleep(cool)
                wait_chain("first fine fail")
                _, paths = loadgen.run_step(recover_lam, extra, senders, endpoints, tmp,
                                            "recover_first", load["processes"], cfg["seed"],
                                            load.get("max_inflight", 4000),
                                            limit_per_host=load.get("limit_per_host", 64))
                for p in paths:
                    os.remove(p)
                time.sleep(load["transition_s"])
                wait_chain("after first fine recover")
                k -= 1
                continue
            if k == 1 and not ev["pass_cap"]:
                sign = -1
            if sign < 0:
                if ev["pass_cap"]:
                    break
            elif not ev["pass_cap"]:
                fails += 1
                if fails >= load.get("stop_after_fail", 1):
                    break
            elif k >= max_steps and sign > 0:
                # Still passing at the step budget: extend the budget rather than
                # ending with not_reached (e1_n8#3).
                max_steps += int(fz.get("extend_steps", 5))
                log(f"fine still passing at step {k}; extending budget to {max_steps}")
            frac += sign * fz["step_frac"]
            if frac <= 0:
                break
    else:
        fails = 0
        for lam in expand_steps(load):
            ev = step(j, lam, "fixed", load["warmup_s"], load["window_blocks"])
            j += 1
            if not ev["pass_cap"]:
                fails += 1
                if fails >= load.get("stop_after_fail", 1):
                    break
            if exhausted():
                break

    sub_file.close()
    measured = [e for e in evaluated if e["phase"] != "coarse"]
    gen_ok = all(e["generator_ok"] for e in measured if e["pass_cap"])
    summary = summarize(measured, gen_ok)
    coarse = [e for e in evaluated if e["phase"] == "coarse"]
    if coarse:
        summary["coarse"] = summarize(coarse, True)
    summary.update({"name": cfg.get("name"), "experiment": cfg.get("experiment"), "n": n,
                    "seed": cfg["seed"], "t0": t0, "t_end": time.time(),
                    "excluded_endpoints": excluded, "poller_errors": poller.errors})
    with open(os.path.join(out, "run_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    log(f"summary: {json.dumps(summary)}")
    tail = cfg.get("tail_s", 10)
    time.sleep(tail)                                  # observe recovery after the last step
    if controller is not None:
        controller.stop()
        controller.join(timeout=30)
    poller.stop()
    open(os.path.join(share, "flags", "run_done"), "w").close()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("senders"); p.add_argument("--config", required=True)
    p.add_argument("--out", required=True); p.set_defaults(fn=cmd_senders)
    p = sub.add_parser("run"); p.add_argument("--config", required=True)
    p.set_defaults(fn=cmd_run)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
