#!/usr/bin/env python3
"""E7b: replay of the Random Forest selector of the Uzhhorod paper on stand telemetry.

The testbed cannot run PoS or PBFT (Besu has neither, notes/DECISIONS.md D1), so the ML part of
the adaptive mechanism cannot be tested end to end. What can be tested is its DECISION layer on
real measurements: every 10 s epoch of a recorded run gives the seven features of the model

    tps_current   committed tx/s over the last 30 s (ledger counter)
    tps_predicted persistence forecast (= tps_current); the paper's 5-min predictor is not used
    latency       mean inclusion latency (ms) of the transactions committed in the last 30 s
    byzantine_    B_hat from the block-level detector (analysis/detector.py)
    cpu_usage     mean over validators of 1 - d(idle)/d(total) of the host, last 30 s
    ram_usage     NOT recorded -> constant 70 % (training mean); 40 and 90 % as sensitivity
    hour          UTC hour of the epoch

and the controllers of the paper (select_with_hysteresis of ml_model.py, run unchanged) are driven
with them:  RF (the published model), THR (the same hysteresis machinery, classifier replaced by
the hard thresholds B>0.14 -> PBFT, B<0.08 and TPS>800 -> PoS, else QBFT), and each of them with
the true faulty share B_true instead of B_hat (oracle detector). Nothing is actuated; the output is
the decision stream.

Usage: rf_replay.py [--rf-dir DIR] [--raw DIR] [--out FILE] [--numbers FILE]
"""
import argparse
import glob
import json
import math
import os
import sys
import types
import warnings

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import detector  # noqa: E402
from detector import _jlines, fault_intervals  # noqa: E402
from faults_an import generator_dir  # noqa: E402

warnings.filterwarnings("ignore", message="X does not have valid feature names")
PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
TAU, DT, W = 0.14, 10.0, 6
RAM_DEFAULT = 70.0
FEATURES = ["tps_current", "tps_predicted", "latency", "byzantine_ratio", "cpu_usage",
            "ram_usage", "hour"]


# ----------------------------------------------------------------------------- controllers
def load_classes(rf_dir):
    for name in ("matplotlib", "matplotlib.pyplot", "seaborn"):      # plotting is not needed
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.path.insert(0, os.path.join(rf_dir, "code"))
    import ml_model
    Sel = ml_model.ConsensusSelector

    class Thr(Sel):
        """Same dwell time, hysteresis and override; the classifier is a hard threshold rule."""

        def predict(self, m):
            b, tp = m["byzantine_ratio"], m["tps_predicted"]
            if b > self.BYZANTINE_HIGH:
                return "PBFT", 1.0
            if b < self.BYZANTINE_LOW and (tp > self.TPS_HIGH or
                                          (self.current_consensus == "PoS" and tp > self.TPS_LOW)):
                return "PoS", 1.0
            return "QBFT", 1.0

    return Sel, Thr


def make(cls, model_path=None):
    s = cls()
    if model_path:
        import io
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            s.load_model(model_path)
    return s


def drive(sel, trace, key, ram=RAM_DEFAULT, lat_clip=False, cpu_clip=False):
    sel.current_consensus, sel.last_switch_time = "QBFT", trace[0]["t"] - 1e3
    modes, sw = [], []
    for e in trace:
        m = dict(tps_current=e["tps"], tps_predicted=e["tps"], latency=e["lat_ms"],
                 byzantine_ratio=e[key], cpu_usage=e["cpu"], ram_usage=ram, hour=e["hour"])
        if lat_clip:
            m["latency"] = min(max(m["latency"], 5.0), 100.0)
        if cpu_clip:
            m["cpu_usage"] = min(max(m["cpu_usage"], 15.0), 95.0)
        c, _, s = sel.select_with_hysteresis(m, e["t"])
        modes.append(c)
        sw.append(bool(s))
    return modes, sw


# ----------------------------------------------------------------------------- telemetry
def block_table(gen):
    rows = [json.loads(x) for x in open(os.path.join(gen, "blocks.jsonl")) if x.strip()]
    return sorted(rows, key=lambda b: b["number"])


def latency_series(gen, blocks, times):
    """Mean inclusion latency (ms) of transactions in blocks stamped in (t-30, t]."""
    p = os.path.join(gen, "submissions.csv.gz")
    if not os.path.exists(p):
        return [float("nan")] * len(times)
    df = pd.read_csv(p, usecols=["t_send", "ok", "block"])
    df = df[(df.ok == 1) & df.block.notna()]
    ts = {b["number"]: b["timestamp"] for b in blocks}
    df = df.assign(bt=df.block.map(ts)).dropna(subset=["bt"])
    lat = (df.bt - df.t_send).clip(lower=0).to_numpy() * 1000.0
    bt = df.bt.to_numpy()
    order = np.argsort(bt)
    bt, lat = bt[order], lat[order]
    out = []
    for t in times:
        i, j = np.searchsorted(bt, t - 30.0, "right"), np.searchsorted(bt, t, "right")
        out.append(float(lat[i:j].mean()) if j > i else float("nan"))
    return out


