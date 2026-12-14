#!/usr/bin/env python3
"""TPSmax of one run from its evaluated steps (M2-M3).

TPSmax = committed throughput at the last passed step before the first failed one
(not its lambda). The run is `limited_by` the failure reason of that first failed
step; only `capacity` runs enter the NNLS / LCB analysis (validity gate V5).
Usage: tpsmax.py <steps.jsonl>  -> prints the run summary as JSON.
"""
import json
import sys


def summarize(steps, generator_ok=True):
    steps = sorted(steps, key=lambda s: s["lambda"])
    last_pass, first_fail = None, None
    for s in steps:
        if s["pass"]:
            last_pass = s
        else:
            first_fail = s
            break
    if first_fail is None:
        limited_by = "not_reached"           # lambda range too low: no saturation seen
    else:
        limited_by = first_fail["fail_reason"]
    return {
        "tpsmax": last_pass["committed_tps"] if last_pass else None,
        "tpsmax_lambda": last_pass["lambda"] if last_pass else None,
        "first_fail_lambda": first_fail["lambda"] if first_fail else None,
        "limited_by": limited_by,
        "steps_run": len(steps),
        "generator_ok": generator_ok,
        "valid_for_fit": bool(last_pass) and limited_by == "capacity" and generator_ok,
    }


def main(path):
    with open(path) as f:
        steps = [json.loads(line) for line in f if line.strip()]
    gen_ok = all(s.get("generator_ok", True) for s in steps if s["pass"])
    print(json.dumps(summarize(steps, gen_ok), indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
