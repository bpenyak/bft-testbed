#!/usr/bin/env python3
"""Aggregate nat-check node artifacts. Usage: nat_report.py <nodes_dir> <out_dir>"""
import glob
import json
import os
import sys


def main(nodes_dir, out_dir):
    nodes = {}
    for path in glob.glob(os.path.join(nodes_dir, "nat-node-*", "nat.json")):
        with open(path) as f:
            r = json.load(f)
        nodes[r["idx"]] = r
    n_expected = max([r["n"] for r in nodes.values()] or [0])
    pairs = {}
    for i, r in nodes.items():
        for j, p in r.get("pairs", {}).items():
            pairs[f"{i}->{j}"] = p
    expected_pairs = n_expected * (n_expected - 1)
    all_direct = (len(nodes) == n_expected and len(pairs) == expected_pairs
                  and all(p["direct"] for p in pairs.values()))
    verdict = "GITHUB_ONLY_FEASIBLE" if all_direct else "GITHUB_ONLY_NOT_FEASIBLE"
    rep = {"verdict": verdict, "nodes_reporting": len(nodes), "nodes_expected": n_expected,
           "mapping": {i: r.get("mapping") for i, r in nodes.items()},
           "port_preserved": {i: r.get("port_preserved") for i, r in nodes.items()},
           "azure": {i: r.get("azure") for i, r in nodes.items()},
           "pairs": pairs}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(rep, f, indent=2)

    lines = ["# nat-check report", "", f"Verdict: **{verdict}** "
             f"({len(nodes)}/{n_expected} nodes reporting).", "",
             "| Node | NAT mapping | port preserved | public address | Azure |",
             "|---|---|---|---|---|"]
    for i, r in sorted(nodes.items()):
        pub = f"{r['stun'][0]['ip']}:{r['stun'][0]['port']}" if r.get("stun") else "-"
        lines.append(f"| {i} | {r.get('mapping')} | {r.get('port_preserved')} | {pub} | {r.get('azure')} |")
    lines += ["", "| Pair | direct | pongs | RTT median, ms | RTT p95, ms | first rx, s |",
              "|---|---|---|---|---|---|"]
    for k, p in sorted(pairs.items()):
        lines.append(f"| {k} | {p['direct']} | {p['rx_pong']} | {p['rtt_median_ms']} | "
                     f"{p['rtt_p95_ms']} | {p['first_rx_s']} |")
    with open(os.path.join(out_dir, "REPORT.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(verdict)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
