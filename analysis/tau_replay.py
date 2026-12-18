#!/usr/bin/env python3
"""Replay of rule (3) with a lower override threshold on the healthy E7 runs.

With n = 10 one flagged validator is B = 0.1 <= tau = 0.14, so the controller tolerates a single
omission fault (E7/E5: p95 latency 2 s -> 10.5 s). Lowering tau below 1/n (here 0.09) makes one
flag enough for PROTECT; the price is every false flag. On the fault-free runs (e7_baseline,
e7_load_osc: 5 + 5 runs of 20 min, no actuation) every PROTECT is false, so its rate per hour
can be replayed offline from the detector series B_hat (e6b.py features):
    PROTECT if B > tau; NORMAL if PROTECT and t - t_last >= T_min and conf > conf_min,
    conf = share of the last w epochs with B <= tau        (controller.py, unchanged)
Detectors: D0 (slots, w=6, theta=0.5) and the E6b candidates `last` (most recent own slot missed).
Output: data/processed/tau_replay.json and \\resTau* macros.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e6b  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
DET = {"D0": {"kind": "slots", "w": 6, "theta": 0.5, "hold": 0},
       "L6": {"kind": "last", "w": 6, "hold": 0},
       "L12": {"kind": "last", "w": 12, "hold": 0}}


DNAME = {"D0": "DZero", "L6": "LSix", "L12": "LTwelve"}      # no digits in macro names
TNAME = {0.14: "Fourteen", 0.09: "Nine"}


def series(run, variant):
    """B_hat per epoch from the samples of e6b.evaluate (all epochs after the settle time)."""
    s = e6b.evaluate([((str(id(run)), "0"), run)], variant)
    by = {}
    for x in s:
        by.setdefault(x["e"], []).append((x["t"], x["X"]))
    return [(v[0][0], sum(x for _, x in v) / len(v)) for _, v in sorted(by.items())]


def replay(B, tau, t_min=20.0, conf_min=0.70, w=6):
    mode, t_last, hist, n_prot = "NORMAL", None, [], 0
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
            n_prot += new == "PROTECT"
            mode, t_last = new, t
    return n_prot, sum(b > tau for _, b in B)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "tau_replay.json"))
    a = ap.parse_args()
    recs = json.load(open(os.path.join(a.raw, "results.json")))
    runs = []
    for r in recs:
        if r.get("valid") and r["config"] in ("e7_baseline", "e7_load_osc"):
            d = os.path.join(a.raw, r["config"], str(r["run_id"]))
            if os.path.isdir(d):
                runs.append((r["config"], e6b.prepare(d)))
    print(len(runs), "healthy runs")
    out, m = {}, {"resTauRuns": str(len(runs))}
    for det, v in DET.items():
        for tau in (0.14, 0.09):
            hours = n_p = n_over = n_ep = 0
            for cfg, run in runs:
                B = series(run, v)
                p, o = replay(B, tau)
                n_p, n_over, n_ep = n_p + p, n_over + o, n_ep + len(B)
                hours += len(B) * 10.0 / 3600
            out[f"{det}_tau{tau}"] = {"protect": n_p, "epochs_over": n_over, "epochs": n_ep,
                                     "hours": hours, "per_hour": n_p / hours}
            key = f"resTau{DNAME[det]}T{TNAME[tau]}"
            m[key + "PerH"] = f"{n_p / hours:.1f}"
            m[key + "Over"] = f"{100 * n_over / n_ep:.1f}\\,\\%"
            print(det, tau, out[f"{det}_tau{tau}"], flush=True)
    m["resTauHours"] = f"{hours:.1f}"
    json.dump(out, open(a.out, "w"), indent=1)
    update_numbers(os.path.join(PAPER, "numbers.tex"), m,
                   "% --- tau replay on healthy runs (analysis/tau_replay.py) ---")


if __name__ == "__main__":
    main()