def cpu_series(run_dir, times):
    util = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        rp = os.path.join(d, "role")
        if not (os.path.exists(rp) and open(rp).read().strip() == "validator"):
            continue
        f = os.path.join(d, "resources.csv")
        if not os.path.exists(f):
            continue
        r = pd.read_csv(f, usecols=["t", "sys_total", "sys_idle"])
        t, tot, idle = r.t.to_numpy(), r.sys_total.to_numpy(), r.sys_idle.to_numpy()
        u = []
        for x in times:
            j = np.searchsorted(t, x, "right") - 1
            i = np.searchsorted(t, x - 30.0, "left")
            if j <= i or tot[j] == tot[i]:
                u.append(float("nan"))
            else:
                u.append(100.0 * (1.0 - (idle[j] - idle[i]) / (tot[j] - tot[i])))
        util.append(u)
    return list(np.nanmean(np.array(util), axis=0)) if util else [float("nan")] * len(times)


def rate(blocks_ts, blocks_tx, t, win=30.0):
    i, j = np.searchsorted(blocks_ts, t - win, "right"), np.searchsorted(blocks_ts, t, "right")
    return float(blocks_tx[i:j].sum()) / win


def trace_e7(run_dir):
    gen = generator_dir(run_dir)
    cfg = json.load(open(os.path.join(gen, "config.json")))
    sw = _jlines(os.path.join(gen, "switches.jsonl"))
    ep = [e for e in sw if e["event"] == "epoch"]
    nodes = json.load(open(os.path.join(gen, "nodes.json")))
    rank_of = {x["address"].lower(): x["rank"] for x in nodes}
    faults = []
    for d in glob.glob(os.path.join(run_dir, "run-job-*")):
        faults += _jlines(os.path.join(d, "faults.jsonl"))
    iv = fault_intervals(faults)

    def faulty_at(t):
        return {r for r, lst in iv.items() for (a, b, _) in lst if a <= t < b}

    rows = []
    for e in ep:
        cur = e["validators"]
        bad = faulty_at(e["t"])
        share = sum(rank_of.get(a) in bad for a in cur) / len(cur) if cur else 0.0
        rows.append({"t": e["t"], "B_hat": e["B"], "B_true": share})
    return gen, cfg, rows


def trace_detector(run_dir):
    gen = generator_dir(run_dir)
    cfg = json.load(open(os.path.join(gen, "config.json")))
    det = detector.analyse(run_dir)
    by_e = {}
    for s in det["samples"]:
        by_e.setdefault(s["e"], []).append(s)
    rows = []
    for ep in det["epochs"]:
        ss = by_e.get(ep["e"], [])
        truth = sum(1 for s in ss if s["faulty"]) / len(ss) if ss else 0.0
        rows.append({"t": ep["t_end"], "B_hat": ep["B_hat"], "B_true": truth})
    return gen, cfg, rows


def build_trace(run_dir, kind):
    gen, cfg, rows = (trace_e7 if kind == "e7" else trace_detector)(run_dir)
    steps = _jlines(os.path.join(gen, "steps.jsonl"))       # keep the loaded interval only
    lo = min(s["window"][0] for s in steps)
    hi = max(s["window"][1] for s in steps)
    rows = [r for r in rows if lo <= r["t"] <= hi]
    blocks = block_table(gen)
    ts = np.array([b["timestamp"] for b in blocks])
    tx = np.array([b["tx"] for b in blocks], dtype=float)
    times = [r["t"] for r in rows]
    lat = latency_series(gen, blocks, times)
    cpu = cpu_series(run_dir, times)
    for r, l, c in zip(rows, lat, cpu):
        r["tps"] = rate(ts, tx, r["t"])
        r["lat_ms"] = l if l == l else 0.0                 # no committed tx in the window
        r["cpu"] = c if c == c else 25.0
        r["hour"] = int(pd.Timestamp(r["t"], unit="s", tz="UTC").hour)
    return rows


# ----------------------------------------------------------------------------- metrics
def settled_over(trace, w_s=W * DT):
    """Epochs where the true faulty share has been above tau for at least w*dt."""
    out, start = [], None
    for e in trace:
        if e["B_true"] > TAU:
            start = e["t"] if start is None else start
            out.append(e["t"] - start >= w_s)
        else:
            start = None
            out.append(False)
    return out


