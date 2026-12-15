#!/usr/bin/env python3
"""Algorithm 1 of the MMC paper (fit of a cost polynomial of degree d) and the
decision for n_t nodes (cases (i)-(iii)), applied to TPSmax_cap of E1 (decision D10).

Input: {n: [TPSmax of each valid run]}.  All logarithms are natural.
"""
import math

import numpy as np
from scipy import optimize, stats

D_TPS, M_FACTOR, N_T = 1398.0, 1.5, 60


def pooled(runs):
    """Per-size geometric means, pooled s of ln TPS divided by sqrt(r), nu = sum(r_i - 1)."""
    ns = sorted(runs)
    logs = {n: np.log(np.asarray(runs[n], float)) for n in ns}
    dof = sum(len(v) - 1 for v in logs.values())
    var = sum(((v - v.mean()) ** 2).sum() for v in logs.values()) / dof
    r = min(len(v) for v in logs.values())
    return {"n": ns, "tps": [float(math.exp(logs[n].mean())) for n in ns],
            "runs": [len(logs[n]) for n in ns], "sd_ln": float(math.sqrt(var)),
            "s": float(math.sqrt(var / r)), "nu": int(dof),
            "sd_ln_per_n": {n: float(logs[n].std(ddof=1)) if len(logs[n]) > 1 else None
                            for n in ns}}


def fit_nnls(n, tps, d):
    """alpha_j >= 0 minimising sum TPS_i^2 (1/TPS_i - sum_j alpha_j n_i^j)^2."""
    n, tps = np.asarray(n, float), np.asarray(tps, float)
    A = np.column_stack([tps * n ** j for j in range(d + 1)])
    alpha, _ = optimize.nnls(A, np.ones_like(tps))
    return alpha


def tps_hat(alpha, n):
    return 1.0 / sum(a * n ** j for j, a in enumerate(alpha))


def beta_hat(alpha, n):
    t = sum(a * n ** j for j, a in enumerate(alpha))
    return n * sum(j * a * n ** (j - 1) for j, a in enumerate(alpha) if j) / t


def curvature(n, tps, s, nu):
    """Unconstrained quadratic WLS; flag if gamma_2 > t * s * sqrt([(X'X)^-1]_33)."""
    n, tps = np.asarray(n, float), np.asarray(tps, float)
    X = np.column_stack([tps, tps * n, tps * n ** 2])
    gamma, *_ = np.linalg.lstsq(X, np.ones_like(tps), rcond=None)
    se = s * math.sqrt(np.linalg.inv(X.T @ X)[2, 2])
    t = stats.t.ppf(0.95, nu)
    return {"gamma": gamma.tolist(), "threshold": t * se, "flag": bool(gamma[2] > t * se)}


def algorithm1(runs, d, n_t=N_T, M=10000, seed=1):
    p = pooled(runs)
    n, tps = p["n"], p["tps"]
    alpha = fit_nnls(n, tps, d)
    t = stats.t.ppf(0.95, p["nu"])
    nk, Tk = n[-1], tps[-1]
    Lk = Tk * math.exp(-t * p["s"])
    rng = np.random.default_rng(seed)
    fitted = np.array([tps_hat(alpha, x) for x in n])
    F = []
    for _ in range(M):
        star = fitted * np.exp(p["s"] * rng.standard_normal(len(n)))
        a = fit_nnls(n, star, d)
        if a.sum() > 0:
            F.append(tps_hat(a, n_t))
    out = {"d": d, "alpha": alpha.tolist(), "tps_hat_nt": tps_hat(alpha, n_t),
           "beta_hat_nr": beta_hat(alpha, nk), "L_r": Lk, "n_r": nk, "TPS_r": Tk,
           "B_hat": Tk * (nk / n_t) ** d, "B_lcb": Lk * (nk / n_t) ** d,
           "L_F": float(np.quantile(F, 0.05)) if F else None, "t": t,
           "residuals_rel": [float(f / x - 1) for f, x in zip(fitted, tps)], **p}
    if d == 1:
        out["curvature"] = curvature(n, tps, p["s"], p["nu"])
    return out


def decision(fit1, fit2, d_justified=2, m=M_FACTOR, D=D_TPS, n_t=N_T):
    """Cases (i)-(iii) of the MMC paper (Section 8)."""
    mD = m * D
    if d_justified == 1:
        ok = fit1["L_r"] >= mD * n_t / fit1["n_r"]
        case = "i"
        need = mD * n_t / fit1["n_r"]
    elif d_justified == 2:
        ok = fit2["L_r"] >= mD * (n_t / fit2["n_r"]) ** 2
        case = "ii"
        need = mD * (n_t / fit2["n_r"]) ** 2
    else:
        return {"case": "iii", "certified": False, "mD": mD}
    return {"case": case, "certified": bool(ok), "mD": mD, "L_r_required": need,
            "L_r": fit2["L_r"], "shortfall_factor": need / fit2["L_r"]}


def heldout(runs, n_out=10, d_list=(1, 2)):
    """E3: calibrate on n < n_out, bound for n_out from L at the largest calibration size."""
    cal = {n: v for n, v in runs.items() if n < n_out}
    p = pooled(cal)
    t = stats.t.ppf(0.95, p["nu"])
    nr, Lr = p["n"][-1], p["tps"][-1] * math.exp(-t * p["s"])
    measured = float(math.exp(np.mean(np.log(runs[n_out])))) if n_out in runs else None
    res = {"n_r": nr, "L_r": Lr, "measured": measured}
    for d in d_list:
        b = Lr * (nr / n_out) ** d
        res[f"B{d}_lcb"] = b
        res[f"held_d{d}"] = None if measured is None else bool(b <= measured)
    return res
