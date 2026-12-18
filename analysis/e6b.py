#!/usr/bin/env python3
"""E6b: candidate detectors, evaluated offline on the E4/E5 runs of the campaign.

Same ground truth, epochs and sample definitions as detector.py (E6): a sample is one
(validator, epoch of dt s) pair, faulty if a fault on its rank is active at the epoch end,
transition samples (a fault edge within the last w*dt s) are dropped in the steady rates.

Signals (all from the chain alone, one observer):
  slots   D0/D1  share of the validator's own proposer slots missed in the last w epochs
                 (detector.py), X = 1[score >= theta]; `hold` epochs keep the last X while the
                 validator has no own slot in the window (a faulty proposer is skipped in
                 later rounds, so own slots become rare).
  lag     D4     mean (t_seen - block timestamp) over the validator's own blocks in the window,
                 minus the median over all blocks of the window; X = 1[|dev| >= delta]
                 (needs >= 2 own blocks). Sees clock skew and slow proposers.
  or      D3     X = slots OR lag.
Selection (lexicographic, on the TRAIN half of the runs): p_f <= max(0.03, p_f(D0)+0.005),
then max p_d, then min rho, then AUC. The reported numbers are those of the TEST half
(alternate runs inside each configuration), so the choice is not fitted to the numbers shown.

Usage: e6b.py [--raw DIR] [--out FILE] [--cache FILE]
"""
import argparse
import bisect
import itertools
import json
import os
import pickle
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import detector  # noqa: E402
from detector import fault_intervals, rates, slots, decode_extra  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
DT = 10.0


# ------------------------------------------------------------------ per-run preprocessing
def prepare(run_dir):
    cfg, blocks, rank_addr, faults = detector.load_run(run_dir)
    period, rt = cfg["besu"]["block_period_s"], cfg["besu"]["request_timeout_s"]
    validators = decode_extra(blocks[-1]["extra_data"])[0]
    vals_at = None
    if not validators:                         # contract mode (E7): the set is in valsets.jsonl
        gen = os.path.dirname(os.path.join(run_dir, "x"))
        import glob
        for d in glob.glob(os.path.join(run_dir, "run-job-*")):
            p = os.path.join(d, "valsets.jsonl")
            if os.path.exists(p):
                vs = detector._jlines(p)
                heights = [v["height"] for v in vs]

                def vals_at(h, vs=vs, heights=heights):
                    i = bisect.bisect_right(heights, h) - 1
                    return vs[i]["validators"] if i >= 0 else []
                validators = sorted(vs[0]["validators"])
                break
    sl, _ = slots(blocks, period, rt, vals_at=vals_at)
    sl.sort(key=lambda s: s["t"])
    addr_rank = {a: r for r, a in rank_addr.items()}
    own = {a: {"t": [], "miss": []} for a in validators}
    for s in sl:
        if s["addr"] in own:
            own[s["addr"]]["t"].append(s["t"])
            own[s["addr"]]["miss"].append(int(s["missed"]))
    bl = sorted(blocks, key=lambda b: b["number"])
    allb = {"t": [float(b["timestamp"]) for b in bl],
            "lag": [float(b["t_seen"]) - float(b["timestamp"]) for b in bl]}
    ownb = {a: {"t": [], "lag": []} for a in validators}
    for b, lag in zip(bl, allb["lag"]):
        m = b["miner"].lower()
        if m in ownb:
            ownb[m]["t"].append(float(b["timestamp"]))
            ownb[m]["lag"].append(lag)
    return {"validators": validators, "addr_rank": addr_rank, "iv": fault_intervals(faults),
            "own": own, "ownb": ownb, "allb": allb, "t0": float(blocks[0]["timestamp"]),
            "t1": float(blocks[-1]["timestamp"])}


def features(run, w):
    """Per epoch and validator: own slot counts, lag deviation. Returns list of epoch dicts."""
    out, k = [], 0
    t0, t1 = run["t0"], run["t1"]
    at = run["allb"]["t"]
    while t0 + (k + 1) * DT <= t1:
        te = t0 + (k + 1) * DT
        lo = te - w * DT
        i0, i1 = bisect.bisect_right(at, lo), bisect.bisect_right(at, te)
        glag = run["allb"]["lag"][i0:i1]
        med = statistics.median(glag) if glag else 0.0
        per = {}
        for a in run["validators"]:
            o = run["own"][a]
            j0, j1 = bisect.bisect_right(o["t"], lo), bisect.bisect_right(o["t"], te)
            cnt = j1 - j0
            ms = sum(o["miss"][j0:j1])
            ob = run["ownb"][a]
            b0, b1 = bisect.bisect_right(ob["t"], lo), bisect.bisect_right(ob["t"], te)
            lg = ob["lag"][b0:b1]
            per[a] = {"cnt": cnt, "score": (ms / cnt) if cnt else None,
                      "last": (o["miss"][j1 - 1] if cnt else None),
                      "nlag": len(lg), "dev": (sum(lg) / len(lg) - med) if lg else None}
        out.append({"e": k, "t": te, "per": per})
        k += 1
    return out


