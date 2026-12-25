#!/usr/bin/env python3
"""Campaign orchestrator: dispatch run.yml for the entries of campaign/queue.json.

An entry {config, rep} is
  active   if a run titled "config#rep" is queued or in progress;
  done     if results/<config>/r<rep>.json exists on branch campaign-data;
  waiting  if it `requires` a config that has not yet reached its `need_valid`;
  skipped  if its config already has `need_valid` valid results (oversampling stop)
           or MAX_ATTEMPTS attempts ended without a stored result.
Entries are dispatched in queue order (looking at most LOOKAHEAD entries ahead) while
the job slots held by active runs plus the new run fit the 20-job concurrency limit;
a new run takes all free slots, the surplus over its mesh size as spares.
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
from plan import MAX_JOBS, mesh_size  # noqa: E402

DATA = "campaign-data"
LOOKAHEAD = 16
MIN_SPARES = 2
BIG_MESH = 9
MAX_ATTEMPTS = 10          # runs without a mesh (too few eligible runners) store no result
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


def occupied(run):
    """Job slots a queued/in-progress run holds now (planned size until its jobs exist)."""
    st, r = gh("GET", f"/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
    jobs = r["jobs"] if st == 200 and r else []
    live = sum(1 for j in jobs if j["status"] in ACTIVE)
    if any(j["name"].startswith("node") for j in jobs):
        return live
    return MAX_JOBS              # size unknown until the matrix exists (spares input)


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
    # Live job count falls as spares finish, while the measured run is still going.
    # On 25.12.2026 that freed slots and started e9_n4_k1#6 and #7 beside #5.
    # One measured run at a time until the open cells are closed.
    if any(r["status"] in ACTIVE for r in all_runs):
        print("a run.yml run is still active; not dispatching another")
        return
    titles = {}
    for r in all_runs:
        titles.setdefault(r["display_title"], []).append(r)
    res = results(configs)
    # rep 0 = test runs before the campaign: not counted
    valid = {c: sum(1 for (cc, rep), v in res.items() if cc == c and v and rep >= 1)
             for c in configs}
    active_jobs = sum(occupied(r) for r in all_runs if r["status"] in ACTIVE)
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
        if sum(1 for r in rs if r["status"] == "completed") >= MAX_ATTEMPTS:
            continue
        req = e.get("requires")              # lambda of fault runs comes from E1 results
        if req and valid.get(req, 0) < q.get("need_valid", {}).get(req, 1):
            continue
        pending.append(e)
    print(f"pending entries: {len(pending)}")

    # Prefer runs that fit now. A large mesh that does not fit is deferred (not a hard
    # stop): otherwise one e1_n10 ahead of smaller E1 entries serialises the campaign
    # to a single run while half the job slots sit free (observed 15.12.2026).
    # When several fit, take the largest first so n=10 is not starved by n=4 fills.
    deferred_big = 0
    while True:
        free = MAX_JOBS - active_jobs - 2    # plan/report job and this orchestrator job
        if free < MIN_SPARES + 4:
            break
        # Scan the whole pending list for anything that fits. Limiting to LOOKAHEAD
        # left free slots idle while e1_n10#k (need 11) sat at the head and smaller
        # E4/E5 (ready after their own E1) never entered `fitted` (16.12.2026).
        fitted = []
        active_titles = {r["display_title"] for r in runs()[:40] if r["status"] in ACTIVE}
        for e in pending:
            title = f"{e['config']}#{e['rep']}"
            if title in active_titles:
                continue
            need = mesh_size(load_cfg(e["config"]))
            if free < need + MIN_SPARES:
                if need >= BIG_MESH:
                    deferred_big += 1
                continue
            fitted.append((need, e))
            if len(fitted) >= LOOKAHEAD:          # enough candidates to choose among
                break
        if not fitted:
            break
        if deferred_big and free >= BIG_MESH + MIN_SPARES:
            fitted = [(n, e) for n, e in fitted if n >= BIG_MESH] or fitted
        need, e = max(fitted, key=lambda x: x[0])
        # Spares leave within a minute or two, so a run gets all free slots as spares:
        # this keeps runs feasible when many runners are ineligible.
        spares = free - need
        jobs = need + spares
        print(f"dispatch {e['config']}#{e['rep']} ({need} + {spares} spares)")
        if dry:
            active_jobs += jobs + 1
            pending = [x for x in pending
                       if (x["config"], x["rep"]) != (e["config"], e["rep"])]
            continue
        st, _ = gh("POST", "/actions/workflows/run.yml/dispatches",
                   {"ref": "main", "inputs": {"config": e["config"], "rep": str(e["rep"]),
                                              "spares": str(spares)}})
        if st != 204:
            print(f"dispatch failed: HTTP {st}")
            break
        active_jobs += jobs + 1
        pending = [x for x in pending
                   if (x["config"], x["rep"]) != (e["config"], e["rep"])]
        title = f"{e['config']}#{e['rep']}"
        for _ in range(20):                       # make the run visible before going on
            time.sleep(6)
            if any(r["display_title"] == title for r in runs()[:20]):
                break


if __name__ == "__main__":
    main("--dry" in sys.argv)
