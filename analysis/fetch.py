#!/usr/bin/env python3
"""Fetch the campaign: result records from branch campaign-data and the artifacts of
the runs (gh CLI) into data/raw/campaign/<config>/<run_id>/.

Usage: fetch.py [--repo bpenyak/bft-testbed] [--dest ../data/raw/campaign] [--all]
  --all also downloads invalid runs (default: valid only).
Writes <dest>/results.json: list of all result records.
"""
import argparse
import base64
import json
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DEST = os.path.normpath(os.path.join(HERE, "..", "..", "data", "raw", "campaign"))


def gh_json(*args):
    p = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)


def results(repo):
    out = []
    top = gh_json(f"repos/{repo}/contents/results?ref=campaign-data") or []
    for d in top:
        for it in gh_json(f"repos/{repo}/contents/{d['path']}?ref=campaign-data") or []:
            f = gh_json(f"repos/{repo}/contents/{it['path']}?ref=campaign-data")
            if f:
                out.append(json.loads(base64.b64decode(f["content"])))
    return out


def download(repo, rec, dest):
    d = os.path.join(dest, rec["config"], str(rec["run_id"]))
    if os.path.isdir(d) and os.listdir(d):
        return d, False
    os.makedirs(d, exist_ok=True)
    subprocess.run(["gh", "run", "download", str(rec["run_id"]), "-R", repo, "-D", d],
                   check=False, capture_output=True)
    return d, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="bpenyak/bft-testbed")
    ap.add_argument("--dest", default=DEFAULT_DEST)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.dest, exist_ok=True)
    recs = results(a.repo)
    with open(os.path.join(a.dest, "results.json"), "w") as f:
        json.dump(recs, f, indent=1)
    new = 0
    for r in recs:
        if r.get("valid") or a.all:
            _, fresh = download(a.repo, r, a.dest)
            new += fresh
    print(f"{len(recs)} result records ({sum(1 for r in recs if r.get('valid'))} valid), "
          f"{new} runs downloaded")


if __name__ == "__main__":
    main()
