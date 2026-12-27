#!/usr/bin/env python3
"""Unified model: which network sizes n serve a demand D at faulty share B in configuration C.

Requirement Q = (D, m, L, q): committed throughput >= m D and the q-quantile of the inclusion
latency (block timestamp - submission) <= L. Configuration C = (block period P, round timeout
tau_r, static | reconfiguration). Three parts, all from runs that already exist:

(a) capacity    TPSmax(n) >= L_r (n_r / n)^d  (MMC bound, E1)  ->  n_cap(D) = n_r (L_r / mD)^(1/d)
(b) latency     Besu QBFT takes proposers round-robin over the sorted validator set; round r
                times out after tau_r 2^r. A run of j consecutive non-proposing validators
                turns one block interval P into G_j = P + tau_r (2^j - 1). With the intervals
                g_i of one proposer cycle and Poisson arrivals, P(wait > x) =
                sum_i max(g_i - x, 0) / sum_i g_i. The script compares the q-quantile of this
                model with every crash/silent segment of E4, E5 and E7b (k <= f, no controller
                action), using the measured adjacency of the faulty validators.
                For isolated faults and P < L < G: quantile <= L  <=>  n >= kappa k with
                kappa = 2 + ((G - L) / (1 - q) - G) / P.
(c) resilience  R = share of the fault interval in which the requirement holds (p95 of the
                last 30 s <= L, 10 s steps), for the three arms of E7b.

Also: block import lag against block size (what the observer-side latency adds to the
inclusion latency) and the share of the backlog that the first block after a round change
absorbs (bracket for the capacity factor under faults, to be measured in E9).

Output: data/processed/unified.json and \\resUni* macros of numbers.tex.
"""
import argparse
import json
import math
import os
import statistics
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e6b  # noqa: E402
from detector import _jlines, decode_extra, load_run  # noqa: E402
from faults_an import generator_dir  # noqa: E402
from static_vs_adaptive import ARMS, load as sa_load, p95 as sa_p95, run_dirs  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
Q, L_REQ = 0.95, 5.0
LAT_CONFIGS = ["e4_n4", "e4_n5", "e4_n6", "e4_n8", "e4_n10", "e5_silent_k1", "e5_silent_k3",
               "e5n6_silent_k1", "e7b_static_fault_ramp"]
WORD = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 8: "Eight", 10: "Ten"}
LOADS = {"A": 150, "B": 500, "C": 1000}          # m D, TPS (generic rows of the n* table)


# ---- latency model -------------------------------------------------------------------
def cycle_gaps(n, faulty_pos, period, rt):
    """Block intervals of one proposer cycle; faulty_pos = positions in proposer order."""
    bad = set(faulty_pos)
    if not bad:
        return [period] * n
    start = next(i for i in range(n) if i not in bad)
    gaps, run = [], 0
    for j in range(1, n + 1):
        i = (start + j) % n
        if i in bad:
            run += 1
        else:
            gaps.append(period + rt * (2 ** run - 1))
            run = 0
    return gaps


def quantile_wait(gaps, q=Q):
    """q-quantile of the wait to the next block for uniform arrivals."""
    c = sum(gaps)
    lo, hi = 0.0, max(gaps)
    for _ in range(60):
        x = (lo + hi) / 2
        if sum(max(g - x, 0.0) for g in gaps) / c > 1 - q:
            lo = x
        else:
            hi = x
    return hi


def pattern(n, pos):
    """plain: >= 2 healthy proposers between faulty ones; fhf: exactly one; adjJ: run of J."""
    bad = set(pos)
    run = 1
    for p in pos:
        j = 1
        while (p + j) % n in bad and j < len(pos):
            j += 1
        run = max(run, j)
    if run > 1:
        return f"adj{run}"
    return "fhf" if len(pos) > 1 and any((p + 2) % n in bad for p in pos) else "plain"


def kappa(period, rt, L=L_REQ, q=Q):
    G = period + rt
    return round(2 + ((G - L) / (1 - q) - G) / period, 9)


