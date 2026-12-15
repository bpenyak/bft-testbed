#!/usr/bin/env python3
"""Plan job of run.yml: config -> matrix of jobs (n validators + standby + 1 generator
+ spares). Also used by the orchestrator to know how many jobs a run occupies.

Usage: plan.py configs/runs/<name>.json [rep] [spares]  -> lines for $GITHUB_OUTPUT
"""
import json
import math
import os
import sys

MAX_JOBS = 20


def mesh_size(cfg):
    return cfg["n"] + cfg.get("standby", 0) + 1


def default_spares(cfg):
    # Share of ineligible runners (non-Azure pool, endpoint-dependent NAT) varies in
    # time: 1 of 8 in nat-check, 3 of 7 in run 49312682418, 4 of 8 in 49486188408.
    need = mesh_size(cfg)
    return min(MAX_JOBS - need, max(3, math.ceil(0.5 * need)))


def job_count(cfg, spares=None):
    return mesh_size(cfg) + (default_spares(cfg) if spares in (None, "") else int(spares))


def main(path, rep="1", spares=""):
    with open(path) as f:
        cfg = json.load(f)
    for key in ("seed", "besu", "load", "pass_rule"):
        if key not in cfg:
            sys.exit(f"config lacks '{key}'")
    jobs = min(job_count(cfg, spares), MAX_JOBS)
    if jobs <= mesh_size(cfg):
        sys.exit(f"{jobs} jobs leave no spare runner for a mesh of {mesh_size(cfg)}")
    timeout_min = int(cfg.get("run_timeout_s", 7200) / 60) + 30
    name = os.path.splitext(os.path.basename(path))[0]
    print(f"jobs={json.dumps(list(range(jobs)))}")
    print(f"timeout={timeout_min}")
    print(f"name={name}_r{rep}")


if __name__ == "__main__":
    main(*sys.argv[1:])
