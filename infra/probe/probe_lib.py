#!/usr/bin/env python3
"""E0_probe helpers: one subcommand per call from node.sh.

Environment: N, IDX, SHARE, OUT. $SHARE/peers.json (rank -> WireGuard address) is
written by infra/net/mesh.py. Every node serves $SHARE over HTTP on its WireGuard
address (port 8000); only public material is placed there (node addresses, public
keys, genesis, barrier flags). Private keys never leave the node.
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


def peers_path():
    return os.path.join(env("SHARE"), "peers.json")


def load_peers():
    with open(peers_path()) as f:
        return {int(k): v for k, v in json.load(f).items()}


def http_get(ip, path, timeout=5):
    with urllib.request.urlopen(f"http://{ip}:{HTTP_PORT}/{path}", timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------------ subcommands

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
        check_abort(peers, me)
        if time.time() > deadline:
            sys.exit(f"barrier {a.name}: timeout waiting for {sorted(pending)}")
        time.sleep(1)
    log(f"barrier {a.name} passed")


_last_abort_check = [0.0]


def check_abort(peers, me, every=10):
    """Exit if any peer has raised flags/abort (it failed and stays up briefly)."""
    if time.time() - _last_abort_check[0] < every:
        return
    _last_abort_check[0] = time.time()
    for i, ip in peers.items():
        if i == me:
            continue
        try:
            http_get(ip, "flags/abort", timeout=2)
        except Exception:
            continue
        sys.exit(f"node {i} aborted the run")


def cmd_fetch(a):
    """Download `path` from node `idx` into `out`, retrying until it exists."""
    peers = load_peers()
    ip, me = peers[a.idx], int(os.environ.get("IDX", "-1"))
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
            check_abort(peers, me)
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
        "job": os.environ.get("JOB_IDX"),
        "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu_model": lscpu.get("Model name"),
        "cpus": os.cpu_count(),
        "lscpu": lscpu,
        "mem_gib": round(mem_kb / 1048576, 2),
        "kernel": platform.release(),
        "os": text(["bash", "-c", ". /etc/os-release && echo $PRETTY_NAME"]),
        "docker": text(["docker", "version", "--format", "{{.Server.Version}}"]),
        "wireguard": text(["wg", "--version"]),
        "ntp_synchronized": text(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]),
        "runner_name": os.environ.get("RUNNER_NAME"),
        "image_os": os.environ.get("ImageOS"),
        "image_version": os.environ.get("ImageVersion"),
    }
    json.dump(info, sys.stdout, indent=2)


def cmd_fault_probe(a):
    """Level-1 fault tooling (D4) besides netem; netem itself is exercised by the
    RTT equalisation in infra/net/mesh.py (gate G2)."""
    res = {}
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


def validator_count(a):
    """Validators are ranks 0..k-1; further mesh nodes (load generator) are not."""
    return a.validators if a.validators else int(env("N"))


def cmd_validators(a):
    """Coordinator: validator list for `besu rlp encode --type=QBFT_EXTRA_DATA`."""
    with open(a.out, "w") as f:
        json.dump(read_addresses(a.collected, validator_count(a)), f)


def cmd_genesis(a):
    """Coordinator: build QBFT genesis and static-nodes from node shares."""
    share, n = env("SHARE"), validator_count(a)
    peers = load_peers()
    alloc = {}
    if a.alloc:
        with open(a.alloc) as f:
            alloc = json.load(f)
    addrs = read_addresses(a.collected, n)
    enodes = []
    for i in range(a.nodes or n):            # validators + standby full nodes (E7)
        with open(os.path.join(a.collected, f"n{i}", "key.pub")) as f:
            pub = f.read().strip().lower().removeprefix("0x")
        enodes.append(f"enode://{pub}@{peers[i]}:30303")
    with open(a.extra_data) as f:
        extra = f.read().strip()
    consensus = getattr(a, "consensus", "qbft") or "qbft"
    if consensus not in ("qbft", "ibft2"):
        raise SystemExit(f"unsupported consensus {consensus}")
    if a.contract and consensus != "qbft":
        raise SystemExit("validator contract genesis is QBFT only")
    genesis = {
        "config": {
            "chainId": 1337,
            "berlinBlock": 0,
            "londonBlock": 0,
            "zeroBaseFee": True,
            consensus: {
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
        "alloc": alloc,
        "extraData": extra if extra.startswith("0x") else "0x" + extra,
    }
    if a.contract:
        # Validator set from a contract from block 0 (E7 actuation A1); extraData then
        # carries an empty validator list.
        with open(a.contract) as f:
            c = json.load(f)
        genesis["config"][consensus]["validatorcontractaddress"] = c["address"]
        alloc[c["address"]] = {"balance": "0x0", "code": c["code"],
                                                  "storage": c["storage"]}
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
    p = sub.add_parser("ip"); p.add_argument("idx", type=int, nargs="?")
    p.set_defaults(fn=cmd_ip)
    p = sub.add_parser("barrier"); p.add_argument("name")
    p.add_argument("--timeout", type=int, default=900); p.set_defaults(fn=cmd_barrier)
    p = sub.add_parser("fetch"); p.add_argument("idx", type=int); p.add_argument("path")
    p.add_argument("out"); p.add_argument("--timeout", type=int, default=900)
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("env-info"); p.set_defaults(fn=cmd_env_info)
    p = sub.add_parser("fault-probe"); p.set_defaults(fn=cmd_fault_probe)
    p = sub.add_parser("validators"); p.add_argument("--collected", required=True)
    p.add_argument("--out", required=True); p.add_argument("--validators", type=int)
    p.set_defaults(fn=cmd_validators)
    p = sub.add_parser("genesis"); p.add_argument("--collected", required=True)
    p.add_argument("--extra-data", required=True); p.add_argument("--validators", type=int)
    p.add_argument("--alloc", help="JSON {address: {balance}} for pre-funded senders")
    p.add_argument("--nodes", type=int, help="Besu nodes in static-nodes (default: validators)")
    p.add_argument("--contract", help="JSON {address, code, storage}: validator contract")
    p.add_argument("--block-period", type=int, default=2)
    p.add_argument("--request-timeout", type=int, default=10)
    p.add_argument("--consensus", choices=("qbft", "ibft2"), default="qbft")
    p.set_defaults(fn=cmd_genesis)
    p = sub.add_parser("besu-wait"); p.add_argument("--min-blocks", type=int, default=30)
    p.add_argument("--timeout", type=int, default=600); p.set_defaults(fn=cmd_besu_wait)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