def segments(faults, t_end):
    """[(t0, t1, set of faulty ranks)] from apply/revert events of crash and silent faults."""
    ev = sorted((e["t"], e["event"], e["rank"]) for e in faults
                if e["type"] in ("crash", "silent") and e["event"] in ("apply", "revert"))
    out, active, prev = [], set(), None
    for t, what, rank in ev:
        if prev is not None and active and t - prev > 1.0:
            out.append((prev, t, set(active)))
        if what == "apply":
            active.add(rank)
        else:
            active.discard(rank)
        prev = t
    if active and prev is not None:
        out.append((prev, t_end, set(active)))
    merged = []
    for s in out:                                  # events of one group arrive within ~1 s
        if merged and merged[-1][2] == s[2] and s[0] - merged[-1][1] < 2.0:
            merged[-1] = (merged[-1][0], s[1], s[2])
        else:
            merged.append(s)
    return merged


def run_rows(d, cfgname):
    """Fault segments of one run directory: model against measurement."""
    rows = []
    cfg, blocks, rank_addr, faults = load_run(d)
    n, period, rt = cfg["n"], cfg["besu"]["block_period_s"], cfg["besu"]["request_timeout_s"]
    f = (n - 1) // 3
    prep = e6b.prepare(d)
    vals = sorted(prep["validators"])
    gen = generator_dir(d)
    blocks = sorted(blocks, key=lambda b: b["number"])
    ts = {b["number"]: float(b["timestamp"]) for b in blocks}
    seen = {b["number"]: float(b["t_seen"]) for b in blocks}
    sub = pd.read_csv(os.path.join(gen, "submissions.csv.gz"),
                      usecols=["t_send", "ok", "block"])
    sub = sub[sub.ok == 1]
    t_all = np.sort(sub.t_send.to_numpy(float))
    sub = sub[sub.block.notna()]
    sub = sub.assign(bt=sub.block.map(ts), bs=sub.block.map(seen)).dropna(subset=["bt"])
    for t0, t1, ranks in segments(faults, ts[blocks[-1]["number"]]):
        k = len(ranks)
        if not 1 <= k <= f or t1 - t0 < 200:
            continue
        w0, w1 = t0 + 60, t1 - 5
        pos = sorted(vals.index(rank_addr[r]) for r in ranks if rank_addr.get(r) in vals)
        if len(pos) != k:
            continue
        gaps = cycle_gaps(n, pos, period, rt)
        lam = (np.searchsorted(t_all, w1) - np.searchsorted(t_all, w0)) / (w1 - w0)
        w = sub[(sub.bt >= w0) & (sub.bt <= w1)]
        if len(w) < 1000:
            continue
        wb = [b for b in blocks if w0 <= b["timestamp"] <= w1]
        obs = np.diff([b["timestamp"] for b in wb])
        big = [(b["tx"], g) for b, g in zip(wb[1:], obs) if g >= period + rt - 1]
        rows.append({
            "config": cfgname, "run": os.path.basename(d), "n": n, "k": k, "lambda": lam,
            "positions": pos, "isolated": max(gaps) <= period + rt,
            "pattern": pattern(n, pos), "gap_max": max(gaps),
            "ratio": len(w) / (lam * (w1 - w0)),
            "pred": quantile_wait(gaps), "cycle_pred": sum(gaps),
            "cycle_meas": float(np.sum(obs)) / max(1, len(obs)) * (n - k),
            "meas": float((w.bt - w.t_send).quantile(Q)),
            "meas_seen": float((w.bs - w.t_send).quantile(Q)),
            "absorb": (statistics.median(tx / (lam * g) for tx, g in big) if big else None),
        })
    return rows


def latency_rows(raw, cfgname):
    rows = []
    for d in run_dirs(raw, cfgname):
        rows += run_rows(d, cfgname)
    return rows


