#!/usr/bin/env python3
"""nat-check: can GitHub-hosted runners reach each other directly over UDP?

Rendezvous through infra/net/rendezvous.py (STUN + repo signalling on branch
`nat-signal`), then simultaneous UDP sends from the same socket (hole punching).
Env: N, IDX + rendezvous.py variables, OUT.
"""
import json
import os
import socket
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "net"))
from rendezvous import PORT, STUN_SERVERS, Signal, azure_metadata, discover, local_ip, log, stun  # noqa: E402

TAG = b"NC"
N, IDX = int(os.environ["N"]), int(os.environ["IDX"])
OUT = os.environ.get("OUT", "out")


def punch(sock, peers, duration=60.0, interval=0.2):
    targets = {i: (p["ip"], p["port"]) for i, p in peers.items() if i != IDX and p.get("ip")}
    stats = {i: {"rx_ping": 0, "rx_pong": 0, "rtt_ms": [], "first_rx_s": None,
                 "observed_src": None} for i in targets}
    t0, seq, next_send = time.time(), 0, 0.0
    sock.settimeout(0.05)
    while time.time() - t0 < duration:
        now = time.time()
        if now >= next_send:
            for addr in targets.values():
                msg = {"t": "ping", "from": IDX, "seq": seq, "ts": now}
                sock.sendto(TAG + json.dumps(msg).encode(), addr)
            seq += 1
            next_send = now + interval
        try:
            data, src = sock.recvfrom(2048)
        except OSError:
            continue
        if not data.startswith(TAG):
            continue
        try:
            msg = json.loads(data[len(TAG):])
        except ValueError:
            continue
        s = stats.get(msg.get("from"))
        if s is None:
            continue
        if s["first_rx_s"] is None:
            s["first_rx_s"] = round(time.time() - t0, 2)
        s["observed_src"] = f"{src[0]}:{src[1]}"
        if msg["t"] == "ping":
            s["rx_ping"] += 1
            sock.sendto(TAG + json.dumps({"t": "pong", "from": IDX, "ts": msg["ts"]}).encode(), src)
        elif msg["t"] == "pong":
            s["rx_pong"] += 1
            s["rtt_ms"].append((time.time() - msg["ts"]) * 1000)
    pairs = {}
    for i, s in stats.items():
        r = s.pop("rtt_ms")
        s["rtt_median_ms"] = round(statistics.median(r), 3) if r else None
        s["rtt_p95_ms"] = round(sorted(r)[int(0.95 * (len(r) - 1))], 3) if r else None
        s["sent"] = seq
        s["direct"] = s["rx_pong"] > 0
        pairs[str(i)] = s
    return pairs


def main():
    os.makedirs(OUT, exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PORT))
    res = {"idx": IDX, "n": N, "local_ip": local_ip(), "local_port": PORT,
           "azure": azure_metadata()}
    maps, res["mapping"] = discover(sock)
    res["stun"] = maps
    res["port_preserved"] = bool(maps) and maps[0]["port"] == PORT
    log(f"mapping={res['mapping']} stun={[(m['ip'], m['port']) for m in maps]}")

    sig = Signal("nat-signal")
    sig.publish(f"n{IDX}", {"idx": IDX, "ip": maps[0]["ip"] if maps else None,
                            "port": maps[0]["port"] if maps else None,
                            "mapping": res["mapping"]})
    t_wait = time.time()
    records = sig.wait(N, keepalive_sock=sock)
    peers = {r["idx"]: r for r in records.values()}
    res["wait_for_peers_s"] = round(time.time() - t_wait, 1)
    res["peers"] = {str(k): v for k, v in sorted(peers.items())}
    log("all peers registered, punching")
    res["pairs"] = punch(sock, peers)
    res["stun_after"] = stun(sock, STUN_SERVERS[0])
    with open(os.path.join(OUT, "nat.json"), "w") as f:
        json.dump(res, f, indent=2)
    log(json.dumps({k: v["direct"] for k, v in res["pairs"].items()}))


if __name__ == "__main__":
    main()
