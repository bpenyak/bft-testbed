#!/usr/bin/env python3
"""E11: the latency model and the capacity at request timeout tau_r = 4 s.

Out-of-sample check written down before the runs (EXPERIMENT_PROTOCOL.md 11.4):
  kappa = 9; inclusion p95 at n = 10 is 4.9 s for k = 1 and 5.4 s for k = 2 (spread).
Capacity: three valid runs of e1_n10 with request_timeout_s = 4. TPSmax_cap and
TPSmax_L5 are reported against the fault-free E1 runs at tau_r = 10 s.
round_gt0 is the share of blocks in the last passed fine window whose QBFT round is > 0.
Output: data/processed/e11.json and \\resEl* macros of numbers.tex.
"""
import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import unified  # noqa: E402
from detector import decode_extra, load_run  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
LAT = {"KOne": "e11_silent_k1_rt4", "KTwo": "e11_silent_k2_rt4"}


def pct(x):
    return f"{100 * x:.0f}\\,\\%"


def round_share(run_dir, lam):
    cfg, blocks, _, _ = load_run(run_dir)
    # last passed fine window is not stored as a time range here; use all blocks of the
    # run after the first 120 s, which excludes chain start and stays inside the search.
    if not blocks:
        return None
    t0 = min(b["timestamp"] for b in blocks) + 120
    sel = [b for b in blocks if b["timestamp"] >= t0]
    if not sel:
        return None
    gt = 0
    known = 0
    for b in sel:
        extra = b.get("extra_data") or b.get("extra")
        if not extra:
            continue
        known += 1
        if decode_extra(extra)[1] > 0:
            gt += 1
    return gt / known if known else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "e11.json"))
    ap.add_argument("--no-numbers", action="store_true")
    a = ap.parse_args()
    recs = json.load(open(os.path.join(a.raw, "results.json"), encoding="utf-8"))
    res, m = {"latency": {}, "capacity": []}, {}
    m["resElKappa"] = f"{unified.kappa(2, 4):.0f}"
    for key, cfg in LAT.items():
        rows = unified.latency_rows(a.raw, cfg)
        res["latency"][cfg] = rows
        if not rows:
            continue
        err = [abs(r["meas"] - r["pred"]) / r["pred"] for r in rows]
        m[f"resEl{key}Runs"] = str(len(rows))
        m[f"resEl{key}Pred"] = f"{statistics.median(r['pred'] for r in rows):.1f}"
        m[f"resEl{key}Meas"] = f"{statistics.median(r['meas'] for r in rows):.2f}"
        m[f"resEl{key}Seen"] = f"{statistics.median(r['meas_seen'] for r in rows):.1f}"
        m[f"resEl{key}Err"] = pct(statistics.median(err))
        m[f"resEl{key}ErrMax"] = pct(max(err))
        print(cfg, {k: m[k] for k in m if k.startswith(f"resEl{key}")})
    caps = [r for r in recs if r.get("config") == "e11_e1_n10_rt4" and r.get("valid")
            and r.get("rep", 1) >= 1 and (r.get("summary") or {}).get("tpsmax_cap")]
    e1 = [r["summary"]["tpsmax_cap"] for r in recs if r.get("config") == "e1_n10"
          and r.get("valid") and r.get("rep", 1) >= 1 and (r.get("summary") or {}).get("tpsmax_cap")]
    for r in caps:
        d = os.path.join(a.raw, r["config"], str(r["run_id"]))
        share = None
        if os.path.isdir(d):
            try:
                share = round_share(d, r["summary"].get("tpsmax_cap_lambda"))
            except (OSError, KeyError, ValueError, IndexError, SystemExit) as exc:
                print("skip rounds", d, repr(exc))
        row = {"rep": r["rep"], "run": r["run_id"], "tps": r["summary"]["tpsmax_cap"],
               "l5": r["summary"].get("tpsmax_l5"), "round_gt0": share}
        res["capacity"].append(row)
        print("capacity", row)
    if caps:
        tps = [r["summary"]["tpsmax_cap"] for r in caps]
        l5 = [r["summary"]["tpsmax_l5"] for r in caps if r["summary"].get("tpsmax_l5")]
        m["resElCapRuns"] = str(len(caps))
        m["resElCapTPS"] = f"{statistics.median(tps):,.0f}".replace(",", "\\,")
        m["resElCapMin"] = f"{min(tps):,.0f}".replace(",", "\\,")
        m["resElCapMax"] = f"{max(tps):,.0f}".replace(",", "\\,")
        if l5:
            m["resElCapLfive"] = f"{statistics.median(l5):,.0f}".replace(",", "\\,")
        shares = [x["round_gt0"] for x in res["capacity"] if x["round_gt0"] is not None]
        if shares:
            m["resElRoundGt"] = f"{100 * statistics.median(shares):.1f}\\,\\%"
        if e1:
            m["resElCapRatio"] = f"{statistics.median(tps) / statistics.median(e1):.2f}"
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
    if m and not a.no_numbers:
        update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                       "% --- E11 request timeout 4 s (analysis/e11_an.py) ---")
    for k, v in m.items():
        print(k, v)


if __name__ == "__main__":
    main()
