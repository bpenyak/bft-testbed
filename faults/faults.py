#!/usr/bin/env python3
"""Level-1 fault executor on a validator (E3-E5; protocol section 5).

Reads the faults of the run config that name this rank and applies them relative
to the run start t0 (published by the driver in run_start.json).

  crash       docker kill / docker start of the Besu container
  silent      drop all P2P (tcp 30303) on wg0 to/from the other validators
  selective   the same, only to/from `targets` (selective silence)
  partition   drop P2P to/from validators outside this node's group in `groups`
  flapping    silent on/off with `period_s` (half on, half off)
  delay/loss  netem on the per-peer classes of mesh.py: base equalisation delay
              + `extra_ms`, and/or `loss_pct`, towards validator peers only
  clock_skew  applied by node.sh at Besu start (faketime); logged here only
  leader_isolation  DoS on the current leader: whenever this validator is the round-0
              proposer of the next height, drop its P2P for `hold_s` (once per height);
              each isolation is logged as apply/revert of type `silent`

Every action and its revert are written to faults.jsonl; SIGTERM reverts all.
Usage: faults.py --config CFG --rank R --n N --start-file F --mesh F --out DIR
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

CHAIN = "TBFAULT"
P2P_PORT = "30303"
SUBNET = "10.77.0"


def wg_ip(rank):
    return f"{SUBNET}.{rank + 1}"


def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=2) as r:
        return json.loads(r.read())["result"]


def sh(*args, check=False):
    p = subprocess.run(args, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {p.stderr.strip()}")
    return p


class Executor:
    def __init__(self, a, cfg, mesh):
        self.a, self.cfg, self.mesh = a, cfg, mesh
        self.validators = [r for r in range(a.n) if r != a.rank]
        self.base = {int(r): d or 0.0 for r, d in mesh.get("egress_delay_ms", {}).items()}
        self.log_f = open(os.path.join(a.out, "faults.jsonl"), "a")
        self.lock = threading.Lock()
        self.active = []
        sh("sudo", "iptables", "-N", CHAIN)
        sh("sudo", "iptables", "-F", CHAIN)
        for hook in ("INPUT", "OUTPUT"):
            if sh("sudo", "iptables", "-C", hook, "-j", CHAIN).returncode != 0:
                sh("sudo", "iptables", "-I", hook, "1", "-j", CHAIN, check=True)

    def record(self, event, fault, **extra):
        rec = {"t": time.time(), "event": event, "rank": self.a.rank,
               "type": fault["type"], "id": fault.get("id"), **extra}
        with self.lock:
            self.log_f.write(json.dumps(rec) + "\n")
            self.log_f.flush()
        print(f"[faults] {json.dumps(rec)}", flush=True)

    # -- primitives -------------------------------------------------------
    def block_peers(self, peers, on):
        op = "-A" if on else "-D"
        for r in peers:
            ip = wg_ip(r)
            for rule in (["-o", "wg0", "-d", ip, "-p", "tcp", "--dport", P2P_PORT],
                         ["-o", "wg0", "-d", ip, "-p", "tcp", "--sport", P2P_PORT],
                         ["-i", "wg0", "-s", ip, "-p", "tcp", "--dport", P2P_PORT],
                         ["-i", "wg0", "-s", ip, "-p", "tcp", "--sport", P2P_PORT]):
                sh("sudo", "iptables", op, CHAIN, *rule, "-j", "DROP")

    def netem(self, peers, extra_ms=0.0, loss_pct=0.0):
        for r in peers:
            cls = 10 + r
            args = ["delay", f"{self.base.get(r, 0.0) + extra_ms:.3f}ms"]
            if loss_pct:
                args += ["loss", f"{loss_pct}%"]
            sh("sudo", "tc", "qdisc", "change", "dev", "wg0", "parent", f"1:{cls}",
               "handle", f"{cls}:", "netem", *args, "limit", "100000", check=True)

    # -- faults -----------------------------------------------------------
    def peers_of(self, f):
        t = f["type"]
        if t == "selective":
            return [r for r in f["targets"] if r != self.a.rank]
        if t == "partition":
            mine = next(g for g in f["groups"] if self.a.rank in g)
            return [r for r in self.validators if r not in mine]
        return self.validators

    def apply(self, f):
        t = f["type"]
        if t == "crash":
            sh("docker", "kill", "besu", check=True)
        elif t in ("silent", "selective", "partition"):
            self.block_peers(self.peers_of(f), True)
        elif t in ("delay", "loss"):
            self.netem(self.validators, f.get("extra_ms", 0.0), f.get("loss_pct", 0.0))
        self.active.append(f)
        self.record("apply", f)

    def revert(self, f):
        t = f["type"]
        if t == "crash":
            sh("docker", "start", "besu", check=True)
        elif t in ("silent", "selective", "partition"):
            self.block_peers(self.peers_of(f), False)
        elif t in ("delay", "loss"):
            self.netem(self.validators)
        if f in self.active:
            self.active.remove(f)
        self.record("revert", f)

    def run_fault(self, f, t0, halt):
        start = t0 + f["at_s"]
        end = start + f["duration_s"] if f.get("duration_s") else None
        if halt.wait(max(0.0, start - time.time())):
            return
        if f["type"] == "leader_isolation":
            self.isolate_leader(f, end, halt)
            return
        if f["type"] == "flapping":
            half = f["period_s"] / 2
            silent = dict(f, type="silent")
            while not halt.is_set() and (end is None or time.time() < end):
                self.apply(silent)
                halt.wait(half)
                self.revert(silent)
                if end is not None and time.time() >= end:
                    break
                halt.wait(half)
            return
        self.apply(f)
        if end is None:
            return
        halt.wait(max(0.0, end - time.time()))
        if f in self.active:
            self.revert(f)

    def isolate_leader(self, f, end, halt):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "analysis"))
        from detector import decode_extra
        me = open(os.path.join(self.a.out, "address")).read().strip().lower()
        url = f"http://{wg_ip(self.a.rank)}:8545"
        silent = dict(f, type="silent")
        done = set()
        while not halt.is_set() and (end is None or time.time() < end):
            try:
                b = rpc(url, "eth_getBlockByNumber", ["latest", False])
                vals, _ = decode_extra(b["extraData"])
                nxt = vals[(vals.index(b["miner"].lower()) + 1) % len(vals)]
                h = int(b["number"], 16) + 1
            except Exception:
                halt.wait(0.5)
                continue
            if nxt == me and h not in done:
                done.add(h)
                self.apply(silent)
                halt.wait(f.get("hold_s", 12))
                self.revert(silent)
            halt.wait(0.25)

    def revert_all(self):
        for f in list(self.active):
            try:
                self.revert(f)
            except Exception as exc:
                print(f"[faults] revert failed: {exc}", flush=True)
        sh("sudo", "iptables", "-F", CHAIN)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--rank", type=int, required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--start-file", required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.config) as f:
        cfg = json.load(f)
    faults = [dict(f, id=i) for i, f in enumerate(cfg.get("faults", []))]
    # Faults placed by pattern (position in the proposer order) get their ranks from the
    # driver, which publishes them in the start file (run/driver.py, resolve_patterns).
    by_pattern = any(f.get("pattern") for f in faults)
    if not by_pattern and not any(a.rank in f.get("ranks", []) for f in faults):
        print("[faults] no faults for this rank", flush=True)
        return
    with open(a.mesh) as f:
        mesh = json.load(f)
    halt = threading.Event()

    def stop(*_):
        halt.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not os.path.exists(a.start_file) and not halt.is_set():
        time.sleep(0.5)
    if halt.is_set():
        return
    with open(a.start_file) as f:
        start = json.load(f)
    t0 = start["t0"]
    for f in faults:
        if f.get("pattern"):
            f["ranks"] = start.get("faults", {}).get(str(f["id"]), [])
    mine = [f for f in faults if a.rank in f.get("ranks", [])]
    if not mine:
        print("[faults] no faults for this rank", flush=True)
        return
    ex = Executor(a, cfg, mesh)
    for f in mine:
        if f["type"] == "clock_skew":
            ex.record("configured", f, offset_s=f["offset_s"])
    threads = [threading.Thread(target=ex.run_fault, args=(f, t0, halt), daemon=True)
               for f in mine if f["type"] != "clock_skew"]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads) and not halt.is_set():
        time.sleep(0.5)
    halt.wait()                       # keep running until node.sh stops us
    ex.revert_all()


if __name__ == "__main__":
    sys.exit(main())
