#!/usr/bin/env python3
"""Whole-campaign analysis: E1-E7 -> data/processed/summary.json and numbers.tex.

Reads data/raw/campaign/results.json and the run directories written by fetch.py.
Only valid runs (gates of run/report.py) enter. Every number printed in the paper is a
macro of numbers.tex (rule R1); missing results stay \\TODO{...}.
Usage: run_all.py [--raw DIR] [--processed DIR] [--numbers FILE] [--bootstrap M]
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import detector  # noqa: E402
import e7_an  # noqa: E402
import faults_an  # noqa: E402
import mmc  # noqa: E402
import resources  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
WORDS = {4: "four", 5: "five", 6: "six", 8: "eight", 10: "ten"}


def run_dirs(raw, recs, prefix):
    out = []
    for r in recs:
        if r.get("valid") and r["config"].startswith(prefix):
            d = os.path.join(raw, r["config"], str(r["run_id"]))
            if os.path.isdir(d):
                out.append((r, d))
    return out


def jsonable(x):
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, float) and (math.isinf(x) or math.isnan(x)):
        return None
    return x


# ----------------------------------------------------------------------- E1-E3
def e1(recs, M):
    runs, l5 = {}, {}
    for r in recs:
        if r.get("valid") and r["config"].startswith("e1_n"):
            s = r.get("summary") or {}
            if s.get("tpsmax_cap"):
                runs.setdefault(r["n"], []).append(s["tpsmax_cap"])
            if s.get("tpsmax_l5"):
                l5.setdefault(r["n"], []).append(s["tpsmax_l5"])
    if len([n for n in runs if len(runs[n]) >= 2]) < 3:
        return {"runs": runs, "complete": False}
    f1, f2 = mmc.algorithm1(runs, 1, M=M), mmc.algorithm1(runs, 2, M=M)
    return {"runs": runs, "runs_l5": l5, "complete": all(len(v) >= 5 for v in runs.values()),
            "fit_d1": f1, "fit_d2": f2, "decision": mmc.decision(f1, f2, d_justified=2),
            "heldout": mmc.heldout(runs) if 10 in runs else None,
            "tps_l5_geo": {n: float(math.exp(np.mean(np.log(v)))) for n, v in l5.items()}}


# ----------------------------------------------------------------------- E4/E5/E6
def faults(raw, recs, M, seed=7):
    per_run, samples, delays = [], [], []
    for r, d in run_dirs(raw, recs, "e4_") + run_dirs(raw, recs, "e5"):
        try:
            fa = faults_an.analyse(d)
            det = detector.analyse(d)
        except Exception as exc:                     # keep going; report the failure
            per_run.append({"config": r["config"], "run": r["run_id"], "error": repr(exc)})
            continue
        fa["detector"] = {k: det[k] for k in ("proposer_formula_consistency", "missed_slots",
                                              "detection_delays")}
        per_run.append(fa)
        for s in det["samples"]:
            s["run"], s["config"] = r["run_id"], r["config"]
        samples += det["samples"]
        delays += [dict(x, config=r["config"]) for x in det["detection_delays"]]
    e6 = {"steady": detector.rates(samples), "all_epochs": detector.rates(samples, False)}
    by_type = {}
    for s in samples:
        by_type.setdefault(s["type"], []).append(s)
    honest = [s for s in samples if not s["faulty"] and not s["transition"]]
    e6["by_type"] = {t: detector.rates(v + honest) for t, v in by_type.items() if t}
    runs = sorted({s["run"] for s in samples})
    if runs:
        rng = np.random.default_rng(seed)
        idx = {}
        for s in samples:
            idx.setdefault(s["run"], []).append(s)
        boots = []
        for _ in range(M):
            pick = rng.choice(runs, size=len(runs), replace=True)
            boots.append(detector.rates([s for p in pick for s in idx[p]]))
        e6["ci90"] = {k: [float(np.quantile([b[k] for b in boots if b[k] is not None], q))
                          for q in (0.05, 0.95)]
                      for k in ("p_d", "p_f", "auc", "rho")
                      if any(b[k] is not None for b in boots)}
    d_ok = [x["delay"] for x in delays if x["delay"] is not None and x["duration"] > 120]
    e6["detection_delay_median_s"] = float(np.median(d_ok)) if d_ok else None
    e6["detected_share"] = (len(d_ok) / len([x for x in delays if x["duration"] > 120])
                            if delays else None)
    return per_run, e6


def fault_tables(per_run):
    agg = {}
    for fr in per_run:
        if "error" in fr:
            continue
        a = agg.setdefault(fr["config"], {"runs": 0, "phases": {}, "recovery": []})
        a["runs"] += 1
        for p in fr["phases"]:
            q = a["phases"].setdefault(p["phase"], {"ratio": [], "p95": [], "halted": [],
                                                    "round_gt0": [], "tps": []})
            q["ratio"].append(p["committed_ratio"])
            q["p95"].append(p["p95_s"])
            q["halted"].append(p["halted"])
            q["round_gt0"].append(p["round_gt0"])
            q["tps"].append(p["committed_tps"])
        a["recovery"] += fr["recovery"]
    for a in agg.values():
        for q in a["phases"].values():
            for k in ("ratio", "p95", "round_gt0", "tps"):
                v = [x for x in q[k] if x is not None and not (isinstance(x, float) and math.isinf(x))]
                q[k] = float(np.median(v)) if v else None
            q["halted"] = sum(q["halted"])
    return agg


# ----------------------------------------------------------------------- E7
def adaptive(raw, recs, e6):
    out = []
    for r, d in run_dirs(raw, recs, "e7_"):
        try:
            out.append(e7_an.analyse(d))
        except Exception as exc:
            out.append({"config": r["config"], "run": r["run_id"], "error": repr(exc)})
    ok = [x for x in out if "error" not in x]
    st = e6.get("steady", {})
    th2 = None
    if st.get("p_d") is not None and st.get("p_f") is not None:
        th2 = e7_an.theorem2(st["p_d"], st["p_f"], st.get("rho") or 0.0, 10, 2, 6, 0.14)
    rec = [x["T_recov_s"] for o in ok for x in o["recovery"] if x["T_recov_s"] is not None]
    lat = [v for o in ok for v in o["actuation_latency_s"]]
    over = sum(o["epochs_over_tau"] for o in ok)
    miss = sum(o["epochs_missed"] for o in ok)
    cost = [c["relative_drop"] for o in ok for c in o["switch_cost"] if c["relative_drop"] is not None]
    return {"runs": out, "theorem2": th2,
            "N_sw_max": max((o["N_sw"] for o in ok), default=None),
            "N_sw_bound_min": min((o["N_sw_bound"] for o in ok), default=None),
            "N_sw_by_config": {c: [o["N_sw"] for o in ok if o["config"] == c]
                               for c in sorted({o["config"] for o in ok})},
            "T_recov_median_s": float(np.median(rec)) if rec else None,
            "T_recov_max_s": max(rec) if rec else None,
            "T_recov_bound_s": ok[0]["T_recov_bound_s"] if ok else None,
            "actuation_latency_median_s": float(np.median(lat)) if lat else None,
            "p_miss_emp": (miss / over) if over else None, "epochs_over_tau": over,
            "switch_cost_median": float(np.median(cost)) if cost else None}


# ----------------------------------------------------------------------- numbers.tex
def campaign_cost(raw, recs):
    """VM-hours (jobs x wall clock of every run.yml run, invalid ones included) and the
    median measured RTT over all valid runs. Needs run_wall.json
    (gh run list -w run.yml --json databaseId,startedAt,updatedAt,displayTitle)."""
    import datetime as D
    import glob
    out, jobs, rtt = {}, {}, []
    for r in recs:
        if not r.get("valid"):
            continue
        d = os.path.join(raw, r["config"], str(r["run_id"]))
        k = len(glob.glob(os.path.join(d, "run-job-*")))
        if k:
            jobs.setdefault(r["config"], []).append(k)
        for f in glob.glob(os.path.join(d, "run-job-*", "rtt_final.json")):
            try:
                rtt += [p["rtt_avg_ms"] for p in json.load(open(f)).get("peers", {}).values()]
            except Exception:
                pass
    if rtt:
        out["rtt_median_ms"] = float(np.median(rtt))
    wp = os.path.join(raw, "run_wall.json")
    if os.path.exists(wp):
        wall = json.load(open(wp, encoding="utf-8-sig"))
        t = lambda x: D.datetime.fromisoformat(x.replace("Z", "+00:00"))
        allj = [k for v in jobs.values() for k in v]
        dflt = float(np.mean(allj)) if allj else 14.0
        vm = 0.0
        for w in wall:
            cfg = w["displayTitle"].split("#")[0]
            k = float(np.mean(jobs[cfg])) if cfg in jobs else dflt
            vm += k * (t(w["updatedAt"]) - t(w["startedAt"])).total_seconds() / 3600
        out["vm_hours"], out["runs_dispatched"] = vm, len(wall)
    return out


def fmt_int(x):
    return "{:,.0f}".format(x).replace(",", "\\,")


def fmt(x, nd=2):
    return f"{x:.{nd}f}"


def numbers(S, recs):
    m = {}
    valid = [r for r in recs if r.get("valid")
             and not r["config"].startswith(("pilot", "check"))]
    m["resTotalRuns"] = str(len(valid))
    cc = S.get("cost", {})
    if cc.get("vm_hours") is not None:
        m["resVMhours"] = fmt_int(cc["vm_hours"])
    if cc.get("rtt_median_ms") is not None:
        m["resRTTmedian"] = fmt(cc["rtt_median_ms"], 1)
    m["resBesuVersion"] = "24.12.0"
    m["resVMtype"] = "4~vCPU, 16~GB (GitHub-hosted runner)"
    e = S.get("e1", {})
    if e.get("fit_d1"):
        f1, f2 = e["fit_d1"], e["fit_d2"]
        for n, tps in zip(f1["n"], f1["tps"]):
            if n in WORDS:
                m[f"resTPSmaxN{WORDS[n]}"] = fmt_int(tps)
        m["resRunsPerSize"] = str(min(f1["runs"]))
        m["resSpooled"] = fmt(f1["s"], 3)
        m["resNu"] = str(f1["nu"])
        m["resLr"] = fmt_int(f1["L_r"])
        m["resBetaLocal"] = fmt(f1["beta_hat_nr"], 2)
        m["resCurvature"] = "yes" if f1["curvature"]["flag"] else "no"
        m["resBoneLCB"] = fmt_int(f1["B_lcb"])
        m["resBtwoLCB"] = fmt_int(f2["B_lcb"])
        dec = e["decision"]
        m["resCase"] = f"({dec['case']}), not certified" if not dec["certified"] else f"({dec['case']}), certified"
        if e.get("heldout"):
            h = e["heldout"]
            m["resHeldoutBound"] = fmt_int(h["B2_lcb"])
            m["resHeldoutHeld"] = "yes" if h.get("held_d2") else "no"
    r2 = S.get("e2", {})
    fits = r2.get("fits", {})
    if "cpu_s" in fits:
        m["resCondRatio"] = fmt(fits["cpu_s"]["cond_ratio"], 2)
        m["resBottleneck"] = "CPU of the busiest validator"
    if "p2p_out_bytes" in fits:
        m["resBytesQuadShare"] = fmt(100 * (fits["p2p_out_bytes"]["quad_share_nr"] or 0), 1) + "\\,\\%"
    if 10 in r2.get("per_n", {}) or "10" in r2.get("per_n", {}):
        pn = r2["per_n"].get(10) or r2["per_n"].get("10")
        m["resMsgsPerBlockNten"] = fmt_int(pn["pkts_per_block"])
    ft = S.get("fault_tables", {})
    # first revert of every E4 run = crash of k <= f validators (the second is f+1)
    rc = [fr["recovery"][0]["first_block_s"] for fr in S.get("fault_runs", [])
          if fr.get("config", "").startswith("e4_") and fr.get("recovery")
          and fr["recovery"][0]["first_block_s"] is not None]
    if rc:
        m["resRecoveryCrash"] = fmt(float(np.median(rc)), 0)
    sk = ft.get("e5_silent_k1", {}).get("phases", {}).get("fault")
    if sk and sk.get("tps"):
        m["resTPSunderOmission"] = fmt_int(sk["tps"])
    e6 = S.get("e6", {}).get("steady", {})
    for k, name in (("p_d", "resPd"), ("p_f", "resPf"), ("rho", "resRho"), ("auc", "resAuc")):
        if e6.get(k) is not None:
            m[name] = fmt(e6[k], 3)
    e7 = S.get("e7", {})
    if e7.get("N_sw_max") is not None:
        m["resNsw"] = str(e7["N_sw_max"])
        m["resNswBound"] = str(e7["N_sw_bound_min"])
    if e7.get("T_recov_median_s") is not None:
        m["resTrecov"] = fmt(e7["T_recov_median_s"], 0)
    if e7.get("T_recov_bound_s") is not None:
        m["resTrecovBound"] = fmt(e7["T_recov_bound_s"], 0)
    if e7.get("p_miss_emp") is not None:
        m["resPmissEmp"] = fmt(e7["p_miss_emp"], 3)
    if e7.get("theorem2"):
        m["resPmissBound"] = "{:.2g}".format(e7["theorem2"]["hoeffding"])
    if e7.get("switch_cost_median") is not None:
        m["resSwitchCost"] = fmt(100 * e7["switch_cost_median"], 1) + "\\,\\%"
    return m


def write_numbers(path, m):
    lines = open(path, encoding="utf-8").read().splitlines()
    out = []
    for ln in lines:
        if ln.startswith("\\newcommand{\\res"):
            name = ln[len("\\newcommand{\\"):ln.index("}")]
            if name in m:
                ln = f"\\newcommand{{\\{name}}}{{{m[name]}}}"
        out.append(ln)
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--processed", default=os.path.join(PAPER, "data", "processed"))
    ap.add_argument("--numbers", default=os.path.join(PAPER, "numbers.tex"))
    ap.add_argument("--bootstrap", type=int, default=10000)
    ap.add_argument("--e6-bootstrap", type=int, default=300,
                    help="run-level bootstrap for E6 (pure-Python rho is slow)")
    ap.add_argument("--reuse", action="store_true",
                    help="reuse E1-E6 from an existing summary.json (E7, cost, numbers only)")
    a = ap.parse_args()
    # rep 0 = test runs before the campaign (not in the randomised queue)
    recs = [r for r in json.load(open(os.path.join(a.raw, "results.json"))) if r.get("rep", 1) >= 1]
    sp = os.path.join(a.processed, "summary.json")
    if a.reuse and os.path.exists(sp):       # keep E1-E6 (slow), recompute E7 and cost only
        S = json.load(open(sp))
    else:
        S = {"e1": e1(recs, a.bootstrap)}
        e1dirs = [d for _, d in run_dirs(a.raw, recs, "e1_n")]
        S["e2"] = resources.summary(e1dirs) if e1dirs else {}
        per_run, S["e6"] = faults(a.raw, recs, a.e6_bootstrap)
        S["fault_runs"] = per_run
        S["fault_tables"] = fault_tables(per_run)
    S["e7"] = adaptive(a.raw, recs, S["e6"])
    S["cost"] = campaign_cost(a.raw, recs)
    S["runs"] = {"valid": sum(1 for r in recs if r.get("valid")), "stored": len(recs),
                 "valid_by_config": {c: sum(1 for r in recs if r["config"] == c and r.get("valid"))
                                     for c in sorted({r["config"] for r in recs})}}
    os.makedirs(a.processed, exist_ok=True)
    with open(os.path.join(a.processed, "summary.json"), "w") as f:
        json.dump(jsonable(S), f, indent=1)
    m = numbers(S, recs)
    write_numbers(a.numbers, m)
    print(f"summary.json written; {len(m)} macros set in {a.numbers}")


if __name__ == "__main__":
    main()
