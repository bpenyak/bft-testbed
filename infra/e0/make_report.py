#!/usr/bin/env python3
"""Summarise an E0 uplink or generator-capacity run from downloaded job artifacts."""
import argparse
import json
import os
import sys


def jobs(root):
    found = []
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            found.append(path)
    return found


def mbit(path):
    if not os.path.exists(path):
        return None
    data = json.load(open(path, encoding="utf-8"))
    end = data.get("end") or {}
    rec = end.get("sum_received") or end.get("sum_sent") or {}
    bps = rec.get("bits_per_second")
    return None if bps is None else bps / 1e6


def uplink(root, out):
    sender = None
    for path in jobs(root):
        if os.path.exists(os.path.join(path, "agg_equalized_to_n1.json")):
            sender = path
            break
    if sender is None:
        sys.exit("no uplink sender artifact")
    summary = {"sender": os.path.basename(sender)}
    for tag in ("raw", "equalized"):
        one = mbit(os.path.join(sender, f"one_{tag}.json"))
        parts = []
        for name in sorted(os.listdir(sender)):
            if name.startswith(f"agg_{tag}_to_"):
                parts.append(mbit(os.path.join(sender, name)))
        good = [x for x in parts if x is not None]
        summary[tag] = {
            "one_flow_mbit": one,
            "aggregate_parts_mbit": parts,
            "aggregate_mbit": sum(good) if good and len(good) == len(parts) else None,
        }
    os.makedirs(out, exist_ok=True)
    json.dump(summary, open(os.path.join(out, "uplink.json"), "w", encoding="utf-8"), indent=1)
    lines = ["# Uplink", ""]
    for tag in ("raw", "equalized"):
        block = summary[tag]
        lines.append(f"{tag}: one flow {block['one_flow_mbit']} Mbit/s; "
                     f"aggregate {block['aggregate_mbit']} Mbit/s")
    open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines))


def gencap(root, out):
    summary = None
    for path in jobs(root):
        cand = os.path.join(path, "gencap.json")
        if os.path.exists(cand):
            summary = json.load(open(cand, encoding="utf-8"))
            break
    if summary is None:
        sys.exit("no generator summary")
    os.makedirs(out, exist_ok=True)
    json.dump(summary, open(os.path.join(out, "gencap.json"), "w", encoding="utf-8"), indent=1)
    text = (
        "# Generator capacity\n\n"
        f"Highest passing lambda: {summary.get('highest_passing_lambda')}\n"
        f"Highest passing offered rate: {summary.get('highest_passing_offered_tps')}\n"
        f"Required rate: {summary.get('required_tps')}\n"
        f"Headroom shown: {summary.get('headroom_shown')}\n"
    )
    open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8").write(text)
    print(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=("uplink", "gencap"))
    ap.add_argument("jobs")
    ap.add_argument("out")
    a = ap.parse_args()
    if a.kind == "uplink":
        uplink(a.jobs, a.out)
    else:
        gencap(a.jobs, a.out)


if __name__ == "__main__":
    main()
