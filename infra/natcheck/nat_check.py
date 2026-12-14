#!/usr/bin/env python3
"""nat-check: can GitHub-hosted runners reach each other directly over UDP?

GitHub-only replacement for the Tailscale coordination server:
  * discovery  -- public STUN servers (no account) give the NAT-mapped address;
  * signalling -- every node writes its mapped address to branch `nat-signal`
                  of this repository through GITHUB_TOKEN and polls for peers;
  * traversal  -- simultaneous UDP sends from the same socket (hole punching).
Env: N, IDX, RUN_KEY, GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA, OUT.
"""
import base64
import json
import os
import random
import socket
import statistics
import struct
import sys
import time
import urllib.error
import urllib.request

PORT = 51820
STUN_SERVERS = [("stun.l.google.com", 19302), ("stun1.l.google.com", 19302),
                ("stun.cloudflare.com", 3478)]
BRANCH = "nat-signal"
MAGIC = 0x2112A442
TAG = b"NC"

N, IDX = int(os.environ["N"]), int(os.environ["IDX"])
RUN_KEY, REPO = os.environ["RUN_KEY"], os.environ["GITHUB_REPOSITORY"]
TOKEN, OUT = os.environ["GITHUB_TOKEN"], os.environ.get("OUT", "out")


def log(msg):
    print(f"[{time.strftime('%H:%M:%S', time.gmtime())} n{IDX}] {msg}", flush=True)


# ------------------------------------------------------------------- STUN

def parse_stun(data, txid):
    if len(data) < 20:
        return None
    mtype, mlen, cookie = struct.unpack("!HHI", data[:8])
    if mtype != 0x0101 or cookie != MAGIC or data[8:20] != txid:
        return None
    pos, mapped = 20, None
    while pos + 4 <= min(len(data), 20 + mlen):
        atype, alen = struct.unpack("!HH", data[pos:pos + 4])
        val = data[pos + 4:pos + 4 + alen]
        if atype in (0x0020, 0x8020) and len(val) >= 8 and val[1] == 1:
            port = struct.unpack("!H", val[2:4])[0] ^ (MAGIC >> 16)
            ip = socket.inet_ntoa(bytes(b ^ m for b, m in zip(val[4:8], struct.pack("!I", MAGIC))))
            return ip, port
        if atype == 0x0001 and len(val) >= 8 and val[1] == 1:
            mapped = socket.inet_ntoa(val[4:8]), struct.unpack("!H", val[2:4])[0]
        pos += 4 + alen + (-alen % 4)
    return mapped


def stun(sock, server, timeout=2.0):
    try:
        addr = (socket.gethostbyname(server[0]), server[1])
    except OSError:
        return None
    txid = os.urandom(12)
    msg = struct.pack("!HHI", 0x0001, 0, MAGIC) + txid
    for _ in range(3):
        sock.sendto(msg, addr)
        deadline = time.time() + timeout
        while time.time() < deadline:
            sock.settimeout(max(0.05, deadline - time.time()))
            try:
                data, _src = sock.recvfrom(2048)
            except socket.timeout:
                break
            r = parse_stun(data, txid)
            if r:
                return {"server": f"{server[0]}:{server[1]}", "server_ip": addr[0],
                        "ip": r[0], "port": r[1]}
    return None


# ------------------------------------------------------ signalling via repo

def gh(method, path, body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}{path}",
        data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return 0, None


def ensure_branch():
    st, _ = gh("GET", f"/git/ref/heads/{BRANCH}")
    if st == 200:
        return
    st, _ = gh("POST", "/git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": os.environ["GITHUB_SHA"]})
    if st not in (201, 422):          # 422: created concurrently by a peer
        sys.exit(f"cannot create branch {BRANCH}: HTTP {st}")


def publish(info):
    path = f"/contents/runs/{RUN_KEY}/n{IDX}.json"
    content = base64.b64encode(json.dumps(info).encode()).decode()
    for _ in range(30):
        st, _ = gh("PUT", path, {"message": f"nat-check {RUN_KEY} n{IDX}",
                                 "content": content, "branch": BRANCH})
        if st in (200, 201):
            return
        time.sleep(random.uniform(1, 3))     # 409: concurrent commit on the branch
    sys.exit("cannot publish signalling record")


