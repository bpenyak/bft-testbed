"""Ledger-level counter (M6) and the step pass rule (M2-M3).

BlockPoller follows one validator over JSON-RPC and records every block with the
local time it was first seen. Committed throughput of a window uses block header
timestamps: transactions in the blocks of the window, excluding the first block,
divided by the time between the first and the last block. Latency of a transaction
is the time between sending and first seeing the block that includes it.
"""
import json
import math
import threading
import time
import urllib.request


def rpc(url, method, params=None, timeout=5):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params or []}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.loads(r.read())
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply["result"]


class BlockPoller(threading.Thread):
    """Polls eth_blockNumber every `interval` s; keeps tx hash -> block number."""

    def __init__(self, url, out_path, interval=0.1):
        super().__init__(daemon=True)
        self.url, self.interval = url, interval
        self.out = open(out_path, "a")
        self.lock = threading.Lock()
        self.blocks = {}          # number -> record (without hashes)
        self.tx_block = {}        # hash -> block number
        self.last = 0
        self.errors = 0
        self._halt = threading.Event()

    def run(self):
        while not self._halt.is_set():
            try:
                head = int(rpc(self.url, "eth_blockNumber"), 16)
                for b in range(self.last + 1, head + 1):
                    blk = rpc(self.url, "eth_getBlockByNumber", [hex(b), False])
                    seen = time.time()
                    rec = {"number": b, "timestamp": int(blk["timestamp"], 16), "t_seen": seen,
                           "tx": len(blk["transactions"]), "miner": blk["miner"].lower(),
                           "gas_used": int(blk["gasUsed"], 16), "gas_limit": int(blk["gasLimit"], 16),
                           "extra_data": blk["extraData"], "size": int(blk.get("size", "0x0"), 16)}
                    with self.lock:
                        self.blocks[b] = rec
                        for h in blk["transactions"]:
                            self.tx_block[h.lower()] = b
                        self.last = b
                    self.out.write(json.dumps(rec) + "\n")
                self.out.flush()
            except Exception:
                self.errors += 1
            self._halt.wait(self.interval)

    def stop(self):
        self._halt.set()
        self.join(timeout=10)
        self.out.close()

    def head(self):
        with self.lock:
            return self.last

    def prune_before(self, number):
        """Forget hashes of blocks below `number` (memory bound on long runs)."""
        with self.lock:
            drop = [h for h, b in self.tx_block.items() if b < number]
            for h in drop:
                del self.tx_block[h]


def committed_tps(blocks, t0, t1):
    """Committed throughput from blocks with header timestamp in [t0, t1]."""
    win = sorted((b for b in blocks if t0 <= b["timestamp"] <= t1), key=lambda b: b["number"])
    if len(win) < 2 or win[-1]["timestamp"] == win[0]["timestamp"]:
        return None, len(win)
    txs = sum(b["tx"] for b in win[1:])
    return txs / (win[-1]["timestamp"] - win[0]["timestamp"]), len(win)


