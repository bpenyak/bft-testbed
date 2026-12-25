"""Open-loop Poisson load generator (M1, P2).

`run_step` starts P worker processes; worker w sends a Poisson stream of rate
lambda/P, so the superposition is Poisson(lambda). Sending never waits for replies
(open loop). Transactions are signed before the step starts (round robin over the
worker's senders, consecutive nonces), so signing cost does not load the generator
during the measurement window. Each sender is bound to one validator endpoint; a
sender whose transaction gets an error or timeout is retired for the rest of the
run and its remaining pre-signed transactions are skipped, so a nonce gap can never
block later transactions. Transactions: transfers, 21000 gas, gas price 0.
"""
import asyncio
import csv
import hashlib
import multiprocessing as mp
import os
import random
import time

CHAIN_ID = 1337
SINK = "0x000000000000000000000000000000000000dEaD"
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
PRESIGN_MARGIN = 1.3


def sender_keys(seed, count):
    """Deterministic test keys for the run (never used outside the testbed)."""
    keys, i = [], 0
    while len(keys) < count:
        k = int.from_bytes(hashlib.sha256(f"bft-testbed/{seed}/{i}".encode()).digest(), "big")
        if 0 < k < SECP256K1_N:
            keys.append("0x" + k.to_bytes(32, "big").hex())
        i += 1
    return keys


def addresses(keys):
    from eth_account import Account
    return [Account.from_key(k).address for k in keys]


def _hex(b):
    h = b.hex()
    return (h if h.startswith("0x") else "0x" + h).lower()


def presign(senders, count):
    """Round-robin queue of (sender index, nonce, raw hex, hash hex)."""
    from eth_account import Account
    live = [i for i, s in enumerate(senders) if not s["retired"]]
    accts = {i: Account.from_key(senders[i]["key"]) for i in live}
    nonce = {i: senders[i]["nonce"] for i in live}
    queue = []
    for k in range(count if live else 0):
        i = live[k % len(live)]
        signed = accts[i].sign_transaction({"nonce": nonce[i], "gasPrice": 0, "gas": 21000,
                                            "to": SINK, "value": 1, "chainId": CHAIN_ID})
        raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
        queue.append((i, nonce[i], _hex(raw), _hex(signed.hash)))
        nonce[i] += 1
    return queue


def _factor(profile, dt):
    """Rate factor at dt s after the start; profile = [[t_offset, factor], ...]."""
    f = 1.0
    for t_off, fac in profile or ():
        if dt >= t_off:
            f = fac
    return f


async def _send_stream(rate, t_start, t_end, senders, queue, endpoints, rng, max_inflight,
                       profile=None, limit_per_host=64):
    import aiohttp
    records, inflight = [], 0
    timeout = aiohttp.ClientTimeout(total=10)
    connector = aiohttp.TCPConnector(limit=0, limit_per_host=limit_per_host, keepalive_timeout=60)

    async def send(session, i, nonce, raw, h, t_sched):
        nonlocal inflight
        s = senders[i]
        rec = {"t_sched": t_sched, "t_send": time.time(), "t_resp": None, "ok": False,
               "v": s["endpoint"], "hash": h, "err": ""}
        inflight += 1
        try:
            async with session.post(endpoints[s["endpoint"]], json={
                    "jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransaction",
                    "params": [raw]}) as r:
                reply = await r.json(content_type=None)
            rec["ok"] = "result" in reply
            if not rec["ok"]:
                rec["err"] = "rpc:" + str(reply.get("error", {}).get("message", "error"))[:76]
        except Exception as exc:
            rec["err"] = "net:" + (type(exc).__name__ or "error")
        finally:
            inflight -= 1
            rec["t_resp"] = time.time()
        if rec["ok"]:
            s["sent_nonce"] = max(s.get("sent_nonce", -1), nonce)
        else:
            s["retired"] = True
        records.append(rec)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        tasks, q = set(), 0
        t_next = t_start + rng.expovariate(rate)
        while t_next < t_end:
            delay = t_next - time.time()
            if delay > 0:
                await asyncio.sleep(delay)
            if profile and rng.random() >= _factor(profile, t_next - t_start):
                t_next += rng.expovariate(rate)       # thinning: inhomogeneous Poisson
                continue
            if inflight >= max_inflight:
                records.append({"t_sched": t_next, "t_send": time.time(), "t_resp": None,
                                "ok": False, "v": -1, "hash": "", "err": "gen_drop"})
            else:
                while q < len(queue) and senders[queue[q][0]]["retired"]:
                    q += 1
                if q >= len(queue):
                    records.append({"t_sched": t_next, "t_send": time.time(), "t_resp": None,
                                    "ok": False, "v": -1, "hash": "", "err": "gen_exhausted"})
                else:
                    t = asyncio.create_task(send(session, *queue[q], t_next))
                    q += 1
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
            t_next += rng.expovariate(rate)
        if tasks:
            await asyncio.wait(tasks, timeout=15)
    return records