def read_peers():
    st, items = gh("GET", f"/contents/runs/{RUN_KEY}?ref={BRANCH}")
    if st != 200 or not isinstance(items, list) or len(items) < N:
        return None
    peers = {}
    for it in items:
        st, f = gh("GET", f"/contents/{it['path']}?ref={BRANCH}")
        if st != 200:
            return None
        rec = json.loads(base64.b64decode(f["content"]))
        peers[rec["idx"]] = rec
    return peers if len(peers) == N else None


def wait_for_peers(sock, timeout=900):
    deadline, last_keepalive = time.time() + timeout, 0.0
    while time.time() < deadline:
        if time.time() - last_keepalive > 15:       # keep the NAT mapping alive
            stun(sock, STUN_SERVERS[0])
            last_keepalive = time.time()
        peers = read_peers()
        if peers:
            return peers
        time.sleep(3)
    sys.exit("timeout waiting for peers")


# --------------------------------------------------------------- traversal

def punch(sock, peers, duration=60.0, interval=0.2):
    targets = {i: (p["ip"], p["port"]) for i, p in peers.items() if i != IDX and p.get("ip")}
    stats = {i: {"rx_ping": 0, "rx_pong": 0, "rtt_ms": [], "first_rx_s": None,
                 "observed_src": None} for i in targets}
    t0, seq, next_send = time.time(), 0, 0.0
    sock.settimeout(0.05)
    while time.time() - t0 < duration:
        now = time.time()
        if now >= next_send:
            for i, addr in targets.items():
                msg = {"t": "ping", "from": IDX, "seq": seq, "ts": now}
                sock.sendto(TAG + json.dumps(msg).encode(), addr)
            seq += 1
            next_send = now + interval
        try:
            data, src = sock.recvfrom(2048)
        except socket.timeout:
            continue
        except OSError:
            continue
        if not data.startswith(TAG):
            continue
        try:
            msg = json.loads(data[len(TAG):])
        except ValueError:
            continue
        i = msg.get("from")
        if i not in stats:
            continue
        s = stats[i]
        if s["first_rx_s"] is None:
            s["first_rx_s"] = round(time.time() - t0, 2)
        s["observed_src"] = f"{src[0]}:{src[1]}"
        if msg["t"] == "ping":
            s["rx_ping"] += 1
            reply = {"t": "pong", "from": IDX, "ts": msg["ts"]}
            sock.sendto(TAG + json.dumps(reply).encode(), src)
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


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        return s.getsockname()[0]
    finally:
        s.close()


def azure_location():
    req = urllib.request.Request(
        "http://169.254.169.254/metadata/instance/compute?api-version=2021-02-01",
        headers={"Metadata": "true"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            c = json.loads(r.read())
            return {"location": c.get("location"), "vmSize": c.get("vmSize")}
    except Exception:
        return None


def main():
    os.makedirs(OUT, exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PORT))
    res = {"idx": IDX, "n": N, "local_ip": local_ip(), "local_port": PORT,
           "azure": azure_location()}
    maps = [m for m in (stun(sock, s) for s in STUN_SERVERS) if m]
    res["stun"] = maps
    if not maps:
        res["mapping"] = "no_stun_reply"
    elif len({(m["ip"], m["port"]) for m in maps}) == 1:
        res["mapping"] = "endpoint_independent"
    else:
        res["mapping"] = "endpoint_dependent"
    res["port_preserved"] = bool(maps) and maps[0]["port"] == PORT
    log(f"mapping={res['mapping']} stun={[(m['ip'], m['port']) for m in maps]}")

    ensure_branch()
    publish({"idx": IDX, "ip": maps[0]["ip"] if maps else None,
             "port": maps[0]["port"] if maps else None, "mapping": res["mapping"]})
    t_wait = time.time()
    peers = wait_for_peers(sock)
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
