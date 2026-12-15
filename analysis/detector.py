#!/usr/bin/env python3
"""E6: per-validator fault indicator X_i from the chain itself (no node instrumentation).

QBFT (Besu 24.12) chooses the proposer of round r at height h as
    validators[(idx(proposer(h-1)) + 1 + r) mod n]          (validators sorted),
and stores the round of the committed block in extraData = RLP[vanity, validators,
vote, round, seals]. A block committed in round r > 0 therefore names the proposers of
rounds 0..r-1 that failed to get a block accepted ("missed slots"). Round j ends
request_timeout * (2^(j+1) - 1) s after the block period expires.

Per validator i and epoch e (length dt), over the last w epochs:
    m_i = missed own slots, s_i = own slots (missed + committed),
    score_i = m_i / s_i,  X_i = 1[score_i >= theta]   (no own slot: X_i = 0).
B_hat(e) = mean_i X_i  (Definition 2 of the Uzhhorod paper).
Ground truth: a validator is faulty in epoch e if a fault on its rank is active at the
epoch end (faults.jsonl apply/revert events).

Usage: detector.py <run dir containing run-job-*> [--dt 10 --w 6 --theta 0.5] -> JSON
"""
import argparse
import glob
import gzip
import json
import os

try:
    from Crypto.Hash import keccak
except ImportError:          # only needed for runs recorded before `address` files existed
    keccak = None


# ---------------------------------------------------------------- RLP / extraData
def _rlp_item(b, i):
    p = b[i]
    if p < 0x80:
        return b[i:i + 1], i + 1
    if p < 0xb8:
        n = p - 0x80
        return b[i + 1:i + 1 + n], i + 1 + n
    if p < 0xc0:
        ln = p - 0xb7
        n = int.from_bytes(b[i + 1:i + 1 + ln], "big")
        return b[i + 1 + ln:i + 1 + ln + n], i + 1 + ln + n
    if p < 0xf8:
        n, j = p - 0xc0, i + 1
    else:
        ln = p - 0xf7
        n, j = int.from_bytes(b[i + 1:i + 1 + ln], "big"), i + 1 + ln
    out, end = [], j + n
    while j < end:
        x, j = _rlp_item(b, j)
        out.append(x)
    return out, end


def decode_extra(hexstr):
    """-> (validators as 0x-lowercase addresses, round)."""
    items, _ = _rlp_item(bytes.fromhex(hexstr[2:]), 0)
    validators = ["0x" + v.hex() for v in items[1]]
    rnd = items[3]
    rnd = int.from_bytes(rnd, "big") if isinstance(rnd, bytes) else 0
    return validators, rnd


# ---------------------------------------------------------------- slots
def proposer_base(vals, prev_proposer):
    """Index such that round r is proposed by vals[(base + 1 + r) % n]; a previous
    proposer outside the set continues from the next greater address (Besu)."""
    if prev_proposer in vals:
        return vals.index(prev_proposer)
    return sum(1 for v in vals if v < prev_proposer) - 1


def slots(blocks, period, request_timeout, vals_at=None):
    """Own proposer slots: dicts {t, addr, height, round, missed}. vals_at(height) gives
    the validator set after a height when it is not in extraData (contract mode)."""
    out, prev, consistent, checked = [], None, 0, 0
    for b in sorted(blocks, key=lambda x: x["number"]):
        vals, rnd = decode_extra(b["extra_data"])
        if vals_at is not None:
            # qbft_getValidatorsByBlockNumber(h) is the set that validates h + 1
            vals = sorted(v.lower() for v in vals_at(b["number"] - 1) or [])
        miner = b["miner"].lower()
        if prev is not None and vals:
            n = len(vals)
            base = proposer_base(vals, prev["miner"].lower())
            t0 = prev["timestamp"] + period
            for j in range(rnd):
                out.append({"t": t0 + request_timeout * (2 ** (j + 1) - 1),
                            "addr": vals[(base + 1 + j) % n], "height": b["number"],
                            "round": j, "missed": True})
            checked += 1
            consistent += vals[(base + 1 + rnd) % n] == miner
        out.append({"t": b["timestamp"], "addr": miner, "height": b["number"],
                    "round": rnd, "missed": False})
        prev = b
    return out, (consistent / checked if checked else None)


