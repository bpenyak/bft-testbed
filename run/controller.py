#!/usr/bin/env python3
"""E7 adaptive controller (decision D1) on the generator node.

Rule (3) of the Uzhhorod paper with its parameters unchanged:
    PROTECT   if B(t) > tau                                    (override, immediate)
    NORMAL    if mode == PROTECT and t - t_last >= max(T_min, restore_holdoff_s)
              and conf > conf_min
    otherwise the previous mode.
B(t) = mean X_i over the current validator set (analysis/detector.py: own missed
proposer slots over the last w epochs of dt s, X_i = 1[miss share >= theta]);
conf = share of the last w epochs with B <= tau.
DEGRADE (logged): no block for 3 request timeouts, i.e. more than f validators lost;
the contract cannot be updated without blocks, so no actuation is attempted.

Actuation A1: PROTECT replaces the flagged validators by healthy standby nodes through
setValidators() of the validator contract; NORMAL restores the original validators
that are healthy again (RPC: head within 2 blocks, enough peers). `actuation: shadow`
logs decisions only. Every decision goes to switches.jsonl; validator sets per height
to valsets.jsonl.
"""
import json
import os
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "analysis"))
sys.path.insert(0, HERE)
from detector import indicators, slots  # noqa: E402


def rpc(url, method, params=(), timeout=3):
    req = urllib.request.Request(url, data=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.loads(r.read())
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply["result"]


class Controller(threading.Thread):
    def __init__(self, cfg, poller, node_urls, addresses, observer, out_dir):
        super().__init__(daemon=True)
        a = cfg["adaptive"]
        self.tau, self.t_min = a.get("tau", 0.14), a.get("t_min_s", 20)
        self.holdoff = a.get("restore_holdoff_s", 0)
        self.conf_min, self.w = a.get("conf_min", 0.70), a.get("w", 6)
        self.dt, self.theta = a.get("dt_s", 10), a.get("theta", 0.5)
        self.shadow = a.get("actuation", "contract") == "shadow"
        self.period = cfg["besu"]["block_period_s"]
        self.rt = cfg["besu"]["request_timeout_s"]
        self.seed, self.n = cfg["seed"], cfg["n"]
        self.f = (self.n - 1) // 3
        self.poller, self.observer = poller, observer
        self.node_urls = node_urls                       # address -> RPC url (all Besu nodes)
        self.original = [x.lower() for x in addresses[:self.n]]
        self.valsets = {}                                # height -> sorted validators
        self.mode, self.t_last, self.hist = "NORMAL", None, []
        self.pending = None                              # (target set, t_decision, tx hash)
        self.nonce = 0
        self.sw = open(os.path.join(out_dir, "switches.jsonl"), "a")
        self.vs = open(os.path.join(out_dir, "valsets.jsonl"), "a")
        self._halt = threading.Event()
        self.errors = 0

    def stop(self):
        self._halt.set()

    def log(self, **rec):
        rec["t"] = time.time()
        self.sw.write(json.dumps(rec) + "\n")
        self.sw.flush()
        print(f"[controller] {json.dumps(rec)}", flush=True)

    # -- chain state ---------------------------------------------------------
    def vals_at(self, h):
        if h not in self.valsets:
            v = sorted(x.lower() for x in rpc(self.observer, "qbft_getValidatorsByBlockNumber",
                                              [hex(h)]))
            prev = self.valsets.get(h - 1)
            self.valsets[h] = v
            if v != prev:
                self.vs.write(json.dumps({"height": h, "validators": v}) + "\n")
                self.vs.flush()
        return self.valsets[h]

    def healthy(self, addr, head):
        url = self.node_urls.get(addr)
        if not url:
            return False
        try:
            h = int(rpc(url, "eth_blockNumber", timeout=2), 16)
            peers = int(rpc(url, "net_peerCount", timeout=2), 16)
        except Exception:
            return False
        return head - h <= 2 and peers >= len(self.node_urls) // 2

    def actuate(self, target, reason, head):
        if self.shadow:
            self.log(event="actuation_skipped", reason=reason, target=target)
            return
        from contract import set_validators_tx
        try:
            from contract import admin_address
            self.nonce = max(self.nonce, int(rpc(self.observer, "eth_getTransactionCount",
                                                 [admin_address(self.seed), "pending"]), 16))
            raw = set_validators_tx(self.seed, self.nonce, target)
            h = rpc(self.observer, "eth_sendRawTransaction", [raw])
            self.nonce += 1
            self.pending = (sorted(target), time.time(), h)
            self.log(event="actuation_sent", reason=reason, target=sorted(target), tx=h,
                     head=head)
        except Exception as exc:
            self.errors += 1
            self.log(event="actuation_failed", reason=reason, error=str(exc)[:200])

    # -- one epoch -----------------------------------------------------------
    def epoch(self):
        now = time.time()
        with self.poller.lock:
            blocks = sorted(self.poller.blocks.values(), key=lambda b: b["number"])
        if len(blocks) < 2:
            return
        head = blocks[-1]["number"]
        recent = [b for b in blocks if b["timestamp"] > now - (self.w + 2) * self.dt]
        if len(recent) < 2:
            recent = blocks[-2:]
        for b in recent:
            self.vals_at(b["number"])
        cur = self.vals_at(head)
        if self.pending and cur == self.pending[0]:
            self.log(event="actuation_effective", target=cur, height=head,
                     latency_s=round(now - self.pending[1], 3), tx=self.pending[2])
            self.pending = None
        sl, _ = slots(recent, self.period, self.rt, vals_at=self.vals_at)
        ep = indicators(sl, cur, now - self.dt, now, self.dt, self.w, self.theta)
        if not ep:
            return
        X, score = ep[-1]["X"], ep[-1]["score"]
        B = sum(X[a] for a in cur) / len(cur)
        self.hist = (self.hist + [B <= self.tau])[-self.w:]
        conf = sum(self.hist) / len(self.hist)
        stalled = now - blocks[-1]["timestamp"] > 3 * self.rt
        flagged = sorted(a for a in cur if X[a])
        prev = self.mode
        if stalled:
            new = "DEGRADE"
        elif B > self.tau:
            new = "PROTECT"
        elif self.mode != "NORMAL" and (self.t_last is None or now - self.t_last >= max(self.t_min, self.holdoff)) \
                and conf > self.conf_min:
            new = "NORMAL"
        else:
            new = self.mode
        if new != prev:
            self.mode, self.t_last = new, now
            self.log(event="switch", frm=prev, to=new, B=round(B, 4), conf=round(conf, 3),
                     flagged=flagged, head=head)
        self.log(event="epoch", B=round(B, 4), conf=round(conf, 3), mode=self.mode,
                 flagged=flagged, head=head, stalled=stalled, validators=cur,
                 score={a[:10]: s for a, s in score.items() if s})
        if self.pending or stalled:
            return
        if new == "PROTECT" and flagged:
            pool = [a for a in self.node_urls if a not in cur and self.healthy(a, head)]
            target = [a for a in cur if a not in flagged]
            repl = pool[:len(flagged)]
            if repl:
                target += repl
                self.actuate(target, "protect", head)
        elif new == "NORMAL" and sorted(cur) != sorted(self.original):
            back = [a for a in self.original if a not in cur and self.healthy(a, head)]
            standby_in = [a for a in cur if a not in self.original]
            k = min(len(back), len(standby_in))
            if k:
                target = [a for a in cur if a not in standby_in[:k]] + back[:k]
                self.actuate(target, "restore", head)

    def run(self):
        self.log(event="start", mode=self.mode, tau=self.tau, t_min=self.t_min,
                 restore_holdoff_s=self.holdoff,
                 conf_min=self.conf_min, w=self.w, dt=self.dt, theta=self.theta,
                 shadow=self.shadow, original=self.original)
        nxt = time.time() + self.dt
        while not self._halt.wait(max(0.0, nxt - time.time())):
            nxt += self.dt
            try:
                self.epoch()
            except Exception as exc:
                self.errors += 1
                print(f"[controller] epoch error: {exc!r}", flush=True)
        self.log(event="stop", mode=self.mode, errors=self.errors)
