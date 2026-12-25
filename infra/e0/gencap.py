#!/usr/bin/env python3
"""Generator-capacity ramp against the RPC sinks (S3: headroom of 2 x TPSmax(4)).

Uses the campaign load generator. A step passes the generator gate when it drops
nothing, the accepted rate is within 4 sigma of lambda, CPU stays below half a
core, and the send lag p99 stays below 50 ms. The run stops at the first failed
step. The required rate is written into the summary; it is not a pass by itself.
"""
import json
import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "load"))
import loadgen  # noqa: E402


class CpuSampler(threading.Thread):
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


STEPS = [1000, 2000, 3000, 4000, 4508, 5000, 6000, 6504, 7000, 8000, 9000, 10000]
DURATION_S = 30
PROCESSES = 3
SENDERS = 6000
MAX_INFLIGHT = 9000
CPU_MAX = 0.5
LAG_MAX_S = 0.05
SEED = 20271224
REQUIRED_TPS = 6504  # twice the rounded geometric-mean TPSmax at n = 4 (3252)


def main():
    endpoints = sys.argv[1:]
    if not endpoints:
        sys.exit("usage: gencap.py http://ip:8545 ...")
    out = os.environ["OUT"]
    keys = loadgen.sender_keys(SEED, SENDERS)
    senders = [{"key": k, "endpoint": i % len(endpoints), "nonce": 0, "retired": False}
               for i, k in enumerate(keys)]
    cpu = CpuSampler()
    cpu.start()
    rows = []
    ceiling = None
    for lam in STEPS:
        t_start, paths = loadgen.run_step(
            lam, DURATION_S, senders, endpoints, out, f"g{lam}", PROCESSES, SEED, MAX_INFLIGHT)
        recs = loadgen.read_submissions(paths)
        window = [r for r in recs if t_start <= r["t_send"] <= t_start + DURATION_S]
        drops = sum(1 for r in window if r["gen_drop"])
        accepted = [r for r in window if r["ok"]]
        offered = len(accepted) / DURATION_S
        sigma = math.sqrt(lam / DURATION_S)
        lags = sorted(r["t_send"] - r["t_sched"] for r in window if not r["gen_drop"])
        lag99 = lags[int(0.99 * (len(lags) - 1))] if lags else None
        cpu_mean = cpu.mean(t_start, t_start + DURATION_S)
        ok = (drops == 0 and abs(offered - lam) <= 4 * sigma
              and (cpu_mean or 0) < CPU_MAX and (lag99 or 0) < LAG_MAX_S
              and not any(s["retired"] for s in senders))
        row = {"lambda": lam, "offered_tps": offered, "drops": drops,
               "cpu": cpu_mean, "lag_p99_s": lag99, "generator_ok": ok,
               "retired": sum(1 for s in senders if s["retired"])}
        rows.append(row)
        with open(os.path.join(out, "steps.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
        if not ok:
            break
        ceiling = offered
    passed = [r for r in rows if r["generator_ok"]]
    summary = {
        "steps": rows,
        "highest_passing_lambda": passed[-1]["lambda"] if passed else None,
        "highest_passing_offered_tps": ceiling,
        "required_tps": REQUIRED_TPS,
        "headroom_shown": bool(passed and passed[-1]["lambda"] >= REQUIRED_TPS
                               and all(r["generator_ok"] for r in rows if r["lambda"] <= REQUIRED_TPS)),
        "cpu_max_passing": max((r["cpu"] or 0) for r in passed) if passed else None,
    }
    with open(os.path.join(out, "gencap.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)


if __name__ == "__main__":
    main()