def percentile(values, q):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return s[lo]
    # inf - inf is NaN; a p95 that sits on never-included txs is infinite, not missing.
    if not math.isfinite(s[lo]) or not math.isfinite(s[hi]):
        return math.inf
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def evaluate_step(lam, window, blocks, submissions, rule):
    """Two pass rules for one step (decision D10).

    cap  (capacity, enters NNLS/LCB): committed >= ratio * offered, rejects <= max, and
         the queue is stationary: p95 of the second half of the window exceeds p95 of
         the first half by at most `stationarity_slack_s` (one block period).
    L5   (operational): committed >= ratio * offered, rejects <= max, p95 <= limit.
    submissions: dicts with t_send, ok (accepted by RPC), block (int or None), gen_drop.
    A transaction sent in the window and never included counts with infinite latency.
    """
    t0, t1 = window
    tps, nblocks = committed_tps(blocks, t0, t1)
    t_seen = {b["number"]: b["t_seen"] for b in blocks}
    sent = [s for s in submissions if t0 <= s["t_send"] <= t1 and not s.get("gen_drop")]
    rejected = [s for s in sent if not s["ok"]]
    # Explicit JSON-RPC errors are admission limits (`reject`); timeouts and broken
    # connections mean the node is overloaded, which is a capacity failure.
    transport = [s for s in rejected if s.get("transport")]
    explicit_share = (len(rejected) - len(transport)) / len(sent) if sent else None
    transport_share = len(transport) / len(sent) if sent else None
    lat = []
    for s in sent:
        if not s["ok"]:
            continue
        b = s.get("block")
        lat.append(t_seen[b] - s["t_send"] if b is not None and b in t_seen else math.inf)
    p95 = percentile(lat, 0.95)
    reject_share = len(rejected) / len(sent) if sent else None
    # Compare with the rate actually offered in the window: a Poisson count over W s
    # deviates from lambda by sqrt(lambda/W) (1.8 % at lambda=100, W=30 s). Whether the
    # offered rate itself matches lambda is the generator gate (offered_within_4sigma).
    offered = sum(1 for s in sent if s["ok"]) / (t1 - t0)
    sigma = math.sqrt(lam / (t1 - t0))
    ok_committed = tps is not None and tps >= rule["committed_ratio_min"] * offered
    ok_latency = p95 is not None and p95 <= rule["p95_latency_max_s"]
    ok_reject = explicit_share is not None and explicit_share <= rule["reject_share_max"]
    ok_transport = transport_share is not None and transport_share <= rule["reject_share_max"]
    mid = (t0 + t1) / 2
    accepted = [s for s in sent if s["ok"]]
    p95_first = percentile([x for s, x in zip(accepted, lat) if s["t_send"] <= mid], 0.95)
    p95_second = percentile([x for s, x in zip(accepted, lat) if s["t_send"] > mid], 0.95)
    # Infinite half-window p95 means that half never included its transactions.
    # Inf <= Inf + slack is true in IEEE arithmetic, so a stopped queue would
    # otherwise look stationary (e9_n10_k3#4 fine retry at lambda 2375).
    ok_stationary = (p95_first is not None and p95_second is not None
                     and math.isfinite(p95_first) and math.isfinite(p95_second)
                     and p95_second <= p95_first + rule["stationarity_slack_s"])
    # Above capacity the open-loop backlog grows, so latency fails together with the
    # committed / stationarity criteria; the cause is then `capacity`.
    if not ok_reject:
        reason_cap = "reject"
    elif not (ok_committed and ok_stationary and ok_transport):
        reason_cap = "capacity"
    else:
        reason_cap = None
    if reason_cap:
        reason = reason_cap
    elif not ok_latency:
        reason = "latency"
    else:
        reason = None
    win_blocks = [b for b in blocks if t0 <= b["timestamp"] <= t1]
    return {
        "lambda": lam, "window": [t0, t1], "blocks": nblocks, "committed_tps": tps,
        "offered_tps": offered, "committed_ratio": tps / offered if tps and offered else None,
        "offered_within_4sigma": abs(offered - lam) <= 4 * sigma,
        "sent": len(sent), "rejected": len(rejected), "reject_share": reject_share,
        "reject_explicit_share": explicit_share, "transport_fail_share": transport_share,
        "gen_drops": sum(1 for s in submissions if t0 <= s["t_send"] <= t1 and s.get("gen_drop")),
        "latency_p50_s": percentile(lat, 0.5), "latency_p95_s": p95,
        "not_included": sum(1 for x in lat if x == math.inf),
        "max_gas_fraction": max((b["gas_used"] / b["gas_limit"] for b in win_blocks if b["gas_limit"]),
                                default=None),
        "latency_p95_first_half_s": p95_first, "latency_p95_second_half_s": p95_second,
        "committed_ok": ok_committed, "stationary": ok_stationary,
        "pass_cap": reason_cap is None, "fail_reason_cap": reason_cap,
        "pass_l5": reason is None, "fail_reason_l5": reason,
        "strict_m3": reason == "capacity" and ok_latency,
    }
