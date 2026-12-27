#!/usr/bin/env python3
"""Commit seals per block on the E1 capacity windows.

Besu 24.12 stores QBFT extraData as RLP[vanity, validators, vote, round, seals].
Each seal is a commit signature included in the header. The count is the number
of commit signatures stored with the block, not a separate counter of every
signature verification during the round.

For every valid E1 run the window is the last fine step that passed the capacity
rule, the same window used for the per-block resource counters. Blocks are read
from the generator observer.

Output: data/processed/seals.json and \\resSeal* macros of numbers.tex.
"""
import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from detector import _jlines, _rlp_item  # noqa: E402
from theorem2prime import update_numbers  # noqa: E402

PAPER = os.path.normpath(os.path.join(HERE, "..", ".."))
WORD = {4: "Four", 5: "Five", 6: "Six", 8: "Eight", 10: "Ten"}


def generator_dir(run_dir):
    for name in os.listdir(run_dir):
        role = os.path.join(run_dir, name, "role")
        if name.startswith("run-job-") and os.path.exists(role):
            if open(role, encoding="utf-8").read().strip() == "generator":
                return os.path.join(run_dir, name)
    return None


def seal_count(extra):
    items, _ = _rlp_item(bytes.fromhex(extra[2:]), 0)
    seals = items[4]
    if not isinstance(seals, list):
        raise ValueError("extraData seals field is not a list")
    return len(seals)


def run_counts(run_dir):
    gen = generator_dir(run_dir)
    steps = [s for s in _jlines(os.path.join(gen, "steps.jsonl"))
             if s.get("phase", "fixed") in ("fine", "fixed") and s.get("pass_cap")]
    if not steps:
        raise SystemExit(f"no passing fine step in {run_dir}")
    t0, t1 = steps[-1]["window"]
    counts = []
    for b in _jlines(os.path.join(gen, "blocks.jsonl")):
        if t0 <= b["timestamp"] <= t1:
            counts.append(seal_count(b["extra_data"]))
    if not counts:
        raise SystemExit(f"no blocks in the capacity window of {run_dir}")
    n = json.load(open(os.path.join(gen, "config.json"), encoding="utf-8"))["n"]
    return n, counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=os.path.join(PAPER, "data", "raw", "campaign"))
    ap.add_argument("--out", default=os.path.join(PAPER, "data", "processed", "seals.json"))
    ap.add_argument("--numbers", default=os.path.join(PAPER, "numbers.tex"))
    ap.add_argument("--no-numbers", action="store_true")
    a = ap.parse_args()

    recs = json.load(open(os.path.join(a.raw, "results.json"), encoding="utf-8"))
    by_n = {}
    runs = []
    for r in recs:
        if not (r.get("valid") and r.get("rep", 1) >= 1
                and str(r.get("config", "")).startswith("e1_n")):
            continue
        run_dir = os.path.join(a.raw, r["config"], str(r["run_id"]))
        n, counts = run_counts(run_dir)
        row = {"config": r["config"], "rep": r["rep"], "run": str(r["run_id"]),
               "n": n, "blocks": len(counts), "median": statistics.median(counts),
               "min": min(counts), "max": max(counts)}
        runs.append(row)
        by_n.setdefault(n, []).extend(counts)
        print(r["config"], r["rep"], "blocks", len(counts),
              "median", row["median"], "min", row["min"], "max", row["max"], flush=True)

    per_n = {}
    m = {}
    for n in sorted(by_n):
        counts = by_n[n]
        per_n[str(n)] = {
            "blocks": len(counts),
            "median": statistics.median(counts),
            "min": min(counts),
            "max": max(counts),
        }
        word = WORD[n]
        med = per_n[str(n)]["median"]
        m[f"resSealN{word}"] = f"{med:.0f}" if med == int(med) else f"{med:.1f}"
        m[f"resSealN{word}Min"] = str(per_n[str(n)]["min"])
        m[f"resSealN{word}Max"] = str(per_n[str(n)]["max"])
        print("n", n, per_n[str(n)])

    all_counts_blocks = sum(v["blocks"] for v in per_n.values())
    constant = all(v["min"] == v["max"] for v in per_n.values())
    m["resSealBlocks"] = f"{all_counts_blocks:,}".replace(",", "\\,")
    m["resSealConstant"] = "yes" if constant else "no"
    res = {"runs": runs, "per_n": per_n, "blocks": all_counts_blocks, "constant": constant}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
    if not a.no_numbers:
        update_numbers(a.numbers, m, "% --- commit seals per block (analysis/seals_an.py) ---")
    for k, v in m.items():
        print(k, v)


if __name__ == "__main__":
    main()
