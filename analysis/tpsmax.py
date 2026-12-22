#!/usr/bin/env python3
"""TPSmax of one run from its evaluated steps (M2-M3, decision D10).

Two values from the same step series:
  tpsmax_cap  committed throughput at the last step passing the capacity rule before
              the first step failing it; `limited_by_cap` in {capacity, reject,
              not_reached}. Only `capacity` runs enter NNLS / LCB (gate V5).
  tpsmax_l5   the same with the operational latency limit p95 <= 5 s added;
              `limited_by_l5` in {capacity, latency, reject, not_reached}.
TPSmax is the committed throughput of that step, not its lambda (M2).
Usage: tpsmax.py <steps.jsonl>  -> prints the run summary as JSON.
"""
import json
import sys


def _last_pass(steps, key, reason_key):
    last, first_fail = None, None
    for s in steps:
        if s[key]:
            last = s
        else:
            first_fail = s
            break
    limited = first_fail[reason_key] if first_fail else "not_reached"
    return last, first_fail, limited


def _last_attempt(steps):
    """Keep the last evaluation of each lambda.

    The fine search retries the same lambda after a recover (first-step fail or
    stall). The earlier attempt is not a capacity verdict: e9_n10_k3#3 failed
    lambda 1700, passed the retry, then passed 1800 and 1900 and failed 2000.
    Sorting by lambda alone put the discarded fail first and left TPSmax empty.
    """
    last = {}
    order = []
    for s in steps:
        lam = s["lambda"]
        if lam not in last:
            order.append(lam)
        last[lam] = s
    return [last[lam] for lam in order]


def summarize(steps, generator_ok=True):
    steps = sorted(_last_attempt(steps), key=lambda s: s["lambda"])
    cap, cap_fail, lim_cap = _last_pass(steps, "pass_cap", "fail_reason_cap")
    l5, l5_fail, lim_l5 = _last_pass(steps, "pass_l5", "fail_reason_l5")
    return {
        "tpsmax_cap": cap["committed_tps"] if cap else None,
        "tpsmax_cap_lambda": cap["lambda"] if cap else None,
        "first_fail_cap_lambda": cap_fail["lambda"] if cap_fail else None,
        "limited_by_cap": lim_cap,
        "tpsmax_l5": l5["committed_tps"] if l5 else None,
        "tpsmax_l5_lambda": l5["lambda"] if l5 else None,
        "first_fail_l5_lambda": l5_fail["lambda"] if l5_fail else None,
        "limited_by_l5": lim_l5,
        "steps_run": len(steps),
        "generator_ok": generator_ok,
        "valid_for_fit": bool(cap) and lim_cap == "capacity" and generator_ok,
    }


def main(path):
    with open(path) as f:
        steps = [json.loads(line) for line in f if line.strip()]
    gen_ok = all(s.get("generator_ok", True) for s in steps if s["pass_cap"])
    print(json.dumps(summarize(steps, gen_ok), indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