def fault_intervals(fault_events):
    """rank -> list of (t_apply, t_revert, type)."""
    open_, out = {}, {}
    for ev in sorted(fault_events, key=lambda e: e["t"]):
        key = (ev["rank"], ev["id"])
        if ev["event"] == "configured":          # clock skew: active for the whole run
            out.setdefault(ev["rank"], []).append((float("-inf"), float("inf"), ev["type"]))
        elif ev["event"] == "apply":
            open_[key] = (ev["t"], ev["type"])
        elif ev["event"] == "revert" and key in open_:
            t0, typ = open_.pop(key)
            out.setdefault(ev["rank"], []).append((t0, ev["t"], typ))
    for (rank, _), (t0, typ) in open_.items():
        out.setdefault(rank, []).append((t0, float("inf"), typ))
    return out


def indicators(slot_list, validators, t_start, t_end, dt=10.0, w=6, theta=0.5):
    """Epoch table: [{e, t_end, X: {addr: 0/1}, score: {addr: float|None}}]."""
    epochs, k = [], 0
    while t_start + (k + 1) * dt <= t_end:
        te = t_start + (k + 1) * dt
        lo = te - w * dt
        win = [s for s in slot_list if lo < s["t"] <= te]
        X, score = {}, {}
        for a in validators:
            own = [s for s in win if s["addr"] == a]
            if own:
                score[a] = sum(s["missed"] for s in own) / len(own)
                X[a] = int(score[a] >= theta)
            else:
                score[a], X[a] = None, 0
        epochs.append({"e": k, "t_end": te, "X": X, "score": score,
                       "B_hat": sum(X.values()) / len(validators)})
        k += 1
    return epochs