def calm_after_over(trace, w_s=W * DT):
    """Epochs with true share <= tau and no over-tau epoch within the last w*dt (no lag excuse)."""
    out, last = [], -1e18
    for e in trace:
        if e["B_true"] > TAU:
            last = e["t"]
        out.append(e["B_true"] <= TAU and e["t"] - last > w_s)
    return out


def evaluate(modes, sw, trace):
    so, ca = settled_over(trace), calm_after_over(trace)
    T = trace[-1]["t"] - trace[0]["t"] if len(trace) > 1 else 0.0
    n = len(modes)
    live = [e["tps"] > 50 for e in trace]               # blocks are being committed
    so_live = [s and lv for s, lv in zip(so, live)]
    return {"switches": int(sum(sw)), "T_s": T,
            "share": {m: sum(1 for x in modes if x == m) / n for m in ("QBFT", "PoS", "PBFT")},
            "over_epochs": int(sum(so)), "over_live_epochs": int(sum(so_live)),
            "pbft_hit": (sum(1 for m, s in zip(modes, so) if s and m == "PBFT") / sum(so)
                         if sum(so) else None),
            "pbft_hit_live": (sum(1 for m, s in zip(modes, so_live) if s and m == "PBFT") /
                              sum(so_live) if sum(so_live) else None),
            "calm_epochs": int(sum(ca)),
            "pbft_false": (sum(1 for m, c in zip(modes, ca) if c and m == "PBFT") / sum(ca)
                           if sum(ca) else None)}


def train_ranges(rf_dir):
    d = pd.read_csv(os.path.join(rf_dir, "training_data.csv"))
    r = {c: (float(d[c].min()), float(d[c].max())) for c in FEATURES}
    r["byzantine_ratio"] = (0.0, r["byzantine_ratio"][1])      # B = 0 is a valid input
    return r


def ood_share(trace, rng):
    cols = {"tps_current": "tps", "latency": "lat_ms", "cpu_usage": "cpu", "byzantine_ratio": "B_hat"}
    out = {}
    for f, k in cols.items():
        lo, hi = rng[f]
        out[f] = sum(1 for e in trace if not lo <= e[k] <= hi) / len(trace)
    out["any"] = sum(1 for e in trace if any(not rng[f][0] <= e[k] <= rng[f][1]
                                             for f, k in cols.items())) / len(trace)
    return out


# ----------------------------------------------------------------------------- main
def pick_runs(raw, recs):
    runs = []
    for r in recs:
        c = r["config"]
        if not r.get("valid"):
            continue
        d = os.path.join(raw, c, str(r["run_id"]))
        if not os.path.isdir(d):
            continue
        if c.startswith("e7_"):
            runs.append((c, "e7", d, r["run_id"]))
        elif c.startswith("e5_") or c == "e4_n10":
            runs.append((c, "det", d, r["run_id"]))
    return runs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rf-dir", default=os.path.join(os.path.dirname(PAPER), "_external",
                                                      "adaptive_consensus_paper"))
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "rf_replay.json"))
    ap.add_argument("--numbers", default=os.path.join(PAPER, "numbers.tex"))
    a = ap.parse_args()
    Sel, Thr = load_classes(a.rf_dir)
    rng = train_ranges(a.rf_dir)
    models = {"rf": os.path.join(a.rf_dir, "consensus_model.pkl"),
              "rf_code": os.path.join(a.rf_dir, "code", "consensus_model.pkl")}
    recs = [r for r in json.load(open(os.path.join(a.raw, "results.json"))) if r.get("rep", 1) >= 1]
    res = []
    for cfg, kind, d, rid in pick_runs(a.raw, recs):
        try:
            tr = build_trace(d, kind)
        except Exception as exc:
            print("skip", cfg, rid, repr(exc)[:120])
            continue
        if len(tr) < 10:
            continue
        item = {"config": cfg, "run": rid, "epochs": len(tr), "ood": ood_share(tr, rng)}
        ctl = {"rf": (make(Sel, models["rf"]), "B_hat"), "thr": (make(Thr), "B_hat"),
               "rf_oracle": (make(Sel, models["rf"]), "B_true"), "thr_oracle": (make(Thr), "B_true"),
               "rf_code": (make(Sel, models["rf_code"]), "B_hat")}
        modes = {}
        for name, (s, key) in ctl.items():
            modes[name], sw = drive(s, tr, key)
            item[name] = evaluate(modes[name], sw, tr)
        item["agree_rf_thr"] = float(np.mean([x == y for x, y in zip(modes["rf"], modes["thr"])]))
        item["agree_rf_oracle"] = float(np.mean([x == y for x, y in zip(modes["rf"], modes["rf_oracle"])]))
        item["agree_thr_oracle"] = float(np.mean([x == y for x, y in zip(modes["thr"], modes["thr_oracle"])]))
        # sensitivity of the RF decision (with hysteresis) to the features the stand cannot supply
        for tag, kw in (("ram40", dict(ram=40.0)), ("ram90", dict(ram=90.0)),
                        ("clip", dict(lat_clip=True, cpu_clip=True))):
            m2, sw2 = drive(make(Sel, models["rf"]), tr, "B_hat", **kw)
            item[f"rf_{tag}"] = {"agree_with_rf": float(np.mean([x == y for x, y in zip(m2, modes['rf'])])),
                                 "switches": int(sum(sw2))}
        item["tps_median"] = float(np.median([e["tps"] for e in tr]))
        item["lat_ms_median"] = float(np.median([e["lat_ms"] for e in tr]))
        res.append(item)
        print(f"{cfg}#{rid}: epochs={len(tr)} sw rf/thr/orc={item['rf']['switches']}/"
              f"{item['thr']['switches']}/{item['rf_oracle']['switches']} "
              f"agree={item['agree_rf_thr']:.2f} ood={item['ood']['any']:.2f}", flush=True)
    summ = summarise(res)
    mdl = make(Sel, models["rf"]).model
    summ["model"] = {"trees": int(mdl.n_estimators), "depth": int(mdl.max_depth),
                     "importance": dict(zip(FEATURES, map(float, mdl.feature_importances_)))}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump({"runs": res, "summary": summ, "ram_default": RAM_DEFAULT,
               "train_ranges": rng}, open(a.out, "w"), indent=1)
    update_numbers(a.numbers, macros(summ))
    print(json.dumps(summ, indent=1))


