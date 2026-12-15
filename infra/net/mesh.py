#!/usr/bin/env python3
"""Testbed network on GitHub-hosted runners only (decision D2a).

  up        STUN + repo signalling; select `need` eligible runners (Azure, NAT with
            endpoint-independent mapping); build a WireGuard full mesh on wg0
            (10.77.0.<rank+1>); check reachability; measure baseline RTT.
            Exit 0: selected; exit 3: spare, not selected; exit 1: failure.
  equalize  per-peer netem delay on wg0 so that every pair has RTT = target
            (each side adds (target - baseline) / 2 on its egress).
  verify    measure final RTT to every peer; pass if within tolerance.

Env: JOB_IDX, JOBS, OUT, SHARE + rendezvous.py variables.
Writes $OUT/mesh.json, $OUT/rank, $OUT/rtt_final.json, $SHARE/peers.json.
The WireGuard private key is created by root in /etc/wireguard and never printed.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rendezvous import PORT, Signal, azure_metadata, cpu_model, discover, local_ip, log  # noqa: E402

SUBNET = "10.77.0"
BRANCH = os.environ.get("SIGNAL_BRANCH", "mesh-signal")   # per run when runs overlap


def env(name):
    v = os.environ.get(name)
    if v is None:
        sys.exit(f"mesh: {name} is not set")
    return v


def sudo(*args, check=True, input_text=None):
    p = subprocess.run(["sudo", *args], capture_output=True, text=True, input=input_text)
    if check and p.returncode != 0:
        sys.exit(f"mesh: {' '.join(args)} failed: {p.stderr.strip()}")
    return p


def wg_ip(rank):
    return f"{SUBNET}.{rank + 1}"


def ping_avg(ip, count=20):
    p = subprocess.run(["ping", "-c", str(count), "-i", "0.2", "-q", ip],
                       capture_output=True, text=True)
    m = re.search(r"= [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms", p.stdout)
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)


def state_path():
    return os.path.join(env("OUT"), "mesh.json")


def load_state():
    with open(state_path()) as f:
        return json.load(f)


def save_state(state):
    with open(state_path(), "w") as f:
        json.dump(state, f, indent=2)


def cmd_up(a):
    job, jobs = int(env("JOB_IDX")), int(env("JOBS"))
    os.makedirs(env("OUT"), exist_ok=True)
    os.makedirs(env("SHARE"), exist_ok=True)

    # wg may only read keys from /etc/wireguard (AppArmor on the runner image).
    key_path = "/etc/wireguard/wg0.key"
    sudo("sh", "-c", f"mkdir -p /etc/wireguard && umask 077 && wg genkey > {key_path}")
    pub = sudo("sh", "-c", f"wg pubkey < {key_path}").stdout.strip()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PORT))
    maps, mapping = discover(sock)
    rec = {"job": job, "ip": maps[0]["ip"] if maps else None,
           "port": maps[0]["port"] if maps else None, "mapping": mapping,
           "azure": azure_metadata(), "cpu_model": cpu_model(), "local_ip": local_ip(),
           "wg_pub": pub}
    log(f"mapping={mapping} azure={rec['azure']}")
    sig = Signal(BRANCH)
    sig.publish(f"j{job}", rec)
    # The first node that sees `need` eligible records fixes the selection (atomic
    # create); jobs that start later become spares, so nobody waits for all jobs.
    deadline, last_ka, sel = time.time() + a.timeout_signal, 0.0, None
    while time.time() < deadline:
        if time.time() - last_ka > 15:
            from rendezvous import STUN_SERVERS, stun
            stun(sock, STUN_SERVERS[0])
            last_ka = time.time()
        records, sel = sig.poll()
        if sel:
            break
        elig = sorted(r["job"] for r in records.values()
                      if r["mapping"] == "endpoint_independent" and r["azure"] and r["ip"])
        if len(elig) >= a.need:
            sig.create("selection", {"selected": elig[:a.need],
                                     "records": {str(r["job"]): r for r in records.values()}})
            continue
        if len(records) >= jobs:
            break                              # everybody arrived, not enough eligible
        time.sleep(5)
    sock.close()        # WireGuard takes over the same port and NAT mapping

    if sel:
        by_job = {int(j): r for j, r in sel["records"].items()}
        selected = sel["selected"]
    else:
        by_job = {r["job"]: r for r in sig.poll()[0].values()}
        selected = []
    eligible = sorted(j for j, r in by_job.items()
                      if r["mapping"] == "endpoint_independent" and r["azure"] and r["ip"])
    state = {"job": job, "jobs": jobs, "need": a.need, "records": by_job,
             "eligible": eligible, "selected": selected, "rank": -1}
    if len(selected) < a.need:
        save_state(state)
        log(f"only {len(eligible)} eligible runners, need {a.need}: run invalid")
        sys.exit(1)
    if job not in selected:
        save_state(state)
        open(os.path.join(env("OUT"), "rank"), "w").write("-1")
        log("spare runner, not selected")
        sys.exit(3)
    rank = selected.index(job)
    state["rank"] = rank

    sudo("ip", "link", "add", "wg0", "type", "wireguard")
    sudo("wg", "set", "wg0", "listen-port", str(PORT), "private-key", key_path)
    sudo("ip", "addr", "add", f"{wg_ip(rank)}/24", "dev", "wg0")
    sudo("ip", "link", "set", "wg0", "mtu", "1380", "up")
    peers = {}
    for r, j in enumerate(selected):
        if j == job:
            continue
        p = by_job[j]
        sudo("wg", "set", "wg0", "peer", p["wg_pub"], "endpoint", f"{p['ip']}:{p['port']}",
             "allowed-ips", f"{wg_ip(r)}/32", "persistent-keepalive", "5")
        peers[r] = wg_ip(r)

    reachable, deadline = {r: False for r in peers}, time.time() + a.timeout
    while not all(reachable.values()) and time.time() < deadline:
        for r, ip in peers.items():
            if not reachable[r]:
                reachable[r] = subprocess.run(["ping", "-c", "1", "-W", "1", ip],
                                              capture_output=True).returncode == 0
    state["reachable"] = {str(r): v for r, v in reachable.items()}
    state["wg_ip"] = wg_ip(rank)

    with open(os.path.join(env("SHARE"), "peers.json"), "w") as f:
        json.dump({str(r): wg_ip(r) for r in range(a.need)}, f)
    open(os.path.join(env("OUT"), "rank"), "w").write(str(rank))

    baseline = {}
    for r, ip in peers.items():
        avg, mdev = ping_avg(ip) if reachable[r] else (None, None)
        baseline[str(r)] = {"rtt_avg_ms": avg, "rtt_mdev_ms": mdev}
    state["baseline"] = baseline
    save_state(state)
    log(f"rank {rank}, reachable {sum(reachable.values())}/{len(peers)}")
    sys.exit(0 if all(reachable.values()) else 1)


def cmd_equalize(a):
    state = load_state()
    sudo("tc", "qdisc", "del", "dev", "wg0", "root", check=False)
    sudo("tc", "qdisc", "add", "dev", "wg0", "root", "handle", "1:", "htb", "default", "999")
    sudo("tc", "class", "add", "dev", "wg0", "parent", "1:", "classid", "1:999",
         "htb", "rate", "10gbit")
    delays = {}
    for r, b in state["baseline"].items():
        rtt = b["rtt_avg_ms"]
        d = max(0.0, (a.target_rtt - rtt) / 2) if rtt is not None else None
        delays[r] = round(d, 3) if d is not None else None
        if d is None:
            continue
        cls = 10 + int(r)
        sudo("tc", "class", "add", "dev", "wg0", "parent", "1:", "classid", f"1:{cls}",
             "htb", "rate", "10gbit")
        sudo("tc", "qdisc", "add", "dev", "wg0", "parent", f"1:{cls}", "handle", f"{cls}:",
             "netem", "delay", f"{d:.3f}ms", "limit", "100000")
        sudo("tc", "filter", "add", "dev", "wg0", "protocol", "ip", "parent", "1:", "prio", "1",
             "u32", "match", "ip", "dst", f"{wg_ip(int(r))}/32", "flowid", f"1:{cls}")
    state["target_rtt_ms"], state["egress_delay_ms"] = a.target_rtt, delays
    state["over_target"] = [r for r, b in state["baseline"].items()
                            if b["rtt_avg_ms"] is not None and b["rtt_avg_ms"] > a.target_rtt]
    save_state(state)
    log(f"egress delays {delays}")


def cmd_verify(a):
    state = load_state()
    final = {}
    for r in state["baseline"]:
        avg, mdev = ping_avg(wg_ip(int(r)))
        final[r] = {"baseline_ms": state["baseline"][r]["rtt_avg_ms"],
                    "egress_delay_ms": state.get("egress_delay_ms", {}).get(r),
                    "rtt_avg_ms": avg, "rtt_mdev_ms": mdev,
                    "within_tolerance": avg is not None and abs(avg - a.target_rtt) <= a.tolerance}
    res = {"target_rtt_ms": a.target_rtt, "tolerance_ms": a.tolerance, "peers": final,
           "pass": all(v["within_tolerance"] for v in final.values())}
    with open(os.path.join(env("OUT"), "rtt_final.json"), "w") as f:
        json.dump(res, f, indent=2)
    log(f"final RTT pass={res['pass']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("up"); p.add_argument("--need", type=int, required=True)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--timeout-signal", type=int, default=900); p.set_defaults(fn=cmd_up)
    p = sub.add_parser("equalize"); p.add_argument("--target-rtt", type=float, required=True)
    p.set_defaults(fn=cmd_equalize)
    p = sub.add_parser("verify"); p.add_argument("--target-rtt", type=float, required=True)
    p.add_argument("--tolerance", type=float, default=5.0); p.set_defaults(fn=cmd_verify)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