def import_lag(raw, cfgnames):
    """Least squares lag = a + tx / mu over the blocks of the valid runs, per n."""
    acc = {}
    for c in cfgnames:
        for d in run_dirs(raw, c):
            cfg, blocks, _, _ = load_run(d)
            x = np.array([b["tx"] for b in blocks], float)
            y = np.array([b["t_seen"] - b["timestamp"] for b in blocks], float)
            keep = (x > 0) & (x <= 25000) & (y > 0) & (y < 30)
            acc.setdefault(cfg["n"], []).append((x[keep], y[keep]))
    out = {}
    for n, parts in acc.items():
        x = np.concatenate([p[0] for p in parts])
        y = np.concatenate([p[1] for p in parts])
        slope, icpt = np.polyfit(x, y, 1)
        out[n] = {"lag0_s": float(icpt), "rate_tps": float(1 / slope), "blocks": int(len(x))}
    return out


# ---- resilience ----------------------------------------------------------------------
def resilience(d, horizon=720.0):
    R = sa_load(d)
    t1 = R["applies"][0]
    steps = [sa_p95(R, t - 30, t) for t in np.arange(t1 + 10, t1 + horizon + 1e-6, 10.0)]
    ok = [v is not None and v <= L_REQ for v in steps]
    return sum(ok) / len(ok)