def wavg(vals, ws):
    ok = [(v, w) for v, w in zip(vals, ws) if v is not None]
    return sum(v * w for v, w in ok) / sum(w for _, w in ok) if ok else None


def boot_ratio(rr, a, b, M=4000, seed=11):
    """Run-level bootstrap of (switches of a) / (switches of b); point value and 90 % interval."""
    sa = np.array([r[a]["switches"] for r in rr], float)
    sb = np.array([r[b]["switches"] for r in rr], float)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(M):
        i = rng.integers(0, len(rr), len(rr))
        if sb[i].sum() > 0:
            vals.append(sa[i].sum() / sb[i].sum())
    return [float(sa.sum() / sb.sum()) if sb.sum() else None,
            float(np.quantile(vals, 0.05)), float(np.quantile(vals, 0.95))]


def summarise(res):
    groups = {"e7": [r for r in res if r["config"].startswith("e7_")],
              "faults": [r for r in res if not r["config"].startswith("e7_")], "all": res}
    out = {}
    for g, rr in groups.items():
        if not rr:
            continue
        hours = [r["rf"]["T_s"] / 3600 for r in rr]
        ep = [r["epochs"] for r in rr]
        d = {"runs": len(rr), "epochs": int(sum(ep)), "hours": float(sum(hours))}
        for c in ("rf", "thr", "rf_oracle", "thr_oracle", "rf_code"):
            d[f"sw_per_h_{c}"] = sum(r[c]["switches"] for r in rr) / sum(hours)
            d[f"pbft_hit_{c}"] = wavg([r[c]["pbft_hit"] for r in rr], [r[c]["over_epochs"] for r in rr])
            d[f"pbft_false_{c}"] = wavg([r[c]["pbft_false"] for r in rr], [r[c]["calm_epochs"] for r in rr])
            d[f"share_pos_{c}"] = wavg([r[c]["share"]["PoS"] for r in rr], ep)
            d[f"share_pbft_{c}"] = wavg([r[c]["share"]["PBFT"] for r in rr], ep)
        d["over_epochs"] = int(sum(r["rf"]["over_epochs"] for r in rr))
        d["over_live_epochs"] = int(sum(r["rf"]["over_live_epochs"] for r in rr))
        for c in ("rf", "thr"):
            d[f"pbft_hit_live_{c}"] = wavg([r[c]["pbft_hit_live"] for r in rr],
                                           [r[c]["over_live_epochs"] for r in rr])
        d["sw_ratio_rf_thr_ci90"] = boot_ratio(rr, "rf", "thr")
        d["sw_ratio_rf_thr_oracle_ci90"] = boot_ratio(rr, "rf_oracle", "thr_oracle")
        for k in ("agree_rf_thr", "agree_rf_oracle", "agree_thr_oracle"):
            d[k] = wavg([r[k] for r in rr], ep)
        d["ood_any"] = wavg([r["ood"]["any"] for r in rr], ep)
        for f in ("tps_current", "latency", "cpu_usage", "byzantine_ratio"):
            d[f"ood_{f}"] = wavg([r["ood"][f] for r in rr], ep)
        for tag in ("ram40", "ram90", "clip"):
            d[f"agree_{tag}"] = wavg([r[f"rf_{tag}"]["agree_with_rf"] for r in rr], ep)
        d["lat_ms_median"] = float(np.median([r["lat_ms_median"] for r in rr]))
        out[g] = d
    return out


