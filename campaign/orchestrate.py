#!/usr/bin/env python3
"""Campaign orchestrator: dispatch run.yml for the entries of campaign/queue.json.

An entry {config, rep} is
  active   if a run titled "config#rep" is queued or in progress;
  done     if results/<config>/r<rep>.json exists on branch campaign-data;
  skipped  if its config already has `need_valid` valid results (oversampling stop)
           or two attempts ended without a stored result.
Entries are dispatched in queue order (looking at most LOOKAHEAD entries ahead) while
the jobs of active runs plus the new run fit the 20-job concurrency limit.
Env: GITHUB_TOKEN, GITHUB_REPOSITORY.  Dry run: orchestrate.py --dry
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "run"))
from plan import MAX_JOBS, job_count  # noqa: E402

DATA = "campaign-data"
LOOKAHEAD = 4
ACTIVE = {"queued", "in_progress", "waiting", "requested", "pending"}


def gh(method, path, body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None


def runs():
    out = []
    for page in (1, 2, 3):
        st, r = gh("GET", f"/actions/workflows/run.yml/runs?per_page=100&page={page}")
        if st != 200 or not r["workflow_runs"]:
            break
        out += r["workflow_runs"]
    return out


def results(configs):
    res = {}
    for c in configs:
        st, items = gh("GET", f"/contents/results/{c}?ref={DATA}")
        if st != 200 or not isinstance(items, list):
            continue
        for it in items:
            st, f = gh("GET", f"/contents/{it['path']}?ref={DATA}")
            if st == 200:
                rec = json.loads(base64.b64decode(f["content"]))
                res[(c, rec["rep"])] = bool(rec.get("valid"))
    return res


def load_cfg(name):
    with open(os.path.join(ROOT, "configs", "runs", f"{name}.json")) as f:
        return json.load(f)


def main(dry=False):
    with open(os.path.join(ROOT, "campaign", "queue.json")) as f:
        q = json.load(f)
    if q.get("paused"):
        print("campaign paused")
        return
    entries = q["entries"]
    configs = sorted({e["config"] for e in entries})
    all_runs = runs()
    titles = {}
    for r in all_runs:
        titles.setdefault(r["display_title"], []).append(r)
    res = results(configs)
    valid = {c: sum(1 for (cc, _), v in res.items() if cc == c and v) for c in configs}
    active_jobs = 0
    for r in all_runs:
        if r["status"] in ACTIVE and "#" in r["display_title"]:
            name = r["display_title"].split("#")[0]
            try:
                active_jobs += job_count(load_cfg(name))
            except OSError:
                active_jobs += MAX_JOBS
    print(f"active jobs: {active_jobs}; valid per config: {valid}")

    pending = []
    for e in entries:
        key, title = (e["config"], e["rep"]), f"{e['config']}#{e['rep']}"
        rs = titles.get(title, [])
        if key in res or any(r["status"] in ACTIVE for r in rs):
            continue
        need = q.get("need_valid", {}).get(e["config"])
        if need is not None and valid.get(e["config"], 0) >= need:
            continue
        if sum(1 for r in rs if r["status"] == "completed") >= 2:
            continue
        pending.append(e)
    print(f"pending entries: {len(pending)}")

    for e in pending[:LOOKAHEAD]:
        jobs = job_count(load_cfg(e["config"]))
        if active_jobs + jobs > MAX_JOBS:
            continue
        print(f"dispatch {e['config']}#{e['rep']} ({jobs} jobs)")
        if dry:
            active_jobs += jobs
            continue
        st, _ = gh("POST", "/actions/workflows/run.yml/dispatches",
                   {"ref": "main", "inputs": {"config": e["config"], "rep": str(e["rep"])}})
        if st != 204:
            print(f"dispatch failed: HTTP {st}")
            break
        active_jobs += jobs
        title = f"{e['config']}#{e['rep']}"
        for _ in range(20):                       # make the run visible before going on
            time.sleep(6)
            if any(r["display_title"] == title for r in runs()[:20]):
                break


if __name__ == "__main__":
    main("--dry" in sys.argv)