# ---- capacity ------------------------------------------------------------------------
def n_cap(L_r, n_r, mD, d):
    return math.floor(n_r * (L_r / mD) ** (1.0 / d) + 1e-9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--processed", default=os.path.join(PAPER, "data", "processed"))
    a = ap.parse_args()
    summary = json.load(open(os.path.join(a.processed, "summary.json")))
    fit = summary["e1"]["fit_d1"]
    L_r, n_r, mD_el = fit["L_r"], fit["n_r"], summary["e1"]["decision"]["mD"]
    period, rt = 2, 10
    G = period + rt
    m, res = {}, {}

    # (b) latency model against the fault runs
    rows = []
    for c in LAT_CONFIGS:
        try:
            rows += latency_rows(a.raw, c)
        except Exception as exc:                        # noqa: BLE001
            print("skip", c, repr(exc))
    lag = import_lag(a.raw, LAT_CONFIGS)
    res["import_lag"] = lag
    print("import lag", lag)
    for r in rows:                     # observer side: + import lag of the block after the gap
        g = lag[r["n"]]
        r["pred_seen"] = r["pred"] + g["lag0_s"] + r["lambda"] * r["gap_max"] / g["rate_tps"]
    res["latency_rows"] = rows
    m["resUniLatRuns"] = str(len(rows))
    m["resUniRatioOk"] = str(sum(1 for r in rows if r["ratio"] >= 0.95))
    m["resUniRatioMin"] = f"{min(r['ratio'] for r in rows):.2f}"
    print("committed ratio per segment", sorted(round(r["ratio"], 3) for r in rows)[:6])
    names = {"plain": "Plain", "fhf": "Fhf", "adj2": "AdjTwo", "adj3": "AdjThree"}
    for pat, nm in names.items():
        rs = [r for r in rows if r["pattern"] == pat]
        key = f"resUniLat{nm}"
        m[key + "Runs"] = str(len(rs))
        if not rs:
            continue
        e = [abs(r["pred"] - r["meas"]) / r["meas"] for r in rs]
        es = [abs(r["pred_seen"] - r["meas_seen"]) / r["meas_seen"] for r in rs]
        def rng(field, nd):
            lo, hi = min(r[field] for r in rs), max(r[field] for r in rs)
            a_, b_ = f"{lo:.{nd}f}", f"{hi:.{nd}f}"
            return a_ if a_ == b_ else f"{a_}--{b_}"

        m[key + "Meas"] = rng("meas", 1 if pat != "adj3" else 0)
        m[key + "Pred"] = rng("pred", 1 if pat != "adj3" else 0)
        m[key + "ErrMed"] = f"{100 * statistics.median(e):.0f}\\,\\%"
        m[key + "ErrMax"] = f"{100 * max(e):.0f}\\,\\%"
        m[key + "Seen"] = rng("meas_seen", 0)
        m[key + "SeenPred"] = rng("pred_seen", 0)
        m[key + "SeenErrMed"] = f"{100 * statistics.median(es):.0f}\\,\\%"
        m[key + "Cells"] = ", ".join(f"({n},{k})" for n, k in sorted({(r["n"], r["k"]) for r in rs}))
        print(pat, len(rs), {k_: v_ for k_, v_ in m.items() if k_.startswith(key)})
        for r in rs:
            print("   ", r["config"], r["n"], r["k"], r["positions"],
                  "meas %.1f pred %.1f | seen %.1f pred %.1f | absorb %s" % (
                      r["meas"], r["pred"], r["meas_seen"], r["pred_seen"], r["absorb"]))
    ab = [r["absorb"] for r in rows if r["absorb"] is not None and r["pattern"] == "plain"]
    m["resUniAbsorb"] = f"{statistics.median(ab):.2f}"
    res["absorb"] = ab

    # thresholds of the latency condition
    kap = kappa(period, rt)
    m["resUniG"] = f"{G}"
    m["resUniKappa"] = f"{math.ceil(kap - 1e-9)}"
    m["resUniBlat"] = f"{100 / kap:.1f}\\,\\%"
    m["resUniPSixtyKOne"] = f"{quantile_wait(cycle_gaps(60, [0], period, rt)):.1f}"
    m["resUniPTenKOne"] = f"{quantile_wait(cycle_gaps(10, [0], period, rt)):.1f}"
    m["resUniPTenKTwoAdj"] = f"{quantile_wait(cycle_gaps(10, [0, 1], period, rt)):.0f}"
    m["resUniLreq"] = f"{L_REQ:.0f}"

    # import lag (observer-side latency = inclusion latency + lag of the including block)
    m["resUniLagZero"] = f"{lag[10]['lag0_s']:.1f}"
    m["resUniLagRate"] = f"{round(lag[10]['rate_tps'], -2):.0f}"
    lam_ref = 0.5 * summary["e1"]["fit_d1"]["tps"][-1]
    m["resUniSeenHealthyPred"] = (
        f"{Q * period + lag[10]['lag0_s'] + lam_ref * period / lag[10]['rate_tps']:.1f}")

    # (a) capacity: largest certified n per demand, both degrees
    res["n_cap"] = {}
    for name, mD in dict(LOADS, El=mD_el).items():
        n1, n2 = n_cap(L_r, n_r, mD, 1), n_cap(L_r, n_r, mD, 2)
        res["n_cap"][name] = {"mD": mD, "d1": n1, "d2": n2}
        m[f"resUniLoad{name}"] = f"{mD:.0f}"
        m[f"resUniNcap{name}DOne"] = str(n1)
        m[f"resUniNcap{name}DTwo"] = str(n2)
        # static QBFT, latency kept with k silent validators: kappa k <= n <= n_cap
        for d, nc in (("DOne", n1), ("DTwo", n2)):
            kmax = int(nc // math.ceil(kap - 1e-9))
            m[f"resUniKstat{name}{d}"] = str(kmax)
    m["resUniPsiLow"] = "0.5"
    # Measured psi only at n = 10. The product psi * L_r is the capacity bound
    # under k silent validators at that size. It is not applied to any other n,
    # and it does not replace the latency condition.
    e9p = os.path.join(a.processed, "e9.json")
    if os.path.exists(e9p):
        e9 = json.load(open(e9p, encoding="utf-8"))
        res["psi_bound_n10"] = {"L_r": L_r, "loads": dict(LOADS, El=mD_el), "k": {}}
        for k, word in ((1, "One"), (2, "Two"), (3, "Three")):
            ratio = (e9.get("cells") or {}).get(f"10,{k}", {}).get("ratio") or {}
            if not ratio:
                continue
            point, lo = ratio["psi"] * L_r, ratio["lo"] * L_r
            res["psi_bound_n10"]["k"][str(k)] = {
                "psi": ratio["psi"], "lo": ratio["lo"],
                "bound": point, "bound_lo": lo,
                "holds_point": {name: point >= mD for name, mD in dict(LOADS, El=mD_el).items()},
                "holds_lo": {name: lo >= mD for name, mD in dict(LOADS, El=mD_el).items()},
            }
            m[f"resPsiBoundK{word}"] = f"{point:,.0f}".replace(",", "\\,")
            m[f"resPsiBoundK{word}Lo"] = f"{lo:,.0f}".replace(",", "\\,")
            print("psi bound", k, round(point), round(lo))
    m["resUniShortfall"] = f"{summary['e1']['decision']['shortfall_factor']:.0f}"
    m["resUniDSixty"] = f"{summary['e1']['fit_d2']['B_lcb'] / (mD_el / 1398.0):.0f}"
    m["resUniLoadEl"] = f"{mD_el:,.0f}".replace(",", "\\,")
    ft = summary["fault_tables"]                 # observer-side p95, fault phase vs baseline
    for name, cfgname in (("Delay", "e5_delay200_k1"), ("Selective", "e5_selective_k1"),
                          ("Skew", "e5_skew5_k1"), ("Flap", "e5_flap20_k1"),
                          ("Silent", "e5_silent_k1")):
        ph = ft[cfgname]["phases"]
        m[f"resUniObs{name}"] = f"{ph['fault']['p95']:.1f}"
    m["resUniObsBase"] = f"{statistics.median(v['phases']['baseline']['p95'] for v in ft.values()):.1f}"
    for k in (1, 2, 3):                       # block-rate factor at n = 10, isolated faults
        g = cycle_gaps(10, list(range(0, 2 * k, 2)), period, rt)
        m[f"resUniPhiTenK{WORD[k]}"] = f"{(10 - k) * period / sum(g):.2f}"
    for n in (10, 60, 100, 200):              # smallest harmful k and the threshold below it
        kh = n // math.ceil(kap - 1e-9) + 1
        m[f"resUniTauStarN{ {10: 'Ten', 60: 'Sixty', 100: 'Hundred', 200: 'TwoHundred'}[n] }"] = (
            f"{kh / n:.3f}")
    # bound R >= 1 - sum_i T_rec,i / T with T_rec,i = time from fault i to the effective
    # validator set + the 30 s window of the latency estimate (two faults in the ramp)
    bounds = []
    for d in run_dirs(a.raw, ARMS["TauNine"]):
        Rn = sa_load(d)
        eff = sorted(e["t"] for e in Rn["sw"] if e["event"] == "actuation_effective")
        rec = []
        for t_f in Rn["applies"][:2]:
            nxt = [t for t in eff if t > t_f]
            rec.append(nxt[0] - t_f + 30 if nxt else 720.0)
        bounds.append(1 - sum(rec) / 720)
    res["resilience_bound_tau09"] = bounds
    m["resUniRTauNineBound"] = f"{100 * statistics.median(bounds):.0f}\\,\\%"
    print("R bound tau09", [round(b, 2) for b in bounds])

    # (c) resilience of the E7b arms over the 720 s of the fault ramp
    res["resilience"] = {}
    for arm, cfg in ARMS.items():
        v = [resilience(d) for d in run_dirs(a.raw, cfg)]
        res["resilience"][arm] = v
        m[f"resUniR{arm}"] = f"{100 * statistics.median(v):.0f}\\,\\%"
        m[f"resUniR{arm}Min"] = f"{100 * min(v):.0f}\\,\\%"
        print("R", arm, [round(x, 2) for x in v])

    json.dump(res, open(os.path.join(a.processed, "unified.json"), "w"), indent=1)
    update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                   "% --- unified model (analysis/unified.py) ---")
    for k_, v_ in m.items():
        print(k_, v_)


if __name__ == "__main__":
    main()
