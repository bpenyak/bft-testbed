#!/usr/bin/env python3
"""Theorem 2': what detector does the override rule of the Uzhhorod paper need?

Theorem 2 of the Uzhhorod paper bounds the probability that the window mean of B_hat stays
below tau although k of n validators are faulty:
    mu_B  = (p_d k + p_f (n - k)) / n,   eps = mu_B - tau            (applicable iff eps > 0)
    n_eff = n / (1 + (n - 1) rho)                                    (rho > 0: saturates, Th. 2')
    Hoeffding: exp(-2 n_eff w eps^2);   Bernstein: exp(-(n_eff w eps^2 / 2) / (sigma^2 + eps/3))
with sigma^2 = (k p_d (1 - p_d) + (n - k) p_f (1 - p_f)) / n  (same formulas as e7_an.theorem2).

This script inverts the bound: for n, k, w, rho and the measured p_f it returns the minimum p_d
for which the bound is <= delta (default 0.05), and the bound the measured detector reaches.
Inputs: data/processed/summary.json (e6.steady); output: data/processed/theorem2prime.json and
the \\resTtwo* macros of numbers.tex.

Usage: theorem2prime.py [--delta 0.05] [--numbers FILE]
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from e7_an import theorem2  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
TAU = 0.14
NW = {3: "Three", 6: "Six", 7: "Seven", 9: "Nine", 10: "Ten", 13: "Thirteen", 1: "One", 2: "Two"}


def n_eff(n, rho):
    return n / (1 + (n - 1) * rho) if rho > 0 else n


def req_hoeffding(n, k, w, rho, p_f, delta, tau=TAU):
    """Smallest p_d with exp(-2 n_eff w eps^2) <= delta (None when it exceeds 1)."""
    eps = math.sqrt(math.log(1 / delta) / (2 * n_eff(n, rho) * w))
    p_d = (n * (tau + eps) - p_f * (n - k)) / k
    return p_d if p_d <= 1 else None


def req_bernstein(n, k, w, rho, p_f, delta, tau=TAU):
    """Same for the Bernstein bound (bisection; the bound decreases in p_d)."""
    def bound(p_d):
        t = theorem2(p_d, p_f, rho, n, k, w, tau)
        return t["bernstein"] if t["applicable"] else 1.0
    if bound(1.0) > delta:
        return None
    lo, hi = p_f, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if bound(mid) <= delta else (mid, hi)
    return hi


def fmt(x):
    return "n/a" if x is None else f"{x:.2f}"


def build(e6, delta):
    p_d, p_f, rho = e6["p_d"], e6["p_f"], e6["rho"]
    rhos = {"A": 0.0, "B": 0.05, "C": rho}
    grid, m = [], {}
    for n in (7, 10, 13):
        for k in (1, 2, 3):
            for w in (3, 6, 9):
                row = {"n": n, "k": k, "w": w, "share": k / n, "need_override": k / n > TAU}
                for tag, r in rhos.items():
                    row[f"req_h_{tag}"] = req_hoeffding(n, k, w, r, p_f, delta)
                    row[f"req_b_{tag}"] = req_bernstein(n, k, w, r, p_f, delta)
                cur = theorem2(p_d, p_f, rho, n, k, w, TAU)
                row["current"] = {x: cur.get(x) for x in ("applicable", "mu_B", "eps0", "n_eff",
                                                           "hoeffding", "bernstein")}
                grid.append(row)
                if w == 6:
                    base = f"resTtwoN{NW[n]}K{NW[k]}"
                    for tag in rhos:
                        m[f"{base}Req{tag}"] = fmt(row[f"req_h_{tag}"])
                    m[f"{base}Cur"] = ("n/a" if not cur["applicable"]
                                       else f"{cur['hoeffding']:.2f}")
                    m[f"{base}Mu"] = f"{cur['mu_B']:.3f}"
    # headline case n = 10, k = 2 (B = 0.2 > tau), w = 3, 6, 9
    for w in (3, 6, 9):
        row = next(x for x in grid if x["n"] == 10 and x["k"] == 2 and x["w"] == w)
        for tag in rhos:
            m[f"resTtwoHeadW{NW[w]}Req{tag}"] = fmt(row[f"req_h_{tag}"])
            m[f"resTtwoHeadW{NW[w]}ReqBern{tag}"] = fmt(row[f"req_b_{tag}"])
    # smallest k at n = 10 for which the measured detector makes the theorem applicable / <= delta
    def kmin(cond):
        for k in range(1, 11):
            t = theorem2(p_d, p_f, rho, 10, k, 6, TAU)
            if cond(t):
                return k
        return None
    k_app = kmin(lambda t: t["applicable"])
    k_ok = kmin(lambda t: t["applicable"] and t["hoeffding"] <= delta)
    m["resTtwoKApplicable"] = str(k_app) if k_app else "n/a"
    m["resTtwoKDelta"] = str(k_ok) if k_ok else "n/a"
    # best case at n = 10, k = 2: a perfect detector (p_d = 1) with the measured p_f, rho
    perf = theorem2(1.0, p_f, rho, 10, 2, 6, TAU)
    m["resTtwoPerfectHoeff"] = f"{perf['hoeffding']:.2f}"
    m["resTtwoPerfectBern"] = f"{perf['bernstein']:.2f}"
    # scale: B = 0.2 at n = 30 and n = 60, measured detector, w = 6 and w = 18
    scale = []
    for n, k in ((10, 2), (30, 6), (60, 12)):
        for w in (6, 18):
            t = theorem2(p_d, p_f, rho, n, k, w, TAU)
            scale.append({"n": n, "k": k, "w": w, "current": t,
                          "req_h": req_hoeffding(n, k, w, rho, p_f, delta),
                          "req_b": req_bernstein(n, k, w, rho, p_f, delta)})
    for n, w, nm, wm in ((30, 6, "Thirty", "Six"), (60, 6, "Sixty", "Six"),
                         (30, 18, "Thirty", "Eighteen"), (60, 18, "Sixty", "Eighteen")):
        s = next(x for x in scale if x["n"] == n and x["w"] == w)
        m[f"resTtwoScaleN{nm}W{wm}Bern"] = ("n/a" if not s["current"]["applicable"]
                                            else f"{s['current']['bernstein']:.3f}")
        m[f"resTtwoScaleN{nm}W{wm}Req"] = fmt(s["req_b"])
    # E[B_hat] = p_d B + p_f (1 - B) depends on the faulty share B = k/n only: the measured
    # detector under-reads B, so tau = 0.14 is reached only above B* (whatever n is), and the
    # share B = 0.2 (k = 2 of 10) is applicable only for p_d above p_d*.
    b_star = (TAU - p_f) / (p_d - p_f) if p_d > p_f else None
    m["resTtwoBstar"] = f"{b_star:.3f}" if b_star else "n/a"
    m["resTtwoKStarTen"] = str(math.ceil(b_star * 10 - 1e-9)) if b_star else "n/a"
    m["resTtwoPdStar"] = f"{(TAU - p_f * 0.8) / 0.2:.2f}"
    m["resTtwoTauCal"] = f"{p_d * 0.2 + p_f * 0.8:.3f}"
    # measured detector, headline case
    head = theorem2(p_d, p_f, rho, 10, 2, 6, TAU)
    m["resTtwoHeadMu"] = f"{head['mu_B']:.3f}"
    m["resTtwoHeadEps"] = f"{head['eps0']:.3f}"
    m["resTtwoDelta"] = f"{delta:.2f}"
    # sensitivity: what the independence assumption (rho = 0) would claim, and n_eff cap
    m["resTtwoNeffCap"] = f"{1 / rho:.1f}" if rho > 0 else "n/a"     # limit of n_eff for n -> inf
    return {"delta": delta, "tau": TAU, "p_d": p_d, "p_f": p_f, "rho": rho,
            "k_applicable_n10": k_app, "k_delta_n10": k_ok, "scale": scale, "grid": grid}, m


def update_numbers(path, m, header):
    lines = open(path, encoding="utf-8").read().splitlines()
    done, out = set(), []
    for ln in lines:
        if ln.startswith("\\newcommand{\\res"):
            name = ln[len("\\newcommand{\\"):ln.index("}")]
            if name in m:
                ln = f"\\newcommand{{\\{name}}}{{{m[name]}}}"
                done.add(name)
        out.append(ln)
    new = [f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in m.items() if k not in done]
    if new:
        if header not in out:
            out.append(header)
        out += new
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delta", type=float, default=0.05)
    ap.add_argument("--summary", default=os.path.join(PAPER, "data", "processed", "summary.json"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "theorem2prime.json"))
    ap.add_argument("--numbers", default=os.path.join(PAPER, "numbers.tex"))
    a = ap.parse_args()
    e6 = json.load(open(a.summary))["e6"]["steady"]
    res, m = build(e6, a.delta)
    json.dump(res, open(a.out, "w"), indent=1)
    update_numbers(a.numbers, m, "% --- Theorem 2' (analysis/theorem2prime.py) ---")
    print(json.dumps({k: v for k, v in res.items() if k != "grid"}, indent=1))
    for r in res["grid"]:
        if r["w"] == 6:
            print(r["n"], r["k"], "share", round(r["share"], 2), "req_h",
                  [fmt(r[f"req_h_{t}"]) for t in "ABC"], "req_b",
                  [fmt(r[f"req_b_{t}"]) for t in "ABC"],
                  "cur", r["current"]["applicable"], round(r["current"]["hoeffding"] or 0, 3))
    print(len(m), "macros")


if __name__ == "__main__":
    main()
