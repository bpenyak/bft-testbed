"""Rendezvous without third-party accounts (decision D2a).

* discovery  -- public STUN servers give the NAT-mapped UDP address of a socket;
* signalling -- records are committed to a branch of this repository through
                GITHUB_TOKEN; every node polls until all records are present.
Only public material goes through the branch (mapped addresses, public keys,
runner metadata); the branch is deleted at the end of the workflow.
Env: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA, RUN_KEY.
"""
import base64
import json
import os
import random
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

PORT = 51820
STUN_SERVERS = [("stun.l.google.com", 19302), ("stun1.l.google.com", 19302),
                ("stun.cloudflare.com", 3478)]
MAGIC = 0x2112A442


def log(msg):
    tag = os.environ.get("IDX", os.environ.get("JOB_IDX", "?"))
    print(f"[{time.strftime('%H:%M:%S', time.gmtime())} n{tag}] {msg}", file=sys.stderr, flush=True)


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


def discover(sock):
    """Mapped addresses from all STUN servers and the NAT mapping class."""
    maps = [m for m in (stun(sock, s) for s in STUN_SERVERS) if m]
    if not maps:
        mapping = "no_stun_reply"
    elif len({(m["ip"], m["port"]) for m in maps}) == 1:
        mapping = "endpoint_independent"
    else:
        mapping = "endpoint_dependent"
    return maps, mapping


# --------------------------------------------------------- runner metadata

def azure_metadata():
    req = urllib.request.Request(
        "http://169.254.169.254/metadata/instance/compute?api-version=2021-02-01",
        headers={"Metadata": "true"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            c = json.loads(r.read())
            return {"location": c.get("location"), "vmSize": c.get("vmSize")}
    except Exception:
        return None


def cpu_model():
    try:
        out = subprocess.run(["lscpu"], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if line.startswith("Model name:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        return s.getsockname()[0]
    finally:
        s.close()


# ------------------------------------------------------ signalling via repo

class Signal:
    def __init__(self, branch):
        self.branch = branch
        self.repo = os.environ["GITHUB_REPOSITORY"]
        self.token = os.environ["GITHUB_TOKEN"]
        self.run_key = os.environ["RUN_KEY"]

    def _gh(self, method, path, body=None):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{self.repo}{path}",
            data=None if body is None else json.dumps(body).encode(), method=method,
            headers={"Authorization": f"Bearer {self.token}",
                     "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:
            return 0, None

    def _ensure_branch(self):
        st, _ = self._gh("GET", f"/git/ref/heads/{self.branch}")
        if st == 200:
            return
        st, _ = self._gh("POST", "/git/refs", {"ref": f"refs/heads/{self.branch}",
                                               "sha": os.environ["GITHUB_SHA"]})
        if st not in (201, 422):      # 422: created concurrently by a peer
            sys.exit(f"cannot create branch {self.branch}: HTTP {st}")

    def publish(self, name, record):
        self._ensure_branch()
        path = f"/contents/runs/{self.run_key}/{name}.json"
        content = base64.b64encode(json.dumps(record).encode()).decode()
        for _ in range(30):
            st, _ = self._gh("PUT", path, {"message": f"{self.run_key} {name}",
                                           "content": content, "branch": self.branch})
            if st in (200, 201):
                return
            time.sleep(random.uniform(1, 3))   # 409: concurrent commit on the branch
        sys.exit("cannot publish signalling record")

    def create(self, name, record):
        """Create runs/<key>/<name>.json only if absent; True if this call created it."""
        self._ensure_branch()
        path = f"/contents/runs/{self.run_key}/{name}.json"
        content = base64.b64encode(json.dumps(record).encode()).decode()
        for _ in range(10):
            st, _ = self._gh("PUT", path, {"message": f"{self.run_key} {name}",
                                           "content": content, "branch": self.branch})
            if st in (200, 201):
                return True
            if st == 422:                      # exists (no sha supplied)
                return False
            time.sleep(random.uniform(1, 3))   # 409: concurrent commit on the branch
        return False

    def read(self, name):
        st, f = self._gh("GET", f"/contents/runs/{self.run_key}/{name}.json?ref={self.branch}")
        if st != 200:
            return None
        return json.loads(base64.b64decode(f["content"]))

    def poll(self):
        """(job records present so far, selection or None); records are immutable, so cached."""
        cache = self.__dict__.setdefault("_cache", {})
        st, items = self._gh("GET", f"/contents/runs/{self.run_key}?ref={self.branch}")
        if st != 200 or not isinstance(items, list):
            return {r: v for r, v in cache.items() if r.startswith("j")}, None
        names = {it["name"].removesuffix(".json"): it["path"] for it in items}
        for name, path in names.items():
            if name not in cache:
                st, f = self._gh("GET", f"/contents/{path}?ref={self.branch}")
                if st == 200:
                    cache[name] = json.loads(base64.b64decode(f["content"]))
        return ({r: v for r, v in cache.items() if r.startswith("j")},
                cache.get("selection"))

    def read_all(self, n):
        st, items = self._gh("GET", f"/contents/runs/{self.run_key}?ref={self.branch}")
        if st != 200 or not isinstance(items, list) or len(items) < n:
            return None
        records = {}
        for it in items:
            st, f = self._gh("GET", f"/contents/{it['path']}?ref={self.branch}")
            if st != 200:
                return None
            records[it["name"].removesuffix(".json")] = json.loads(base64.b64decode(f["content"]))
        return records if len(records) >= n else None

    def wait(self, n, keepalive_sock=None, timeout=900):
        """Poll until n records exist; STUN keepalive holds the NAT mapping meanwhile."""
        deadline, last = time.time() + timeout, 0.0
        while time.time() < deadline:
            if keepalive_sock is not None and time.time() - last > 15:
                stun(keepalive_sock, STUN_SERVERS[0])
                last = time.time()
            records = self.read_all(n)
            if records:
                return records
            time.sleep(3)
        sys.exit(f"timeout waiting for {n} signalling records")