def evaluate(runs, variant):
    """variant = dict(kind, w, theta, hold, delta). -> list of samples for detector.rates."""
    w = variant["w"]
    kind = variant["kind"]
    samples = []
    for name, run in runs:
        ep = features_cached(name, run, w)
        last = {a: (None, 0) for a in run["validators"]}       # addr -> (X, epochs since own slot)
        t_start = run["t0"] + w * DT
        for e in ep:
            for a in run["validators"]:
                f = e["per"][a]
                # slots signal with hold
                if f["score"] is not None:
                    if kind == "last":           # D5: the most recent own slot was missed
                        xs, sc = int(f["last"] == 1), float(f["last"])
                    else:
                        xs, sc = int(f["score"] >= variant.get("theta", 0.5)), f["score"]
                    last[a] = (xs, 0)
                else:
                    prev, age = last[a]
                    age += 1
                    last[a] = (prev, age)
                    xs = prev if (prev is not None and age <= variant.get("hold", 0)) else 0
                    sc = 0.0 if xs == 0 else 1.0
                # lag signal
                dv = f["dev"] if (f["dev"] is not None and f["nlag"] >= 2) else None
                xl = int(dv is not None and abs(dv) >= variant.get("delta", 1e9))
                sl_ = min(1.0, abs(dv) / 2.0) if dv is not None else 0.0
                if kind in ("slots", "last"):
                    X, score = xs, sc
                elif kind == "lag":
                    X, score = xl, sl_
                else:
                    X, score = int(xs or xl), max(sc, sl_)
                if e["t"] < t_start:
                    continue
                r = run["addr_rank"].get(a)
                act = [x for x in run["iv"].get(r, []) if x[0] <= e["t"] < x[1]]
                edges = [t for x in run["iv"].get(r, []) for t in x[:2]]
                samples.append({"run": name, "e": e["e"], "t": e["t"], "addr": a,
                                "faulty": bool(act),
                                "type": act[0][2] if act else None, "X": X, "score": score,
                                "transition": any(e["t"] - w * DT < t <= e["t"] for t in edges)})
    return samples


_CACHE = {}


def features_cached(name, run, w):
    key = (name, w)
    if key not in _CACHE:
        _CACHE[key] = features(run, w)
    return _CACHE[key]


PERF = ("crash", "silent", "loss", "flapping")     # faults that raise p95 latency (E5/E4 tables)


def detection_delays(runs, samples, w):
    """Seconds from the onset of a latency-relevant fault (lasting > 120 s) to the first epoch
    in which X_i = 1 for that validator (None: not detected before the fault ended + w*dt)."""
    first = {}
    for s in samples:
        if s["X"]:
            first.setdefault((s["run"], s["addr"]), []).append(s["t"])
    out = []
    for name, run in runs:
        rank_addr = {r: a for a, r in run["addr_rank"].items()}
        for rank, lst in run["iv"].items():
            for t0, t1, typ in lst:
                if typ in PERF and t0 != float("-inf") and t1 - t0 > 120:
                    hit = [t for t in first.get((name, rank_addr.get(rank)), [])
                           if t0 <= t < t1 + w * DT]
                    out.append((min(hit) - t0) if hit else None)
    return out


def fast_rates(samples):
    """Steady p_d, p_f, AUC and rho as detector.rates(samples) (rho vectorised), plus p_d by
    fault type and p_d over the latency-relevant types PERF."""
    import numpy as np
    s = [x for x in samples if not x["transition"]]
    fa = [x for x in s if x["faulty"]]
    ho = [x for x in s if not x["faulty"]]
    p_f = sum(x["X"] for x in ho) / len(ho) if ho else None
    out = {"p_d": sum(x["X"] for x in fa) / len(fa) if fa else None, "p_f": p_f,
           "auc": detector.auc([x["score"] or 0.0 for x in fa], [x["score"] or 0.0 for x in ho]),
           "n_faulty_samples": len(fa), "n_honest_samples": len(ho)}
    pt = {}
    for x in fa:
        pt.setdefault(x["type"], []).append(x["X"])
    out["by_type"] = {t: sum(v) / len(v) for t, v in pt.items()}
    perf = [x["X"] for x in fa if x["type"] in PERF]
    out["p_d_perf"] = sum(perf) / len(perf) if perf else None
    out["n_perf_samples"] = len(perf)
    # rho: mean pairwise correlation of X between honest validators of one run
    runs = {}
    for x in ho:
        runs.setdefault(x["run"], {}).setdefault(x["addr"], {})[x["e"]] = x["X"]
    cors = []
    for r in runs.values():
        addrs = sorted(r)
        for i, a in enumerate(addrs):
            for b in addrs[i + 1:]:
                common = sorted(set(r[a]) & set(r[b]))
                if len(common) > 2:
                    va = np.array([r[a][e] for e in common], float)
                    vb = np.array([r[b][e] for e in common], float)
                    sa, sb = ((va - va.mean()) ** 2).sum(), ((vb - vb.mean()) ** 2).sum()
                    if sa > 0 and sb > 0:
                        cors.append(((va - va.mean()) * (vb - vb.mean())).sum() / (sa * sb) ** 0.5)
    out["rho"] = float(np.mean(cors)) if cors else 0.0
    return out


