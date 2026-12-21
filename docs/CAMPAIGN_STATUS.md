# Campaign status (paper 4 / dissertation ch. 4)

Updated: **2026-12-21** (correction for `e1_n10#3`, see the section of 21.12.2026 below; the
table rows above that section describe the stored records as they were on 19.12.2026).
Repo: `bpenyak/bft-testbed`. Results branch: `campaign-data`.

## Progress (capped by `need_valid`)

| Block | Status | Valid |
|-------|--------|-------|
| E1 TPSmax \(n\in\{4,5,6,8,10\}\) | n=4,5,6,8 **done**; n=10 **reopened 21.12.2026** | 5/5 each (n=5: 6); n=10: **4/5** |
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

## Correction of 21.12.2026: `e1_n10#3` is invalid, E1 at n = 10 has 4 of 5 valid runs

An audit re-evaluated all 116 stored-valid records with `run/report.py` on the run artifacts.
One counted run differed: `e1_n10#3` (run 49695094785). Its CI report job had stored it as
invalid (`V1_mesh_rtt` false). Commit b6ce50b7 on `campaign-data` (16.12.2026 03:14 UTC) then
marked it valid "after V1 re-eval (RTT tol 15 ms)". The data do not support that: the link
between ranks 2 and 8 measured 139.1 / 147.8 ms (baseline 82.6 / 95.9 ms, so it could not be
equalised to 80 ms), outside 80 +- 5, 10 and 15 ms; the other 108 peer measurements of the run
are within 1.7 ms of 80. Commit 50939a58 restores the file stored by CI byte for byte (decision
of the author, 21.12.2026). The second difference, `e1_n4#0`, is a rep-0 test run stored before
the V6 rule was tightened; rep 0 is not counted anywhere.

Consequences:
- E1 at n = 10 has 4 valid runs (reps 1, 5, 6, 7); the stopping rule asks for 5. The orchestrator
  dispatches `e1_n10#8` (already in the queue) when 13 job slots are free.
- By the `need_valid` accounting the campaign stands at 108/109 until that run is stored valid.
- Every number derived from the n = 10 sample is pending recomputation after the new run: the
  n = 10 value and L_r in this file, and in the paper L_r, the bounds for 60 validators, the
  n_cap table and the shortfall factor. With the run simply removed, L_r goes from 2346 to 2306
  (-1.7 %) and two n_cap cells change (156 -> 153, 11 -> 10); the verdicts do not change
  (60 validators not certified; largest certified size for the election peak 10).
- `numbers.tex` has not been regenerated; it still contains the values with 5 runs.

Pilots of protocol v1.2 (rep 0, not counted), state at 10:20 UTC:
`e11_silent_k2_rt4#0` valid (inclusion p95 5.49 s, predicted 5.4 s); `e9_n10_k3#0` valid,
capacity-limited, TPSmax_cap 2195 at lambda = 2200, the step at 2300 ended in a halt (28 % of the
transactions of the window never included); `e9_n4_k1#0` and `e9_n10_k1#0` running (a first
attempt of `e9_n4_k1#0` found only 4 eligible runners of 6 and formed no mesh). The v1.2 entries
are not in the queue yet.

## Protocol v1.2 queued 21.12.2026 12:04 UTC (commit bbcc4f0)

`e1_n10#8` (50791095271) completed valid at 12:41 UTC — `e1_n10` **5/5** (reps 1,5,6,7,8;
#3 remains invalid). Paper numbers regenerated 21.12.2026 (E1 fit + unified only; full
`run_all` was aborted as too slow on E4–E6): L_r 2346→2329, TPS_r 2583→2563, B1 391→388,
n_cap(150,d=1) 156→155; s, ν, B2, shortfall, D60, n_cap(election) unchanged at printed
precision. E11 is running (`e11_e1_n10_rt4#1` and `e11_silent_k1_rt4#1` done;
`e11_silent_k2_rt4#1` in progress as of 14:21 UTC). E9 waits for 3 valid `e11_silent_k1_rt4`;
E10 waits for 5 valid `e9_n10_k1`.

Pilots (rep 0, not counted):

| Pilot | Result |
|---|---|
| `e11_silent_k2_rt4#0` | valid; inclusion p95 5.49 s, predicted 5.4 s |
| `e9_n10_k1#0` | valid, capacity-limited; TPSmax_cap 2366 at lambda = 2400; step 2500 stalled (3.6 % never included) |
| `e9_n10_k3#0` | valid, capacity-limited; TPSmax_cap 2195 at lambda = 2200; step 2300 stalled (28 % never included) |
| `e9_n4_k1#0` | first attempt: no mesh (4 eligible runners of 6 with 1 spare). Second attempt: **invalid** (V3, V5), 187 min |

`e9_n4_k1` and `e9_n6_k1` are **not queued** (`make_configs.V12_HOLD`). In the n = 4 pilot the
generator dropped transactions from lambda = 2200 on (limit on RPC requests without a reply), the
offered rate stayed at about 2170 TPS up to a nominal 4000, and every step "passed" at that same
operating point because the pass rule compares committed with offered. With three usable
endpoints the client path, not the network, was the limit. For n = 6 the same arithmetic puts the
client limit near 3550 TPS against a TPSmax of about 2700, but that cell has not been piloted.
The same check on E1: in all 25 valid E1 runs the first failing step has no generator drops and
the offered rate is within 2 % of lambda, so E1 is not affected.

One pilot value per cell is not a result for psi.

## Unified model (21.12.2026) and protocol v1.2 — plan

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

## E11 e1_n10_rt4 V5 stalls (21.12.2026 evening)

`e11_e1_n10_rt4#3` and `#4` invalid: after coarse fail at lambda=2500 the fine phase never recovered (all downward steps failed); measured TPSmax empty so V5 false. `#1`/`#2` ok (~2092 / ~2187). Fix `578be1e`: extra recover after first fine stall + coarse capacity fallback for V5; longer recover in config; queue reps 6-8. `#5` was already running on the old code.
