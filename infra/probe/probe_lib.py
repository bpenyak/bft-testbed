#!/usr/bin/env python3
"""E0_probe helpers: one subcommand per call from node.sh.

Environment: N, IDX, RUN_TAG, SHARE, OUT. Every node serves $SHARE over HTTP on
its tailnet address (port 8000); only public material is placed there (node
addresses, public keys, genesis, barrier flags). Private keys never leave the node.
"""
import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
import urllib.request

HTTP_PORT = 8000


def env(name):
    value = os.environ.get(name)
    if value is None:
        sys.exit(f"probe_lib: environment variable {name} is not set")
    return value


def log(msg):
    print(f"[{time.strftime('%H:%M:%S', time.gmtime())} n{os.environ.get('IDX', '?')}] {msg}",
          file=sys.stderr, flush=True)


def run(cmd, check=False, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check:
            raise
        return 127, "", str(exc)
    if check and p.returncode != 0:
        raise RuntimeError(f"{cmd} failed: {p.stderr.strip()}")
    return p.returncode, p.stdout, p.stderr


def ipv4(addrs):
    for a in addrs or []:
        if ":" not in a:
            return a
    return None


def ts_status():
    return json.loads(subprocess.check_output(["tailscale", "status", "--json"], text=True))


def node_index(peer, tag):
    """Index from a hostname like '<tag>-n2'; checks HostName and the DNS name."""
    prefix = f"{tag}-n".lower()
    names = [peer.get("HostName", ""), (peer.get("DNSName") or "").split(".")[0]]
    for name in names:
        name = name.lower()
        if name.startswith(prefix) and name[len(prefix):].isdigit():
            return int(name[len(prefix):])
    return None


def peers_path():
    return os.path.join(env("SHARE"), "peers.json")


def load_peers():
    with open(peers_path()) as f:
        return {int(k): v for k, v in json.load(f).items()}


def http_get(ip, path, timeout=5):
    with urllib.request.urlopen(f"http://{ip}:{HTTP_PORT}/{path}", timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------------ subcommands

def cmd_peers(a):
    """Wait until all N nodes of this run are online in the tailnet."""
    tag, n = env("RUN_TAG"), int(env("N"))
    deadline = time.time() + a.timeout
    while True:
        st = ts_status()
        found = {}
        me = node_index(st["Self"], tag)
        if me is not None:
            found[me] = ipv4(st["Self"]["TailscaleIPs"])
        for p in (st.get("Peer") or {}).values():
            i = node_index(p, tag)
            if i is not None and p.get("Online", True):
                found[i] = ipv4(p.get("TailscaleIPs"))
        if len(found) == n and all(found.values()):
            with open(peers_path(), "w") as f:
                json.dump({str(k): v for k, v in sorted(found.items())}, f)
            log(f"all {n} nodes online: {found}")
            return
        if time.time() > deadline:
            sys.exit(f"peers: timeout, found {sorted(found)} of {n}")
        time.sleep(5)


def cmd_ip(a):
    peers = load_peers()
    print(peers[int(env("IDX")) if a.idx is None else a.idx])


def cmd_barrier(a):
    """Raise flag `name` and wait until every node has raised it."""
    share, me = env("SHARE"), int(env("IDX"))
    os.makedirs(os.path.join(share, "flags"), exist_ok=True)
    open(os.path.join(share, "flags", a.name), "w").close()
    peers = load_peers()
    pending = {i for i in peers if i != me}
    deadline = time.time() + a.timeout
    while pending:
        for i in list(pending):
            try:
                http_get(peers[i], f"flags/{a.name}", timeout=3)
                pending.discard(i)
            except Exception:
                pass
        if not pending:
            break
        if time.time() > deadline:
            sys.exit(f"barrier {a.name}: timeout waiting for {sorted(pending)}")
        time.sleep(1)
    log(f"barrier {a.name} passed")


def cmd_fetch(a):
    """Download `path` from node `idx` into `out`, retrying until it exists."""
    ip = load_peers()[a.idx]
    deadline = time.time() + a.timeout
    while True:
        try:
            data = http_get(ip, a.path)
            with open(a.out, "wb") as f:
                f.write(data)
            return
        except Exception:
            if time.time() > deadline:
                sys.exit(f"fetch {a.path} from n{a.idx}: timeout")
            time.sleep(2)


def cmd_env_info(a):
    def text(cmd):
        return run(cmd)[1].strip()

    lscpu = {}
    for line in text(["lscpu"]).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            lscpu[k.strip()] = v.strip()
    mem_kb = 0
    try:
        with open("/proc/meminfo") as f:
            mem_kb = int(re.search(r"MemTotal:\s+(\d+)", f.read()).group(1))
    except Exception:
        pass
    info = {
        "idx": int(env("IDX")),
        "run_tag": env("RUN_TAG"),
        "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu_model": lscpu.get("Model name"),
        "cpus": os.cpu_count(),
        "lscpu": lscpu,
        "mem_gib": round(mem_kb / 1048576, 2),
        "kernel": platform.release(),
        "os": text(["bash", "-c", ". /etc/os-release && echo $PRETTY_NAME"]),
        "docker": text(["docker", "version", "--format", "{{.Server.Version}}"]),
        "tailscale": text(["tailscale", "version"]).splitlines()[:1],
        "ntp_synchronized": text(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]),
        "runner_name": os.environ.get("RUNNER_NAME"),
        "image_os": os.environ.get("ImageOS"),
        "image_version": os.environ.get("ImageVersion"),
    }
    json.dump(info, sys.stdout, indent=2)


def ping_rtt(ip, count=10):
    code, out, _ = run(["ping", "-c", str(count), "-i", "0.2", "-q", ip], timeout=60)
    m = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
    if code != 0 or not m:
        return None
    return {"min": float(m.group(1)), "avg": float(m.group(2)),
            "max": float(m.group(3)), "mdev": float(m.group(4))}


def cmd_fault_probe(a):
    """Check level-1 fault tooling (D4) on this runner. Applies netem to tailscale0
    for a few seconds, so node.sh runs it in an exclusive barrier slot."""
    res = {"peer_ip": a.peer_ip}
    res["modprobe_sch_netem"] = run(["sudo", "modprobe", "sch_netem"])[0] == 0
    res["rtt_before"] = ping_rtt(a.peer_ip)
    add = run(["sudo", "tc", "qdisc", "add", "dev", "tailscale0", "root",
               "netem", "delay", f"{a.delay_ms}ms"])
    res["netem_add_rc"], res["netem_add_err"] = add[0], add[2].strip()
    res["rtt_with_netem"] = ping_rtt(a.peer_ip) if add[0] == 0 else None
    run(["sudo", "tc", "qdisc", "del", "dev", "tailscale0", "root"])
    res["rtt_after"] = ping_rtt(a.peer_ip)
    if res["rtt_before"] and res["rtt_with_netem"]:
        res["netem_added_ms"] = round(res["rtt_with_netem"]["avg"] - res["rtt_before"]["avg"], 2)
    else:
        res["netem_added_ms"] = None
    res["netem_delay_requested_ms"] = a.delay_ms
    res["iptables"] = run(["sudo", "iptables", "-L", "-n"])[0] == 0
    res["nft"] = run(["sudo", "nft", "list", "ruleset"])[0] == 0
    res["faketime"] = run(["bash", "-c", "command -v faketime"])[0] == 0
    if res["faketime"]:
        out = run(["faketime", "-f", "+5s", "date", "+%s"])[1].strip()
        res["faketime_offset_s"] = (int(out) - int(time.time())) if out.isdigit() else None
    json.dump(res, sys.stdout, indent=2)


def read_addresses(collected, n):
    addrs = []
    for i in range(n):
        with open(os.path.join(collected, f"n{i}", "address")) as f:
            addrs.append(f.read().strip().lower().removeprefix("0x"))
    return addrs


def cmd_validators(a):
    """Coordinator: validator list for `besu rlp encode --type=QBFT_EXTRA_DATA`."""
    with open(a.out, "w") as f:
        json.dump(read_addresses(a.collected, int(env("N"))), f)


def cmd_genesis(a):
    """Coordinator (node 0): build QBFT genesis and static-nodes from node shares."""
    share, n = env("SHARE"), int(env("N"))
    peers = load_peers()
    addrs = read_addresses(a.collected, n)
    enodes = []
    for i in range(n):
        with open(os.path.join(a.collected, f"n{i}", "key.pub")) as f:
            pub = f.read().strip().lower().removeprefix("0x")
        enodes.append(f"enode://{pub}@{peers[i]}:30303")
    with open(a.extra_data) as f:
        extra = f.read().strip()
    genesis = {
        "config": {
            "chainId": 1337,
            "berlinBlock": 0,
            "londonBlock": 0,
            "zeroBaseFee": True,
            "qbft": {
                "blockperiodseconds": a.block_period,
                "epochlength": 30000,
                "requesttimeoutseconds": a.request_timeout,
            },
        },
        "nonce": "0x0",
        "timestamp": hex(int(time.time())),
        "gasLimit": "0x1fffffffffffff",
        "difficulty": "0x1",
        "mixHash": "0x63746963616c2062797a616e74696e65206661756c7420746f6c6572616e6365",
        "coinbase": "0x0000000000000000000000000000000000000000",
        "alloc": {},
        "extraData": extra if extra.startswith("0x") else "0x" + extra,
    }
    with open(os.path.join(share, "genesis.json"), "w") as f:
        json.dump(genesis, f, indent=2)
    with open(os.path.join(share, "static-nodes.json"), "w") as f:
        json.dump(enodes, f, indent=2)
    with open(os.path.join(share, "validators.json"), "w") as f:
        json.dump(addrs, f)
    log(f"genesis for {n} validators written")


def rpc(method, params=None, url="http://127.0.0.1:8545"):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params or []}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        reply = json.loads(r.read())
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply["result"]


