#!/usr/bin/env python3
"""Offline replay of rule (3) on recorded E7 traces over a grid of w, T_min and conf_min.

The detector is the slot rule used by the controller (D0, theta = 0.5). Changing w
changes both the detector window and the confidence history, as in controller.py.
tau is held at 0.09, the threshold that flags one validator at n = 10, and at 0.14,
the threshold of the original rule.

Healthy runs (e7_baseline, e7_load_osc): every PROTECT is false.
Fault runs (e7_fault_ramp, e7b_tau09_fault_ramp): delay from the first fault to the
first epoch with B_hat > tau, switch count, and the share of post-fault epochs in
PROTECT. The latency requirement itself is not recomputed: p95 was measured only
for the parameter values that were actually run.

Output: data/processed/param_replay.json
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
FAULT = ("e7_fault_ramp", "e7b_tau09_fault_ramp")
W_GRID = (4, 6, 8, 12)
T_GRID = (10.0, 18.5, 20.0, 30.0, 40.0)
C_GRID = (0.50, 0.70, 0.85)
TAUS = (0.09, 0.14)


def series(run, w):
    variant = {"kind": "slots", "w": w, "theta": 0.5, "hold": 0}
    samples = e6b.evaluate([((str(id(run)), "0"), run)], variant)
    by = {}
    for x in samples:
        by.setdefault(x["e"], []).append((x["t"], x["X"]))
    return [(v[0][0], sum(x for _, x in v) / len(v)) for _, v in sorted(by.items())]


def replay(B, tau, t_min, conf_min, w):
    mode, t_last, hist = "NORMAL", None, []
    switches, protect_epochs = 0, 0
    modes = []
    for t, b in B:
        hist = (hist + [b <= tau])[-w:]
        conf = sum(hist) / len(hist)
        if b > tau:
            new = "PROTECT"
        elif mode != "NORMAL" and (t_last is None or t - t_last >= t_min) and conf > conf_min:
            new = "NORMAL"
        else:
            new = mode
        if new != mode:
            switches += 1
            mode, t_last = new, t
        protect_epochs += mode == "PROTECT"
        modes.append((t, mode, b))
    return {"switches": switches, "protect_epochs": protect_epochs, "epochs": len(B), "modes": modes}


def fault_onset(run):
    starts = [iv[0] for ivs in (run.get("iv") or {}).values() for iv in ivs]
    return min(starts) if starts else None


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


def main():
    raw = os.path.join(PAPER, "data", "raw", "campaign")
    healthy = load(raw, HEALTHY)
    fault = load(raw, FAULT)
    # cache B series per run and w
    series_h = {(cfg, rep, w): series(run, w) for cfg, rep, run in healthy for w in W_GRID}
    series_f = {(cfg, rep, w): series(run, w) for cfg, rep, run in fault for w in W_GRID}
    onset = {(cfg, rep): fault_onset(run) for cfg, rep, run in fault}

    rows = []
    for tau in TAUS:
        for w in W_GRID:
            for t_min in T_GRID:
                for conf in C_GRID:
                    h_prot = h_sw = h_ep = 0
                    hours = 0.0
                    for cfg, rep, run in healthy:
                        B = series_h[(cfg, rep, w)]
                        got = replay(B, tau, t_min, conf, w)
                        h_prot += got["protect_epochs"]
                        h_sw += got["switches"]
                        h_ep += got["epochs"]
                        hours += got["epochs"] * 10.0 / 3600
                    delays, shares, f_sw = [], [], []
                    missed = 0
                    for cfg, rep, run in fault:
                        B = series_f[(cfg, rep, w)]
                        got = replay(B, tau, t_min, conf, w)
                        t0 = onset[(cfg, rep)]
                        after = [m for m in got["modes"] if t0 is not None and m[0] >= t0]
                        first = next((m[0] for m in after if m[2] > tau), None)
                        if first is None:
                            missed += 1
                        else:
                            delays.append(first - t0)
                        if after:
                            shares.append(sum(m[1] == "PROTECT" for m in after) / len(after))
                        f_sw.append(got["switches"])
                    row = {
                        "tau": tau, "w": w, "t_min": t_min, "conf_min": conf,
                        "healthy_runs": len(healthy),
                        "healthy_hours": hours,
                        "false_protect_epochs": h_prot,
                        "false_switches": h_sw,
                        "false_protect_share": (h_prot / h_ep) if h_ep else None,
                        "fault_runs": len(fault),
                        "fault_missed": missed,
                        "delay_median_s": statistics.median(delays) if delays else None,
                        "protect_share_median": statistics.median(shares) if shares else None,
                        "fault_switches_median": statistics.median(f_sw) if f_sw else None,
                    }
                    rows.append(row)
                    print(tau, w, t_min, conf, "false_sw", h_sw,
                          "miss", missed, "delay", row["delay_median_s"], flush=True)

    used = [r for r in rows if r["w"] == 6 and r["t_min"] == 20.0 and r["conf_min"] == 0.70]
    out = {
        "detector": "D0 slots, theta 0.5",
        "healthy_configs": list(HEALTHY),
        "fault_configs": list(FAULT),
        "note": "Latency requirement is not recomputed offline. False switches are counted on healthy traces only.",
        "used_rule": used,
        "grid": rows,
    }
    path = os.path.join(PAPER, "data", "processed", "param_replay.json")
    json.dump(out, open(path, "w", encoding="utf-8"), indent=1)
    print("wrote", path)


if __name__ == "__main__":
    main()
