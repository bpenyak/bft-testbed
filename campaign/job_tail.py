"""Tail the latest log lines of in-progress jobs of a run.yml run."""
import subprocess
import sys
import json

REPO = "bpenyak/bft-testbed"
run_id = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 15
r = json.loads(subprocess.check_output(
    ["gh", "api", f"repos/{REPO}/actions/runs/{run_id}/jobs"]))
for j in r["jobs"]:
    if j["status"] != "in_progress":
        continue
    print("==", j["name"], j["id"], j["started_at"])
    p = subprocess.run(["gh", "api", f"repos/{REPO}/actions/jobs/{j['id']}/logs"],
                       capture_output=True)
    text = (p.stdout or p.stderr).decode("utf-8", "replace")
    lines = [l for l in text.splitlines() if l.strip()]
    for l in lines[-n:]:
        print(l[-220:] if len(l) > 220 else l)
