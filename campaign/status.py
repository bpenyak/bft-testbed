"""Campaign status from a workstation: active runs with job states and valid results per config.

Usage: python campaign/status.py            (needs an authenticated gh CLI)
"""
import base64
import collections
import json
import os
import subprocess

REPO = "bpenyak/bft-testbed"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def gh(path):
    out = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True, text=True)
    return json.loads(out.stdout) if out.returncode == 0 else None


def main():
    runs = gh("actions/workflows/run.yml/runs?per_page=30")["workflow_runs"]
    print("active runs:")
    for r in runs:
        if r["status"] == "completed":
            continue
        raw = gh(f"actions/runs/{r['id']}/jobs?per_page=50&filter=latest")
        jobs = (raw or {}).get("jobs") or []
        st = collections.Counter(j["status"] + ("/" + j["conclusion"] if j["conclusion"] else "")
                                 for j in jobs)
        print(f"  {r['display_title']:<24} {r['id']} {r['created_at']} {dict(st) or {'api': 'no jobs'}}")
    q = json.load(open(os.path.join(ROOT, "campaign", "queue.json")))
    tree = gh("git/trees/campaign-data?recursive=1") or {"tree": []}
    files = [t["path"] for t in tree["tree"] if t["path"].startswith("results/")
             and t["path"].endswith(".json")]
    res = collections.defaultdict(list)
    for p in files:
        _, cfg, name = p.split("/")
        blob = gh(f"contents/{p}?ref=campaign-data")
        rec = json.loads(base64.b64decode(blob["content"]))
        if rec.get("rep", 0) >= 1:
            res[cfg].append((rec["rep"], rec.get("valid"), rec.get("run_id"),
                             (rec.get("summary") or {}).get("tpsmax_cap")))
    print("results (rep, valid, run, tpsmax_cap):")
    done = 0
    for cfg, need in sorted(q["need_valid"].items()):
        v = sum(1 for x in res[cfg] if x[1])
        done += min(v, need)
        if res[cfg]:
            print(f"  {cfg:<20} {v}/{need} {sorted(res[cfg])}")
    print(f"valid {done}/{sum(q['need_valid'].values())}")


if __name__ == "__main__":
    main()
