#!/usr/bin/env python3
"""Aggregate E0_probe node artifacts into report.json and REPORT.md.

Usage: make_report.py <nodes_dir> <out_dir>
<nodes_dir> holds one sub-directory per node artifact (probe-node-<i>/).
Gates G1-G4: notes/EXPERIMENT_PROTOCOL.md, section 4a.
"""
import glob
import json
import os
import re
import sys

NETEM_DELAY_MS = 50
NETEM_TOLERANCE_MS = 10


def load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except Exception:
        return ""


def ping_avg(text):
    m = re.search(r"= [\d.]+/([\d.]+)/[\d.]+/[\d.]+ ms", text)
    return float(m.group(1)) if m else None


def tsping_path(text):
    """'direct' / 'derp' / None from the last pong line of `tailscale ping`."""
    pongs = [l for l in text.splitlines() if l.startswith("pong")]
    if not pongs:
        return None
    return "derp" if "via DERP" in pongs[-1] else "direct"


def iperf_mbps(path):
    data = load_json(path)
    try:
        return round(data["end"]["sum_received"]["bits_per_second"] / 1e6, 1)
    except Exception:
        return None


def main(nodes_dir, out_dir):
    nodes = {}
    for d in sorted(glob.glob(os.path.join(nodes_dir, "probe-node-*"))):
        idx = int(d.rsplit("-", 1)[1])
        nodes[idx] = d
    n = len(nodes)
    rep = {"n_nodes_reporting": n, "nodes": {}, "pairs": {}, "gates": {}}

    for i, d in nodes.items():
        env = load_json(os.path.join(d, "env.json")) or {}
        besu = load_json(os.path.join(d, "besu.json")) or {}
        faults = load_json(os.path.join(d, "faults.json")) or {}
        rep["nodes"][i] = {
            "cpu_model": env.get("cpu_model"),
            "cpus": env.get("cpus"),
            "mem_gib": env.get("mem_gib"),
            "kernel": env.get("kernel"),
            "image_version": env.get("image_version"),
            "ntp_synchronized": env.get("ntp_synchronized"),
            "besu": {k: besu.get(k) for k in
                     ("height", "peers", "validators", "block_interval_median_s",
                      "block_interval_max_s", "seconds_waited", "pass")},
            "faults": {k: faults.get(k) for k in
                       ("modprobe_sch_netem", "netem_add_rc", "netem_added_ms",
                        "iptables", "nft", "faketime", "faketime_offset_s")},
            "besu_image_digest": load_json(os.path.join(d, "besu_image_digest.json")),
        }
        for j in nodes:
            if j == i:
                continue
            rep["pairs"][f"{i}->{j}"] = {
                "path": tsping_path(read(os.path.join(d, f"tsping_n{j}.txt"))),
                "rtt_avg_ms": ping_avg(read(os.path.join(d, f"ping_n{j}.txt"))),
                "iperf_mbps": iperf_mbps(os.path.join(d, f"iperf_to_n{j}.json")),
            }

    pairs = rep["pairs"].values()
    expected_pairs = n * (n - 1)
    g1 = n >= 3 and len(rep["pairs"]) == expected_pairs and all(p["path"] == "direct" for p in pairs)
    netem = [v["faults"]["netem_added_ms"] for v in rep["nodes"].values()]
    g2 = bool(netem) and all(x is not None and abs(x - NETEM_DELAY_MS) <= NETEM_TOLERANCE_MS
                             for x in netem)
    g3 = n >= 3 and all(v["besu"].get("pass") for v in rep["nodes"].values())
    g4 = (all(v["cpu_model"] for v in rep["nodes"].values())
          and all(p["rtt_avg_ms"] is not None and p["iperf_mbps"] is not None for p in pairs))
    rep["gates"] = {"G1_all_direct": g1, "G2_netem": g2, "G3_besu_qbft": g3,
                    "G4_recorded": g4}
    rep["step2_passed"] = all(rep["gates"].values())
    rep["cpu_models"] = sorted({str(v["cpu_model"]) for v in rep["nodes"].values()})

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(rep, f, indent=2, default=str)
    with open(os.path.join(out_dir, "REPORT.md"), "w", encoding="utf-8") as f:
        f.write(render_md(rep))
    print(json.dumps(rep["gates"]), "step2_passed =", rep["step2_passed"])


def render_md(rep):
    yes = lambda b: "PASS" if b else "FAIL"
    lines = ["# E0_probe report", "",
             f"Nodes reporting: {rep['n_nodes_reporting']}. "
             f"Step 2 passed: **{yes(rep['step2_passed'])}**.", "",
             "| Gate | Result |", "|---|---|"]
    lines += [f"| {k} | {yes(v)} |" for k, v in rep["gates"].items()]
    lines += ["", "## Pairs", "", "| Pair | Path | RTT avg, ms | iperf3, Mbit/s |",
              "|---|---|---|---|"]
    for k, p in rep["pairs"].items():
        lines.append(f"| {k} | {p['path']} | {p['rtt_avg_ms']} | {p['iperf_mbps']} |")
    lines += ["", "## Nodes", "",
              "| Node | CPU | vCPU | RAM, GiB | Besu height | peers | validators | "
              "median block interval, s | netem added, ms | faketime |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for i, v in rep["nodes"].items():
        b, fl = v["besu"], v["faults"]
        nval = len(b["validators"]) if isinstance(b.get("validators"), list) else None
        lines.append(f"| {i} | {v['cpu_model']} | {v['cpus']} | {v['mem_gib']} | {b.get('height')} | "
                     f"{b.get('peers')} | {nval} | {b.get('block_interval_median_s')} | "
                     f"{fl.get('netem_added_ms')} | {fl.get('faketime')} |")
    lines += ["", f"CPU models: {', '.join(rep['cpu_models'])}", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