def auc(pos, neg):
    """Mann-Whitney AUC with ties counted 1/2."""
    if not pos or not neg:
        return None
    allv = sorted([(v, 1) for v in pos] + [(v, 0) for v in neg])
    ranks, i = {}, 0
    rsum = 0.0
    while i < len(allv):
        j = i
        while j < len(allv) and allv[j][0] == allv[i][0]:
            j += 1
        r = (i + j + 1) / 2
        rsum += r * sum(1 for x in allv[i:j] if x[1] == 1)
        i = j
    return (rsum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


# ---------------------------------------------------------------- run loader
def _jlines(path):
    op = gzip.open if path.endswith(".gz") else open
    if not os.path.exists(path):
        return []
    with op(path, "rt") as f:
        return [json.loads(x) for x in f if x.strip()]


def _addr_from_pub(pub_hex):
    h = keccak.new(digest_bits=256)
    h.update(bytes.fromhex(pub_hex))
    return "0x" + h.hexdigest()[-40:]


def load_run(run_dir):
    jobs = sorted(glob.glob(os.path.join(run_dir, "run-job-*")))
    rank_addr, faults, gen = {}, [], None
    for d in jobs:
        rp = os.path.join(d, "rank")
        rank = int(open(rp).read().strip()) if os.path.exists(rp) else -1
        if rank < 0:
            continue
        role = open(os.path.join(d, "role")).read().strip() if os.path.exists(
            os.path.join(d, "role")) else ""
        if role == "generator":
            gen = d
        ap = os.path.join(d, "address")
        if os.path.exists(ap):
            rank_addr[rank] = open(ap).read().strip().lower()
        faults += _jlines(os.path.join(d, "faults.jsonl"))
    if gen is None:
        raise SystemExit(f"{run_dir}: no generator job")
    cfg = json.load(open(os.path.join(gen, "config.json")))
    if not rank_addr and keccak is not None:       # older runs: static-nodes order = rank
        enodes = json.load(open(os.path.join(gen, "static-nodes.json")))
        for e in enodes:
            pub, host = e[len("enode://"):].split("@")
            rank = int(host.split(":")[0].split(".")[-1]) - 1
            rank_addr[rank] = _addr_from_pub(pub)
    blocks = _jlines(os.path.join(gen, "blocks.jsonl"))
    return cfg, blocks, rank_addr, faults


def analyse(run_dir, dt=10.0, w=6, theta=0.5, settle_s=None):
    cfg, blocks, rank_addr, faults = load_run(run_dir)
    period = cfg["besu"]["block_period_s"]
    rt = cfg["besu"]["request_timeout_s"]
    sl, consistency = slots(blocks, period, rt)
    validators = decode_extra(blocks[-1]["extra_data"])[0]
    addr_rank = {a: r for r, a in rank_addr.items()}
    iv = fault_intervals(faults)
    t_start = blocks[0]["timestamp"] + (w * dt if settle_s is None else settle_s)
    epochs = indicators(sl, validators, blocks[0]["timestamp"], blocks[-1]["timestamp"],
                        dt, w, theta)
    samples = []                                   # (epoch, addr, faulty, X, score, type)
    for ep in epochs:
        if ep["t_end"] < t_start:
            continue
        for a in validators:
            r = addr_rank.get(a)
            act = [x for x in iv.get(r, []) if x[0] <= ep["t_end"] < x[1]]
            edges = [t for x in iv.get(r, []) for t in x[:2]]
            samples.append({"e": ep["e"], "t": ep["t_end"], "addr": a, "rank": r,
                            "faulty": bool(act), "type": act[0][2] if act else None,
                            "transition": any(ep["t_end"] - w * dt < t <= ep["t_end"]
                                              for t in edges),
                            "X": ep["X"][a], "score": ep["score"][a]})
    delays = []                                    # apply -> first X_i = 1 of that validator
    for r, lst in iv.items():
        a = rank_addr.get(r)
        for t0, t1, typ in lst:
            if t0 == float("-inf"):
                continue
            hit = [ep["t_end"] for ep in epochs if t0 <= ep["t_end"] < t1 + w * dt
                   and ep["X"].get(a)]
            delays.append({"rank": r, "type": typ, "duration": t1 - t0,
                           "delay": (hit[0] - t0) if hit else None})
    return {"run": os.path.basename(os.path.normpath(run_dir)), "config": cfg.get("name"),
            "detection_delays": delays,
            "n": len(validators), "dt": dt, "w": w, "theta": theta,
            "proposer_formula_consistency": consistency,
            "missed_slots": sum(s["missed"] for s in sl),
            "epochs": [{k: ep[k] for k in ("e", "t_end", "B_hat")} for ep in epochs],
            "samples": samples, "mapped_validators": len(addr_rank)}


def rates(samples, steady=True):
    """p_d, p_f, AUC (score None -> 0), rho among honest validators. steady: drop
    samples within w*dt after a fault edge of that validator (window inertia)."""
    if steady:
        samples = [s for s in samples if not s.get("transition")]
    fa = [s for s in samples if s["faulty"]]
    ho = [s for s in samples if not s["faulty"]]
    p_d = sum(s["X"] for s in fa) / len(fa) if fa else None
    p_f = sum(s["X"] for s in ho) / len(ho) if ho else None
    area = auc([s["score"] or 0.0 for s in fa], [s["score"] or 0.0 for s in ho])
    # rho: mean pairwise correlation of X between honest validators over common epochs
    by_e = {}
    for s in ho:
        by_e.setdefault((s.get("run"), s["e"]), {})[s["addr"]] = s["X"]
    addrs = sorted({s["addr"] for s in ho})
    keys = sorted(by_e, key=str)
    pairs = []
    for i, a in enumerate(addrs):
        for b in addrs[i + 1:]:
            va, vb = [], []
            for k in keys:
                if a in by_e[k] and b in by_e[k]:
                    va.append(by_e[k][a]); vb.append(by_e[k][b])
            if len(va) > 2:
                ma, mb = sum(va) / len(va), sum(vb) / len(vb)
                sa = sum((x - ma) ** 2 for x in va)
                sb = sum((x - mb) ** 2 for x in vb)
                if sa > 0 and sb > 0:
                    pairs.append(sum((x - ma) * (y - mb) for x, y in zip(va, vb)) / (sa * sb) ** 0.5)
    rho = sum(pairs) / len(pairs) if pairs else 0.0
    return {"p_d": p_d, "p_f": p_f, "auc": area, "rho": rho,
            "n_faulty_samples": len(fa), "n_honest_samples": len(ho)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--dt", type=float, default=10.0)
    ap.add_argument("--w", type=int, default=6)
    ap.add_argument("--theta", type=float, default=0.5)
    a = ap.parse_args()
    res = analyse(a.run_dir, a.dt, a.w, a.theta)
    out = {k: v for k, v in res.items() if k not in ("samples", "epochs")}
    out["steady"] = rates(res["samples"])
    out["all_epochs"] = rates(res["samples"], steady=False)
    print(json.dumps(out, indent=1))
