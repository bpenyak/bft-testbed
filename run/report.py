#!/usr/bin/env python3
"""Report job of run.yml: one experimental run -> report.json + REPORT.md.

Validity gates evaluated here (notes/SUFFICIENCY.md, section 3):
  V1 full mesh and every pair RTT within target +- tolerance after equalisation
  V2 CPU model of every node recorded (blocking factor)
  V3 generator healthy in all passed steps (no drops, CPU and lag below limits)
  V4 clock offset of every node < 5 ms (chronyc tracking)
  V5 TPSmax runs: limited_by_cap == capacity (D10) (others stay out of NNLS / LCB)
  V6 every validator proposes blocks in the window of every passed measured step
     (round-robin proposer coverage, taken from the block `miner` field)
V5 and V6 are not evaluated for fault runs.
Usage: report.py <dir with run-job-* artifacts> <out dir>
"""
import glob
import json
import os
import sys


def jload(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def jlines(path):
    try:
        with open(path) as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


def clock_offset_ms(path):
    """'System time : 0.000012 seconds fast/slow of NTP time' from chronyc tracking."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("System time"):
                    parts = line.split()
                    v = float(parts[3]) * 1000
                    return -v if "slow" in line else v
    except (OSError, ValueError, IndexError):
        pass
    return None


def main(src, dst):
    os.makedirs(dst, exist_ok=True)
    nodes, spares = {}, []
    for d in sorted(glob.glob(os.path.join(src, "run-job-*"))):
        rank = open(os.path.join(d, "rank")).read().strip() if os.path.exists(
            os.path.join(d, "rank")) else "-1"
        env = jload(os.path.join(d, "env.json"), {})
        info = {"dir": os.path.basename(d), "rank": int(rank), "cpu_model": env.get("cpu_model"),
                "role": open(os.path.join(d, "role")).read().strip()
                if os.path.exists(os.path.join(d, "role")) else None,
                "rtt": jload(os.path.join(d, "rtt_final.json"), {}),
                "mesh": jload(os.path.join(d, "mesh.json"), {}),
                "stages": jlines(os.path.join(d, "stages.jsonl"))}
        if info["rank"] < 0:
            spares.append(info)
        else:
            nodes[info["rank"]] = info
    gen = next((v for v in nodes.values() if v["role"] == "generator"), None)
    gdir = os.path.join(src, gen["dir"]) if gen else None
    summary = jload(os.path.join(gdir, "run_summary.json"), {}) if gdir else {}
    steps = jlines(os.path.join(gdir, "steps.jsonl")) if gdir else []
    cfg = jload(os.path.join(gdir, "config.json"), {}) if gdir else {}
    need = cfg.get("n", 0) + cfg.get("standby", 0) + 1

    rtt_ok = bool(nodes) and len(nodes) == need and all(
        v["rtt"].get("pass") for v in nodes.values())
    faults = []
    for v in nodes.values():
        faults += jlines(os.path.join(src, v["dir"], "faults.jsonl"))
    offsets = {r: clock_offset_ms(os.path.join(src, v["dir"], "chrony.txt"))
               for r, v in nodes.items()}
    blocks = jlines(os.path.join(gdir, "blocks.jsonl")) if gdir else []
    proposers, coverage = set(), []
    for s in steps:
        if s["pass_cap"]:
            t0, t1 = s["window"]
            got = {b["miner"] for b in blocks if t0 <= b["timestamp"] <= t1}
            proposers |= got
            if s.get("phase") != "coarse":
                coverage.append(len(got))
    gates = {
        "V1_mesh_rtt": rtt_ok,
        "V2_cpu_recorded": bool(nodes) and all(v["cpu_model"] for v in nodes.values()),
        "V3_generator": bool(summary) and summary.get("generator_ok", False),
        "V4_clock_offset_lt_5ms": bool(offsets) and all(
            o is not None and abs(o) < 5 for o in offsets.values()),
        "V5_limited_by_capacity": (summary.get("limited_by_cap") == "capacity"
                                   and summary.get("tpsmax_cap") is not None),
        # per measured step: a validator that falls out of consensus mid-run (pilot
        # 49487021822) must not pass on the union of the earlier steps
        "V6_all_validators_propose": (len(proposers) == cfg.get("n") and
                                      all(c == cfg.get("n") for c in coverage)),
    }
    # Phased / fixed-load runs (E4–E7) carry a "faults" key — including [] for
    # E7 baseline / load_osc. Empty list is falsy, so test key presence, not truthiness;
    # otherwise V5 (TPSmax capacity) wrongly rejects those runs as not_reached.
    if cfg.get("experiment") == "E9":
        # TPSmax search with k silent validators (protocol v1.2): V5 as in E1; V6 asks for
        # every non-faulty validator in every measured window; V8 for the faults.
        bad = {r for f in cfg.get("faults", []) for r in f.get("ranks", [])}
        good = cfg.get("n", 0) - len(bad)
        gates["V6_all_validators_propose"] = bool(coverage) and all(c == good for c in coverage)
        applied = {(e["rank"], e["id"]) for e in faults if e["event"] in ("apply", "configured")}
        expected = {(r, i) for i, f in enumerate(cfg.get("faults", [])) for r in f.get("ranks", [])}
        gates["V8_faults_applied"] = bool(expected) and expected <= applied
    elif "faults" in cfg:
        gates.pop("V5_limited_by_capacity")       # fixed load, not TPSmax search
        gates.pop("V6_all_validators_propose")
        # E4/E7 fault_ramp name the first phase "baseline"; E7 baseline/load_osc use
        # "steady" (or other). Fall back to all steps so V3 is not vacuously false.
        base = [s for s in steps if s.get("phase") == "baseline"]
        v3_steps = base if base else steps
        gates["V3_generator"] = bool(v3_steps) and all(s.get("generator_ok") for s in v3_steps)
        applied = {(e["rank"], e["id"]) for e in faults if e["event"] in ("apply", "configured")}
        expected = {(r, i) for i, f in enumerate(cfg["faults"]) for r in f.get("ranks", [])}
        # a fault placed by pattern must have been resolved to ranks by the driver
        resolved = all(f.get("ranks") for f in cfg["faults"] if f.get("pattern"))
        gates["V8_faults_applied"] = resolved and expected <= applied
    report = {"name": cfg.get("name"), "experiment": cfg.get("experiment"), "n": cfg.get("n"),
              "summary": summary, "gates": gates, "valid": all(gates.values()),
              "nodes": {r: {"role": v["role"], "cpu_model": v["cpu_model"],
                            "region": (v["mesh"].get("records", {}).get(str(v["mesh"].get("job")), {})
                                       .get("azure") or {}).get("location")}
                        for r, v in sorted(nodes.items())},
              "clock_offset_ms": offsets, "proposers_in_windows": sorted(proposers),
              "spares": len(spares), "faults": faults, "steps": steps,
              "no_mesh": not nodes}
    with open(os.path.join(dst, "report.json"), "w") as f:
        json.dump(report, f, indent=2)

    md = [f"# Run `{cfg.get('name')}` (n = {cfg.get('n')})", "",
          f"Valid: **{report['valid']}**  ",
          f"TPSmax_cap: **{summary.get('tpsmax_cap')}** tx/s at lambda "
          f"{summary.get('tpsmax_cap_lambda')}; limited by **{summary.get('limited_by_cap')}**  ",
          f"TPSmax_L5: **{summary.get('tpsmax_l5')}** tx/s at lambda "
          f"{summary.get('tpsmax_l5_lambda')}; limited by **{summary.get('limited_by_l5')}**", "",
          "| gate | pass |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in gates.items()]
    md += ["", "| rank | role | CPU | region |", "|---|---|---|---|"]
    md += [f"| {r} | {x['role']} | {x['cpu_model']} | {x['region']} |"
           for r, x in report["nodes"].items()]
    md += ["", "| phase | lambda | offered | committed | p50 s | p95 s | p95 1st/2nd half s "
           "| reject | gen ok | cap | L5 | reason |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in steps:
        def fmt(x, nd=2):
            return "-" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))
        md.append(f"| {s.get('phase', '')} | {s['lambda']} | {fmt(s.get('offered_tps'), 1)} | "
                  f"{fmt(s['committed_tps'], 1)} | {fmt(s['latency_p50_s'])} | "
                  f"{fmt(s['latency_p95_s'])} | {fmt(s.get('latency_p95_first_half_s'))} / "
                  f"{fmt(s.get('latency_p95_second_half_s'))} | {fmt(s['reject_share'], 4)} | "
                  f"{s.get('generator_ok')} | {s.get('pass_cap')} | {s.get('pass_l5')} | "
                  f"{s.get('fail_reason_l5') or ''} |")
    if faults:
        md += ["", f"Fault events: {len(faults)} (see report.json)"]
    with open(os.path.join(dst, "REPORT.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