def cmd_besu_wait(a):
    """Wait until the local node has >= min_blocks blocks; report chain health."""
    n = int(env("N"))
    res = {"min_blocks": a.min_blocks, "expected_peers": n - 1}
    t0 = time.time()
    height, peers = 0, 0
    while time.time() - t0 < a.timeout:
        try:
            height = int(rpc("eth_blockNumber"), 16)
            peers = int(rpc("net_peerCount"), 16)
        except Exception:
            pass
        if height >= a.min_blocks:
            break
        time.sleep(2)
    res["seconds_waited"] = round(time.time() - t0, 1)
    res["height"], res["peers"] = height, peers
    try:
        res["validators"] = rpc("qbft_getValidatorsByBlockNumber", ["latest"])
    except Exception as exc:
        res["validators"], res["validators_error"] = [], str(exc)
    stamps = []
    for b in range(1, height + 1):
        try:
            stamps.append(int(rpc("eth_getBlockByNumber", [hex(b), False])["timestamp"], 16))
        except Exception:
            break
    gaps = [y - x for x, y in zip(stamps, stamps[1:])]
    res["block_interval_median_s"] = statistics.median(gaps) if gaps else None
    res["block_interval_max_s"] = max(gaps) if gaps else None
    res["pass"] = (height >= a.min_blocks and peers == n - 1 and len(res["validators"]) == n)
    json.dump(res, sys.stdout, indent=2)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("peers"); p.add_argument("--timeout", type=int, default=1200)
    p.set_defaults(fn=cmd_peers)
    p = sub.add_parser("ip"); p.add_argument("idx", type=int, nargs="?")
    p.set_defaults(fn=cmd_ip)
    p = sub.add_parser("barrier"); p.add_argument("name")
    p.add_argument("--timeout", type=int, default=900); p.set_defaults(fn=cmd_barrier)
    p = sub.add_parser("fetch"); p.add_argument("idx", type=int); p.add_argument("path")
    p.add_argument("out"); p.add_argument("--timeout", type=int, default=900)
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("env-info"); p.set_defaults(fn=cmd_env_info)
    p = sub.add_parser("fault-probe"); p.add_argument("--peer-ip", required=True)
    p.add_argument("--delay-ms", type=int, default=50); p.set_defaults(fn=cmd_fault_probe)
    p = sub.add_parser("validators"); p.add_argument("--collected", required=True)
    p.add_argument("--out", required=True); p.set_defaults(fn=cmd_validators)
    p = sub.add_parser("genesis"); p.add_argument("--collected", required=True)
    p.add_argument("--extra-data", required=True)
    p.add_argument("--block-period", type=int, default=2)
    p.add_argument("--request-timeout", type=int, default=10)
    p.set_defaults(fn=cmd_genesis)
    p = sub.add_parser("besu-wait"); p.add_argument("--min-blocks", type=int, default=30)
    p.add_argument("--timeout", type=int, default=600); p.set_defaults(fn=cmd_besu_wait)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
