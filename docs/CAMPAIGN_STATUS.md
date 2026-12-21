# Campaign status (paper 4 / dissertation ch. 4)

Updated: **2026-12-18**. Repo: `bpenyak/bft-testbed`. Results branch: `campaign-data`.

## Progress (capped by `need_valid`)

| Block | Status | Valid |
|-------|--------|-------|
| E1 TPSmax \(n\in\{4,5,6,8,10\}\) | **done** | 5/5 each (n=5: 6) |
| E4 crash \(f\)/\(f+1\) | **done** | 3/3 each n |
| E5-core + e5n6 silent | **done** | 3/3 each |
| E7 controller | **done** | baseline/fault_ramp/load_osc 5/5 |
| **Campaign** | **94/94** | complete |
| E7b (ABC plan): `e7b_static_fault_ramp`, `e7b_tau09_fault_ramp`, `e7b_tau09_baseline` | **done** (19.12.2026 01:00) | 5/5 each, 109/109 |

E7b: the E6b gate on the detector failed (test split: +0.05 p_d vs the +0.10 required), so the
detector is not changed. Two cheap arms remain: static QBFT (controller in shadow mode; the twin
of `e7_fault_ramp`) and the override threshold below 1/n (tau = 0.09), which on E7 fault_ramp
would have fired 29-45 s after onset with no false flag in 4.6 h of healthy runs
(`analysis/tau_replay.py`, `analysis/static_vs_adaptive.py`).

E7b result (medians, 5 runs per arm): p95 latency with one silent validator 10.6 s static,
10.5 s at tau = 0.14, 2.0 s at tau = 0.09 (fault-free 2.0 s); with two silent validators 11.5 s,
2.0 s, 2.0 s. tau = 0.09: first PROTECT 35 s after onset, new set in a block after 46 s,
0 PROTECT in 5 fault-free runs (as tau = 0.14).

Median `TPSmax_cap` (tx/s): n=4 **3204**, n=5 **3021**, n=6 **2628**, n=8 **2710**, n=10 **2617**.  
Raw \(L_r(10)\approx2617\) ≪ MMC case-(ii) threshold (~75k at \(d=2\)) → **60 validators not certifiable** under the MMC load model (expected outcome).

## Unified model (21.12.2026) and protocol v1.2 — planned, NOT queued

`analysis/unified.py` (no new runs): latency model of QBFT round changes against all 36
crash/silent segments of E4, E5 and E7b-static (k <= f). p95 inclusion latency, model vs
measured: median error 1 %, max 6 % with >= 2 healthy proposers between the faulty ones;
adjacent pair 28.3-28.8 s vs 29.3 s; "faulty-healthy-faulty" 15-20 % too low; three adjacent
validators: near halt (1 run). Static QBFT keeps p95 <= 5 s only for n >= 66 k; largest certified
size for the election peak (m D = 2097 TPS): 10 (d = 2) or 11 (d = 1); resilience over the fault
ramp: 3 % static, 46 % tau = 0.14, 92 % tau = 0.09.

Next campaign (paper notes, `EXPERIMENT_PROTOCOL.md` section 11): E9 capacity under faults
psi(n,k); E10 controller vs adaptive adversary (flapping, pool exhaustion, adjacent positions);
E11 request timeout 4 s (out-of-sample check of the model); optional E12 (IBFT 2.0), E8.
Pipeline changes P1-P5 first; nothing is in `campaign/queue.json` yet.

## Ops notes

- RTT verify tolerance **±15 ms**; Besu `--sync-min-peers=1`.
- E7 baseline/load_osc needed queue reps 8–14 after pre-gate-fix invalids exhausted 1–7 (`1c85c25`).
- Next: `python analysis/fetch.py` → `python analysis/run_all.py` → `numbers.tex`.

Workstation: `python campaign/status.py`, `python campaign/watch_once.py`.
