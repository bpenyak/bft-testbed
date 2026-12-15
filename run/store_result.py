#!/usr/bin/env python3
"""Commit the result of one run to branch `campaign-data` as results/<config>/r<rep>.json.

The orchestrator (campaign/orchestrate.py) counts valid results per config from there,
and analysis/ reads the same files. A run whose report is missing is stored as invalid
with the reason, so that every start of the campaign leaves a trace.
Usage: store_result.py <report.json> <config> <rep> <run_id>   (env GH_TOKEN, GITHUB_REPOSITORY)
"""
import base64
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request

BRANCH = "campaign-data"


def gh(method, path, body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}",
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None


def main(report_path, config, rep, run_id):
    try:
        with open(report_path) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {"valid": False, "invalid_reason": "no report (run failed before evaluation)"}
    if rec.get("no_mesh"):
        # Too few eligible runners: nothing was measured; the orchestrator retries the entry.
        print(f"{config}#{rep}: no mesh formed, result not stored")
        return
    rec.update({"config": config, "rep": int(rep), "run_id": int(run_id),
                "stored_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    if not rec.get("valid") and "invalid_reason" not in rec:
        rec["invalid_reason"] = [k for k, v in rec.get("gates", {}).items() if not v]
    st, _ = gh("GET", f"/git/ref/heads/{BRANCH}")
    if st != 200:
        gh("POST", "/git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": os.environ["GITHUB_SHA"]})
    path = f"/contents/results/{config}/r{rep}.json"
    content = base64.b64encode(json.dumps(rec, indent=1).encode()).decode()
    for _ in range(20):
        st, cur = gh("GET", f"{path}?ref={BRANCH}")
        body = {"message": f"result {config}#{rep} run {run_id}", "content": content,
                "branch": BRANCH}
        if st == 200 and cur:
            body["sha"] = cur["sha"]
        st, _ = gh("PUT", path, body)
        if st in (200, 201):
            print(f"stored results/{config}/r{rep}.json valid={rec.get('valid')}")
            return
        time.sleep(random.uniform(2, 5))
    sys.exit("could not store the result")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
