#!/usr/bin/env python3
"""Derive the return gate of rule (3) from the measured scatter of B_hat.

The controller returns to NORMAL only when the share of calm epochs in the last
w epochs exceeds conf_min. Lemma 2 of the Uzhhorod paper asks for a hysteresis
margin larger than twice the measurement noise. On this testbed the return gate
is that margin: a return is allowed only after a calm share above conf_min.

Healthy traces give the scatter of B_hat and of the calm share. Fault traces give
the calm share while a fault is still active. A candidate conf_min is admissible
when it is above the healthy calm-share floor implied by the scatter and below
the calm share that a still-active fault can produce. The latency of an unrun
gate is not claimed.

Output: data/processed/return_rule.json
"""
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e6b  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
HEALTHY = ("e7_baseline", "e7_load_osc")
FAULT = ("e7_fault_ramp", "e7b_tau09_fault_ramp", "e10_flap20", "e10_flap60", "e10_flap120")
W = 6
TAU = 0.09
CONFS = (0.50, 0.70, 0.85)


def series(run):
    variant = {"kind": "slots", "w": W, "theta": 0.5, "hold": 0}
    samples = e6b.evaluate([((str(id(run)), "0"), run)], variant)
    by = {}
    for x in samples:
        by.setdefault(x["e"], []).append((x["t"], x["X"]))
    return [(v[0][0], sum(x for _, x in v) / len(v)) for _, v in sorted(by.items())]


def calm_shares(B, tau, w):
    hist, out = [], []
    for t, b in B:
        hist = (hist + [b <= tau])[-w:]
        out.append((t, b, sum(hist) / len(hist)))
    return out


def fault_span(run):
    spans = []
    for ivs in (run.get("iv") or {}).values():
        spans.extend(ivs)
    if not spans:
        return None, None
    start = min(iv[0] for iv in spans)
    ends = [iv[1] for iv in spans]
    end = None if any(e == float("inf") for e in ends) else max(ends)
    return start, end


def load(raw, configs):
    recs = json.load(open(os.path.join(raw, "results.json"), encoding="utf-8"))
    out = []
    for r in recs:
        if r.get("valid") and r.get("rep", 1) >= 1 and r["config"] in configs:
            d = os.path.join(raw, r["config"], str(r["run_id"]))
            if os.path.isdir(d):
                out.append((r["config"], r["rep"], e6b.prepare(d)))
                print("prepared", r["config"], r["rep"], flush=True)
    return out


def pct(xs, q):
    if not xs:
        return None
    ys = sorted(xs)
    i = min(len(ys) - 1, max(0, int(round(q * (len(ys) - 1)))))
    return ys[i]


def main():
    raw = os.path.join(PAPER, "data", "raw", "campaign")
    healthy = load(raw, HEALTHY)
    fault = load(raw, FAULT)

    b_h, conf_h = [], []
    for cfg, rep, run in healthy:
        rows = calm_shares(series(run), TAU, W)
        b_h.extend(b for _, b, _ in rows)
        conf_h.extend(c for _, _, c in rows)

    sd = statistics.pstdev(b_h) if len(b_h) > 1 else None
    # Lemma 2 margin: 2 * scatter. The scatter used here is the healthy SD of B_hat.
    margin = None if sd is None else 2 * sd

    fault_conf = []
    fault_conf_active = []
    by_cfg = {}
    for cfg, rep, run in fault:
        rows = calm_shares(series(run), TAU, W)
        t0, t1 = fault_span(run)
        active = []
        for t, b, c in rows:
            if t0 is None or t < t0:
                continue
            if t1 is not None and t >= t1:
                continue
            active.append(c)
            fault_conf_active.append(c)
        fault_conf.extend(c for _, _, c in rows)
        by_cfg.setdefault(cfg, []).append({
            "rep": rep,
            "active_conf_median": statistics.median(active) if active else None,
            "active_conf_max": max(active) if active else None,
            "share_active_above": {
                str(cmin): (sum(c > cmin for c in active) / len(active) if active else None)
                for cmin in CONFS
            },
        })

    candidates = []
    for cmin in CONFS:
        healthy_below = sum(c <= cmin for c in conf_h) / len(conf_h)
        active_above = (sum(c > cmin for c in fault_conf_active) / len(fault_conf_active)
                        if fault_conf_active else None)
        candidates.append({
            "conf_min": cmin,
            "healthy_share_not_above": healthy_below,
            "active_fault_share_above": active_above,
        })

    out = {
        "tau": TAU,
        "w": W,
        "healthy_runs": len(healthy),
        "fault_runs": len(fault),
        "healthy_epochs": len(b_h),
        "bhat_healthy_median": statistics.median(b_h),
        "bhat_healthy_sd": sd,
        "bhat_healthy_p95": pct(b_h, 0.95),
        "bhat_healthy_max": max(b_h),
        "lemma2_margin_2sd": margin,
        "calm_healthy_median": statistics.median(conf_h),
        "calm_healthy_min": min(conf_h),
        "calm_healthy_p05": pct(conf_h, 0.05),
        "active_fault_epochs": len(fault_conf_active),
        "calm_active_median": statistics.median(fault_conf_active) if fault_conf_active else None,
        "calm_active_max": max(fault_conf_active) if fault_conf_active else None,
        "candidates": candidates,
        "by_config": by_cfg,
        "reading": (
            "conf_min is admissible only if healthy calm shares stay above it and an active fault "
            "rarely produces a calm share above it. Latency for an unrun gate is not claimed."
        ),
    }
    path = os.path.join(PAPER, "data", "processed", "return_rule.json")
    json.dump(out, open(path, "w", encoding="utf-8"), indent=1)
    print("healthy sd", sd, "max B", max(b_h), "calm min", min(conf_h), "p05", pct(conf_h, 0.05))
    print("active calm median", out["calm_active_median"], "max", out["calm_active_max"])
    for row in candidates:
        print(row)
    print("wrote", path)


if __name__ == "__main__":
    main()