def variants():
    for w, th, h in itertools.product((3, 6, 9, 12), (0.25, 0.34, 0.5, 0.67), (0, 3, 6)):
        yield {"id": f"slots_w{w}_th{th}_h{h}", "kind": "slots", "w": w, "theta": th, "hold": h}
    for w, h in itertools.product((3, 6, 9, 12), (0, 3, 6, 12)):
        yield {"id": f"last_w{w}_h{h}", "kind": "last", "w": w, "hold": h}
    for w, d in itertools.product((3, 6, 9), (0.4, 0.7, 1.0, 2.0)):
        yield {"id": f"lag_w{w}_d{d}", "kind": "lag", "w": w, "delta": d}


def load_runs(raw, cache):
    if os.path.exists(cache):
        return pickle.load(open(cache, "rb"))
    recs = json.load(open(os.path.join(raw, "results.json")))
    runs = []
    for r in recs:
        if r.get("valid") and (r["config"].startswith("e4_") or r["config"].startswith("e5")):
            d = os.path.join(raw, r["config"], str(r["run_id"]))
            if os.path.isdir(d):
                try:
                    runs.append(((r["config"], str(r["run_id"])), prepare(d)))
                except Exception as exc:
                    print("skip", d, repr(exc), flush=True)
    runs.sort(key=lambda x: x[0])
    pickle.dump(runs, open(cache, "wb"))
    return runs