def macros(s):
    a, e7, fa = s.get("all"), s.get("e7"), s.get("faults")
    m = {}
    if e7:
        pass
    for g, tag in ((e7, "Seven"), (fa, "Faults")):
        if g:
            m[f"resRFruns{tag}"] = str(g["runs"])
            m[f"resRFhours{tag}"] = f"{g['hours']:.1f}"
            for c, ct in (("rf", "RF"), ("thr", "Thr"), ("rf_oracle", "RFo"), ("thr_oracle", "Thro")):
                m[f"resRFsw{tag}{ct}"] = f"{g['sw_per_h_' + c]:.1f}"
            m[f"resRFagree{tag}"] = f"{100 * g['agree_rf_thr']:.0f}\\,\\%"
            m[f"resRFpos{tag}"] = f"{100 * g['share_pos_rf']:.0f}\\,\\%"
    if s.get("model"):
        m["resRFimpB"] = f"{100 * s['model']['importance']['byzantine_ratio']:.0f}\\,\\%"
        m["resRFimpLatency"] = f"{100 * s['model']['importance']['latency']:.1f}\\,\\%"
        m["resRFtrees"] = str(s["model"]["trees"])
        m["resRFdepth"] = str(s["model"]["depth"])
    if a:
        m["resRFlatMedian"] = f"{a['lat_ms_median']:.0f}"
        m["resRFoodTps"] = f"{100 * fa['ood_tps_current']:.0f}\\,\\%" if fa else "n/a"
    if fa:
        m["resRFhitFaults"] = f"{100 * fa['pbft_hit_rf']:.0f}\\,\\%"
        m["resRFhitFaultsOracle"] = f"{100 * fa['pbft_hit_rf_oracle']:.0f}\\,\\%"
        m["resRFhitLive"] = f"{100 * fa['pbft_hit_live_rf']:.0f}\\,\\%"
        m["resRFfalseFaults"] = f"{100 * fa['pbft_false_rf']:.0f}\\,\\%"
        m["resRFfalseFaultsOracle"] = f"{100 * fa['pbft_false_rf_oracle']:.1f}\\,\\%"
        m["resRFagreeOracleFaults"] = f"{100 * fa['agree_rf_oracle']:.0f}\\,\\%"
        r, lo, hi = fa["sw_ratio_rf_thr_ci90"]
        m["resRFswRatio"] = f"{r:.2f}\\ [{lo:.2f}, {hi:.2f}]"
        r, lo, hi = fa["sw_ratio_rf_thr_oracle_ci90"]
        m["resRFswRatioOracle"] = f"{r:.2f}\\ [{lo:.2f}, {hi:.2f}]"
    if a:
        m["resRFagreeThr"] = f"{100 * a['agree_rf_thr']:.0f}\\,\\%"
        m["resRFagreeOracle"] = f"{100 * a['agree_rf_oracle']:.0f}\\,\\%"
        m["resRFood"] = f"{100 * a['ood_any']:.0f}\\,\\%"
        m["resRFoodLatency"] = f"{100 * a['ood_latency']:.0f}\\,\\%"
        m["resRFepochs"] = f"{a['epochs']:,}".replace(",", "\\,")
        m["resRFruns"] = str(a["runs"])
        m["resRFclipAgree"] = f"{100 * a['agree_clip']:.0f}\\,\\%"
        m["resRFhit"] = f"{100 * a['pbft_hit_rf']:.0f}\\,\\%" if a["pbft_hit_rf"] is not None else "n/a"
        m["resRFhitOracle"] = (f"{100 * a['pbft_hit_rf_oracle']:.0f}\\,\\%"
                               if a["pbft_hit_rf_oracle"] is not None else "n/a")
    return m


def update_numbers(path, m):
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
        if not any(x.startswith("% --- RF replay") for x in out):
            out.append("% --- RF replay (analysis/rf_replay.py) ---")
        out += new
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
