#!/usr/bin/env python3
"""Plan job of run.yml: config -> matrix of jobs (n validators + 1 generator + spares).

Usage: plan.py configs/runs/<name>.json  -> lines for $GITHUB_OUTPUT
"""
import json
import math
import sys

MAX_JOBS = 20

with open(sys.argv[1]) as f:
    cfg = json.load(f)
need = cfg["n"] + 1
# Share of ineligible runners (non-Azure pool, endpoint-dependent NAT) varies in time:
# 1 of 8 in nat-check, 3 of 7 in run 49312682418.
spares = cfg.get("spares", min(MAX_JOBS - need, max(3, math.ceil(0.5 * need))))
jobs = need + spares
if jobs > MAX_JOBS:
    sys.exit(f"{jobs} jobs exceed the concurrency limit {MAX_JOBS}")
for key in ("name", "seed", "besu", "load", "pass_rule"):
    if key not in cfg:
        sys.exit(f"config lacks '{key}'")
timeout_min = int(cfg.get("run_timeout_s", 7200) / 60) + 30
print(f"jobs={json.dumps(list(range(jobs)))}")
print(f"timeout={timeout_min}")
print(f"name={cfg['name']}")