def split(runs):
    """Alternate runs inside every configuration: train / test."""
    cnt, tr, te = {}, [], []
    for name, run in runs:
        i = cnt.get(name[0], 0)
        cnt[name[0]] = i + 1
        (tr if i % 2 == 0 else te).append((name, run))
    return tr, te


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "e6b_candidates.json"))
    ap.add_argument("--cache", default=os.path.join(PAPER, "data", "processed", "e6b_prep.pkl"))
    a = ap.parse_args()
    runs = load_runs(a.raw, a.cache)
    train, test = split(runs)
    print(f"{len(runs)} runs: {len(train)} train / {len(test)} test", flush=True)

    def score(rs, v):
        s = evaluate(rs, v)
        r = fast_rates(s)
        d = detection_delays(rs, s, v["w"])
        ok = [x for x in d if x is not None]
        r["delay_median"] = statistics.median(ok) if ok else None
        r["detected"] = len(ok) / len(d) if d else None
        return r

    base_v = {"id": "D0", "kind": "slots", "w": 6, "theta": 0.5, "hold": 0}
    base_tr, base_te = score(train, base_v), score(test, base_v)
    print("D0 train", base_tr["p_d"], base_tr["p_d_perf"], base_tr["p_f"], base_tr["rho"],
          "test", base_te["p_d"], base_te["p_d_perf"], base_te["p_f"], flush=True)
    pf_cap = base_tr["p_f"] + 0.005          # not noisier than D0 by more than 0.005
    table = []
    for v in variants():
        tr = score(train, v)
        table.append({"variant": v, "train": tr})
        print(v["id"], round(tr["p_d"], 3), round(tr["p_d_perf"], 3), round(tr["p_f"], 4),
              round(tr["rho"], 3), "delay", tr["delay_median"], "det", tr["detected"], flush=True)

    def pick(cands):
        # p_f cap, detected share not below D0, then the shortest median detection delay,
        # then the highest p_d on latency-relevant faults, then the lowest rho
        ok = [c for c in cands if c["train"]["p_f"] <= pf_cap
              and c["train"]["delay_median"] is not None
              and c["train"]["detected"] >= base_tr["detected"] - 1e-9]
        ok.sort(key=lambda c: (round(c["train"]["delay_median"], -1),
                               -round(c["train"]["p_d_perf"], 2), c["train"]["rho"]))
        return ok[0] if ok else None

    print("D0 delay", base_tr["delay_median"], base_tr["detected"], flush=True)
    best_slots = pick([c for c in table if c["variant"]["kind"] in ("slots", "last")])
    best_lag = pick([c for c in table if c["variant"]["kind"] == "lag"])
    fused = []
    if best_slots and best_lag:
        for hv in (0, 3, 6):
            v = dict(best_slots["variant"], kind="or", hold=hv, delta=best_lag["variant"]["delta"],
                     id=f"or_{best_slots['variant']['id']}_{best_lag['variant']['id']}_h{hv}")
            if v["w"] != best_lag["variant"]["w"]:
                pass                                   # one window for both signals
            fused.append({"variant": v, "train": score(train, v)})
    best = pick(table + fused)
    res = {"base": {"variant": base_v, "train": base_tr, "test": base_te},
           "pf_cap": pf_cap, "best_slots": best_slots, "best_lag": best_lag, "fused": fused,
           "best": best, "grid": table}
    if best:
        res["best"]["test"] = score(test, best["variant"])
        res["best"]["all"] = score(runs, best["variant"])
        res["base"]["all"] = score(runs, base_v)
        bt = res["best"]["test"]
        print("BEST", best["variant"]["id"], "train", best["train"]["p_d"], best["train"]["p_d_perf"],
              best["train"]["p_f"], "test", bt["p_d"], bt["p_d_perf"], bt["p_f"], bt["rho"])
        print("by type (test)", res["best"]["test"]["by_type"])
    if best:
        from e7_an import theorem2
        from theorem2prime import update_numbers
        bt, b0 = res["best"]["test"], base_te
        v = best["variant"]
        t2 = theorem2(bt["p_d_perf"], bt["p_f"], bt["rho"], 10, 2, 6, 0.14)
        res["gate"] = {"dpd_test": bt["p_d"] - b0["p_d"], "dpd_perf_test": bt["p_d_perf"] - b0["p_d_perf"],
                       "pass": (bt["p_d"] - b0["p_d"]) >= 0.10 or (t2["applicable"] and
                                                                   t2["hoeffding"] < 0.5),
                       "theorem2_k2_perf": t2}
        names = {"train": (base_tr, best["train"]), "test": (b0, bt)}
        m = {"resEsixbRuns": str(len(runs)), "resEsixbTrain": str(len(train)),
             "resEsixbTest": str(len(test)), "resEsixbW": str(v["w"]),
             "resEsixbHold": str(v["hold"]),
             "resEsixbGatePass": "yes" if res["gate"]["pass"] else "no",
             "resEsixbDpd": f"{res['gate']['dpd_test']:.2f}",
             "resEsixbDpdPerf": f"{res['gate']['dpd_perf_test']:.2f}",
             "resEsixbTwoMu": f"{t2['mu_B']:.3f}", "resEsixbTwoHoeff": f"{t2['hoeffding']:.2f}",
             "resEsixbTwoBern": f"{t2['bernstein']:.2f}"}
        for sp, (r0, r1) in names.items():
            S = sp.capitalize()
            for tag, r in (("Base", r0), ("Best", r1)):
                m[f"resEsixb{S}{tag}Pd"] = f"{r['p_d']:.2f}"
                m[f"resEsixb{S}{tag}PdPerf"] = f"{r['p_d_perf']:.2f}"
                m[f"resEsixb{S}{tag}Pf"] = f"{r['p_f']:.3f}"
                m[f"resEsixb{S}{tag}Rho"] = f"{r['rho']:.2f}"
                m[f"resEsixb{S}{tag}Auc"] = f"{r['auc']:.2f}"
        for tag, r in (("Base", b0), ("Best", bt)):
            for t, key in (("crash", "Crash"), ("silent", "Silent"), ("loss", "Loss"),
                           ("partition", "Partition"), ("delay", "Delay"),
                           ("selective", "Selective"), ("clock_skew", "Skew")):
                if t in r["by_type"]:
                    m[f"resEsixbType{tag}{key}"] = f"{r['by_type'][t]:.2f}"
        for tag, v_ in (("Base", base_v), ("Best", v)):
            d = detection_delays(runs, evaluate(runs, v_), v_["w"])
            ok = [x for x in d if x is not None]
            res.setdefault("delays", {})[tag] = d
            m[f"resEsixbDelay{tag}"] = f"{statistics.median(ok):.0f}" if ok else "n/a"
            m[f"resEsixbDetected{tag}"] = f"{100 * len(ok) / len(d):.0f}\\,\\%" if d else "n/a"
            m[f"resEsixbFaultsN"] = str(len(d))
        update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                       "% --- E6b detector candidates (analysis/e6b.py) ---")
        print(res["gate"])
    json.dump(res, open(a.out, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()

