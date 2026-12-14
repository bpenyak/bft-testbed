#!/usr/bin/env python3
"""Per-validator resource accounting (E2, M8, M10).

Every second: CPU time of the Besu process (utime+stime from /proc/<pid>/stat, in
clock ticks), system CPU counters, and byte/packet counters of nftables rules on wg0
for P2P (tcp 30303) and JSON-RPC (tcp 8545), separately in and out. Every 10 s:
a full snapshot of the Besu Prometheus metrics (gzip, one member per snapshot).
Per-block values are derived later by aligning with blocks.jsonl.
Usage: resources.py --container besu --out DIR  (runs until SIGTERM)
"""
import argparse
import csv
import gzip
import json
import os
import signal
import subprocess
import time
import urllib.request

TABLE = "tbacct"
RULES = [("p2p_in", "iifname wg0 tcp dport 30303"), ("p2p_out", "oifname wg0 tcp sport 30303"),
         ("p2p_in_c", "iifname wg0 tcp sport 30303"), ("p2p_out_c", "oifname wg0 tcp dport 30303"),
         ("rpc_in", "iifname wg0 tcp dport 8545"), ("rpc_out", "oifname wg0 tcp sport 8545")]
# p2p_* : connections accepted by this node; p2p_*_c : connections it initiated.


def sh(*args):
    return subprocess.run(args, capture_output=True, text=True)


def setup_nft():
    sh("sudo", "nft", "delete", "table", "inet", TABLE)
    sh("sudo", "nft", "add", "table", "inet", TABLE)
    for chain, hook in (("in", "input"), ("out", "output")):
        sh("sudo", "nft", "add", "chain", "inet", TABLE, chain,
           f"{{ type filter hook {hook} priority -150 ; policy accept ; }}")
    for name, match in RULES:
        chain = "in" if "iifname" in match else "out"
        sh("sudo", "nft", "add", "rule", "inet", TABLE, chain, *match.split(),
           "counter", "comment", f'"{name}"')


def read_nft():
    p = sh("sudo", "nft", "-j", "list", "table", "inet", TABLE)
    res = {}
    try:
        for item in json.loads(p.stdout)["nftables"]:
            rule = item.get("rule")
            if not rule:
                continue
            name = rule.get("comment")
            for e in rule["expr"]:
                if "counter" in e:
                    res[name] = (e["counter"]["bytes"], e["counter"]["packets"])
    except (ValueError, KeyError):
        pass
    return res


def container_pid(name):
    p = sh("docker", "inspect", "-f", "{{.State.Pid}}", name)
    try:
        pid = int(p.stdout.strip())
        return pid if pid > 0 else None
    except ValueError:
        return None


def proc_cpu(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])       # utime + stime
    except (OSError, IndexError, ValueError):
        return None


def sys_cpu():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    return sum(v), v[3] + v[4]


def scrape(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.read()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default="besu")
    ap.add_argument("--out", required=True)
    ap.add_argument("--metrics-url", default="http://127.0.0.1:9545/metrics")
    ap.add_argument("--metrics-every", type=int, default=10)
    a = ap.parse_args()

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    setup_nft()
    ticks = os.sysconf("SC_CLK_TCK")
    names = [n for n, _ in RULES]
    with open(os.path.join(a.out, "resources.csv"), "w", newline="") as f, \
            open(os.path.join(a.out, "metrics.prom.gz"), "ab") as mf:
        w = csv.writer(f)
        w.writerow(["t", "besu_cpu_ticks", "clk_tck", "sys_total", "sys_idle"]
                   + [f"{n}_{k}" for n in names for k in ("bytes", "pkts")])
        pid, k = None, 0
        while running:
            t = time.time()
            if pid is None or not os.path.exists(f"/proc/{pid}"):
                pid = container_pid(a.container)
            cpu = proc_cpu(pid) if pid else None
            tot, idle = sys_cpu()
            nft = read_nft()
            row = [f"{t:.3f}", "" if cpu is None else cpu, ticks, tot, idle]
            for n in names:
                b, p = nft.get(n, ("", ""))
                row += [b, p]
            w.writerow(row)
            f.flush()
            if k % a.metrics_every == 0:
                body = scrape(a.metrics_url)
                if body:
                    mf.write(gzip.compress(f"# TS {t:.3f}\n".encode() + body))
                    mf.flush()
            k += 1
            time.sleep(max(0.0, 1.0 - (time.time() - t)))
    sh("sudo", "nft", "delete", "table", "inet", TABLE)


if __name__ == "__main__":
    main()
