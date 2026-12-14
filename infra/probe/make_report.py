#!/usr/bin/env python3
"""Aggregate E0_probe job artifacts into report.json and REPORT.md.

Usage: make_report.py <jobs_dir> <out_dir>
<jobs_dir> holds one sub-directory per job artifact (probe-job-<j>/).
Gates G1-G4: notes/EXPERIMENT_PROTOCOL.md, section 4a.
"""
import glob
import json
import os
import sys


def load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return ""


def iperf_mbps(path):
    data = load_json(path)
    try:
        return round(data["end"]["sum_received"]["bits_per_second"] / 1e6, 1)
    except Exception:
        return None


def main(jobs_dir, out_dir):
    nodes, spares, mesh_any = {}, [], None
    for d in sorted(glob.glob(os.path.join(jobs_dir, "probe-job-*"))):
        job = int(d.rsplit("-", 1)[1])
        mesh = load_json(os.path.join(d, "mesh.json"))
        mesh_any = mesh_any or mesh
        rank = read(os.path.join(d, "rank"))
        if not rank.lstrip("-").isdigit() or int(rank) < 0:
            spares.append(job)
            continue
        nodes[int(rank)] = (job, d, mesh)

    need = (mesh_any or {}).get("need", len(nodes))
    rep = {"need": need, "nodes_selected": len(nodes), "spare_jobs": spares,
           "runners": (mesh_any or {}).get("records"),
           "eligible": (mesh_any or {}).get("eligible"), "nodes": {}, "pairs": {}}
    for rank, (job, d, mesh) in sorted(nodes.items()):
        env = load_json(os.path.join(d, "env.json")) or {}
        besu = load_json(os.path.join(d, "besu.json")) or {}
        faults = load_json(os.path.join(d, "faults.json")) or {}
        rtt = load_json(os.path.join(d, "rtt_final.json")) or {}
        rec = ((mesh or {}).get("records") or {}).get(str(job)) or {}
        rep["nodes"][rank] = {
            "job": job, "azure": rec.get("azure"), "cpu_model": env.get("cpu_model"),
            "cpus": env.get("cpus"), "mem_gib": env.get("mem_gib"), "kernel": env.get("kernel"),
            "reachable": (mesh or {}).get("reachable"),
            "besu": {k: besu.get(k) for k in
                     ("height", "peers", "validators", "block_interval_median_s",
                      "block_interval_max_s", "seconds_waited", "pass")},
            "faults": faults,
            "rtt_pass": rtt.get("pass"),
            "besu_image_digest": load_json(os.path.join(d, "besu_image_digest.json")),
        }
        for peer, v in (rtt.get("peers") or {}).items():
            rep["pairs"][f"{rank}->{peer}"] = {
                "baseline_rtt_ms": v.get("baseline_ms"), "egress_delay_ms": v.get("egress_delay_ms"),
                "rtt_ms": v.get("rtt_avg_ms"), "rtt_mdev_ms": v.get("rtt_mdev_ms"),
                "within_tolerance": v.get("within_tolerance"),
                "iperf_mbps": iperf_mbps(os.path.join(d, f"iperf_to_n{peer}.json")),
            }
        rep["target_rtt_ms"] = rtt.get("target_rtt_ms", rep.get("target_rtt_ms"))

    full = len(nodes) == need and need >= 3
    vals = rep["nodes"].values()
    pairs = rep["pairs"].values()
    g1 = full and all(all((v["reachable"] or {}).values()) and v["reachable"] for v in vals)
    g2 = full and len(rep["pairs"]) == need * (need - 1) and all(p["within_tolerance"] for p in pairs)
    g3 = full and all(v["besu"].get("pass") for v in vals)
    g4 = full and all(v["cpu_model"] for v in vals) and all(
        p["baseline_rtt_ms"] is not None and p["iperf_mbps"] is not None for p in pairs)
    rep["gates"] = {"G1_direct_mesh": g1, "G2_rtt_equalised": g2, "G3_besu_qbft": g3,
                    "G4_recorded": g4}
    rep["step2_passed"] = all(rep["gates"].values())
    rep["cpu_models"] = sorted({str(v["cpu_model"]) for v in vals})
    rep["regions"] = sorted({str((v["azure"] or {}).get("location")) for v in vals})

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(rep, f, indent=2, default=str)
    with open(os.path.join(out_dir, "REPORT.md"), "w", encoding="utf-8") as f:
        f.write(render_md(rep))
    print(json.dumps(rep["gates"]), "step2_passed =", rep["step2_passed"])


def render_md(rep):
    yes = lambda b: "PASS" if b else "FAIL"
    runners = rep.get("runners") or {}
    lines = ["# E0_probe report", "",
             f"Selected {rep['nodes_selected']} of {rep['need']} needed; spare jobs: "
             f"{rep['spare_jobs']}; eligible jobs: {rep.get('eligible')}. "
             f"Target RTT: {rep.get('target_rtt_ms')} ms. "
             f"Step 2 passed: **{yes(rep['step2_passed'])}**.", "",
             "| Gate | Result |", "|---|---|"]
    lines += [f"| {k} | {yes(v)} |" for k, v in rep["gates"].items()]
    lines += ["", "## Runners", "", "| Job | NAT mapping | Azure | CPU |", "|---|---|---|---|"]
    for j, r in sorted(runners.items(), key=lambda x: int(x[0])):
        lines.append(f"| {j} | {r.get('mapping')} | {r.get('azure')} | {r.get('cpu_model')} |")
    lines += ["", "## Pairs (by rank)", "",
              "| Pair | baseline RTT, ms | egress delay, ms | final RTT, ms | mdev, ms | in tolerance | iperf3, Mbit/s |",
              "|---|---|---|---|---|---|---|"]
    for k, p in sorted(rep["pairs"].items()):
        lines.append(f"| {k} | {p['baseline_rtt_ms']} | {p['egress_delay_ms']} | {p['rtt_ms']} | "
                     f"{p['rtt_mdev_ms']} | {p['within_tolerance']} | {p['iperf_mbps']} |")
    lines += ["", "## Nodes", "",
              "| Rank | Job | Region | CPU | Besu height | peers | validators | median block interval, s | faketime |",
              "|---|---|---|---|---|---|---|---|---|"]
    for i, v in sorted(rep["nodes"].items()):
        b = v["besu"]
        nval = len(b["validators"]) if isinstance(b.get("validators"), list) else None
        region = (v["azure"] or {}).get("location")
        lines.append(f"| {i} | {v['job']} | {region} | {v['cpu_model']} | {b.get('height')} | "
                     f"{b.get('peers')} | {nval} | {b.get('block_interval_median_s')} | "
                     f"{v['faults'].get('faketime')} |")
    lines += ["", f"CPU models: {', '.join(rep['cpu_models'])}",
              f"Regions: {', '.join(rep['regions'])}", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