def _write_csv(path, records):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_sched", "t_send", "t_resp", "ok", "v", "hash", "err"])
        for r in records:
            w.writerow([f"{r['t_sched']:.6f}", f"{r['t_send']:.6f}",
                        "" if r["t_resp"] is None else f"{r['t_resp']:.6f}",
                        int(r["ok"]), r["v"], r["hash"], r["err"]])


def _worker_entry(wid, rate, duration, senders, endpoints, path, seed, max_inflight, conn,
                  profile=None, limit_per_host=64):
    try:
        if profile:
            mean_f = sum(_factor(profile, t + 0.5) for t in range(int(duration))) / max(1, int(duration))
        else:
            mean_f = 1.0
        queue = presign(senders, int(rate * duration * mean_f * PRESIGN_MARGIN) + 100)
        conn.send(("ready", len(queue)))
        t_start = conn.recv()
        rng = random.Random(f"{seed}/{wid}/{t_start}")
        records = asyncio.run(_send_stream(rate, t_start, t_start + duration, senders, queue,
                                           endpoints, rng, max_inflight, profile, limit_per_host))
        _write_csv(path, records)
        conn.send(("ok", [{"nonce": s.get("sent_nonce", s["nonce"] - 1) + 1,
                           "retired": s["retired"]} for s in senders]))
    except Exception as exc:                       # reported to the driver
        conn.send(("error", repr(exc)))
    finally:
        conn.close()


def run_step(lam, duration, senders, endpoints, out_dir, tag, processes, seed,
             max_inflight=4000, lead_s=2.0, on_start=None, profile=None, limit_per_host=64):
    """Send Poisson(lam) for `duration` s; returns (t_start, worker CSV paths).

    `senders`: list of dicts {key, endpoint, nonce, retired}, updated in place.
    t_start is fixed after every worker has finished pre-signing; on_start(t_start)
    is called before the stream begins. profile [[t_offset, factor], ...] scales the
    rate piecewise (factor <= 1).
    """
    parts = [senders[w::processes] for w in range(processes)]
    procs, paths = [], []
    for w in range(processes):
        path = os.path.join(out_dir, f"{tag}_w{w}.csv")
        parent, child = mp.Pipe()
        p = mp.Process(target=_worker_entry, args=(w, lam / processes, duration, parts[w],
                                                   endpoints, path, seed,
                                                   max(1, max_inflight // processes), child,
                                                   profile, limit_per_host))
        p.start()
        procs.append((p, parent, w))
        paths.append(path)
    errors = []
    for p, parent, w in procs:
        status, payload = parent.recv()
        if status != "ready":
            errors.append(payload)
    if errors:
        for p, _, _ in procs:
            p.terminate()
        raise RuntimeError(f"load workers failed while signing: {errors}")
    t_start = time.time() + lead_s
    if on_start is not None:
        on_start(t_start)
    for _, parent, _ in procs:
        parent.send(t_start)
    for p, parent, w in procs:
        status, payload = parent.recv()
        p.join()
        if status != "ok":
            errors.append(payload)
            continue
        for s, st in zip(parts[w], payload):
            s["nonce"], s["retired"] = st["nonce"], st["retired"]
    if errors:
        raise RuntimeError(f"load workers failed: {errors}")
    return t_start, paths


def read_submissions(paths):
    rows = []
    for path in paths:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                rows.append({"t_sched": float(r["t_sched"]), "t_send": float(r["t_send"]),
                             "t_resp": float(r["t_resp"]) if r["t_resp"] else None,
                             "ok": r["ok"] == "1", "v": int(r["v"]), "hash": r["hash"],
                             "err": r["err"], "transport": r["err"].startswith("net:"),
                             "gen_drop": r["err"] in ("gen_drop", "gen_exhausted")})
    return rows
