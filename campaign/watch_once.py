"""One campaign health check: progress, stuck runs, dispatch if idle. Exit 0 always.

Prints a short report; if no active run.yml and queue not paused, triggers campaign.yml.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("GITHUB_REPOSITORY", "bpenyak/bft-testbed")

# Prefer bpenyak token if the shell already set GH_TOKEN; else rely on gh auth.
REPO = "bpenyak/bft-testbed"


def sh(*args):
    return subprocess.run(args, capture_output=True, text=True)


def main():
    st = sh(sys.executable, os.path.join(ROOT, "campaign", "status.py"))
    print(st.stdout)
    if st.stderr:
        print(st.stderr, file=sys.stderr)

    runs = json.loads(sh("gh", "api",
                         f"repos/{REPO}/actions/workflows/run.yml/runs?per_page=15").stdout)
    now = datetime.now(timezone.utc)
    active, stuck = [], []
    for r in runs["workflow_runs"]:
        if r["status"] == "completed":
            continue
        created = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
        age_min = (now - created).total_seconds() / 60
        active.append((r["display_title"], r["id"], round(age_min)))
        # Job timeout for E1 is ~120 min; flag past that for human/agent review
        if age_min > 125:
            stuck.append(r)

    q = json.load(open(os.path.join(ROOT, "campaign", "queue.json")))
    need = sum(q["need_valid"].values())
    print(f"time_utc={now.isoformat()} active={len(active)} stuck_over_125min={len(stuck)}")
    for t, i, a in active:
        print(f"  active {t} id={i} age_min={a}")
    for r in stuck:
        print(f"  STUCK {r['display_title']} {r['html_url']}")

    if not active and not q.get("paused"):
        print("no active runs -> workflow_dispatch campaign.yml")
        sh("gh", "workflow", "run", "campaign.yml", "-R", REPO)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
