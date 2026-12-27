# Campaign status (paper 4 / dissertation ch. 4)

Updated: **2026-12-27**, scenario table. The named registry remains the State Register of Rights to Immovable Property. Further figures from the Ministry of Justice are closed and will not become available. The ledger peak of the registry, the audit-log row and the public-budget row stays unpublished, so no stand run is queued and no registry TPS is entered. The 60-validator case stays the measured lower bound. Note: `data/processed/egov_source.md`. Decision: `notes/DECISIONS.md`, D11.

Updated: **2026-12-27**. E12 closed by the protocol count. IBFT n=4: 4 valid counted runs, geometric mean 3477.6 TPS. IBFT n=10: 2994.1, 2774.2, 2492.1 TPS, geometric mean 2745.7. The ratio of the two IBFT means is 0.79, the same printed ratio as QBFT 2563/3252. Valid-run ranges overlap E1, so the 60-validator bound stays the QBFT bound. E8 cell `e8_n4_rtt120` has 3 valid runs: 4017.9, 2635.7, 3693.9 TPS, geometric mean 3394.6. Cell `e8_n4_rtt160` has 3 valid runs: 2859.0, 2856.3, 3283.2 TPS, geometric mean 2993.0; `#2` is invalid on V3 and stays out. Cell `e8_n10_rtt120` has 3 valid runs: 2613.3, 2812.7, 2535.4 TPS, geometric mean 2651.3. `#1` is invalid and stays out. Cell `e8_n10_rtt160` has 3 valid runs: 2118.0, 2495.6, 2309.7 TPS, geometric mean 2302.6. E8 is closed by the protocol count. At 120 ms the means stay within 4% of E1; at 160 ms they are 2993.0 and 2302.6 TPS, ratios 0.92 and 0.90 to E1. Valid ranges overlap E1, so three runs per cell do not separate a delay effect from the spread already measured at 80 ms. The 60-validator bound stays the E1 bound at 80 ms. E8 is written into the paper as that check. Campaign remains paused. No further stand run is queued. Notes: `data/processed/e12_ibft_pilot.md`, `data/processed/e8_rtt.md`. Plan: `notes/NOVELTY_QUEUE.md`. The earlier note that D11 stayed open is superseded by the registry-case update above.

Updated: **2026-12-25**. Capacity run 51767917176 passed the generator gate through 5006.6 TPS and failed at 6000 TPS on CPU 53.9%. Headroom 1.54, below the planned factor of two. Uplink run 51767491838 measured equalised aggregate 1786.1 Mbit/s from one runner to three peers. Flap-20 restore hold 51769313573 is valid: R 75%, scenario p95 5.64 s, 10 switches, protective dwell 80.0–90.2 s. One run, not a median. Note: `data/processed/e0_capacity.md`.

n=4 silent cell, after `limit_per_host` 256. Isolated valid runs `#1`–`#4` and `#8`: TPSmax_cap 2795.8, 2809.8, 2802.8, 2834.6, 3397.0. Geometric mean 2919 TPS. `e9_an.py` gives \(\psi=0.90\) \([0.78, 1.03]\). The interval excludes \(\varphi=0.38\) and includes \(\psi=1\). Runs `#5`–`#7` passed the gates and stay out of \(\psi\) because their windows overlapped. Hold runs `#1`–`#3` are valid. `#2` (51855468281): R 95.8%, p95 2.08 s, 2 switches. `#3` (51861400342): R 79.2%, p95 5.00 s, 12 switches, protective intervals 80.1–90.7 s. Median of the three: R 79%, p95 5.0 s, 10 switches. Median R stays below 80%.

Updated: **2026-12-24**. Campaign runs used by the article are closed. Local raw copy `data/raw/campaign` has 160 valid records with `rep >= 1`, including 3 pilots; `\resTotalRuns` is 157. Key scan found no key files and no key material in plain or gzip files. SHA-256 manifest: `data/archive/manifest.sha256`. DOI deposit is not created. Offline checks since the archive: `data/processed/v_recompute.md`, `param_replay.md`, `lemma1_dep.md`, `return_rule.md`, `lemma1_dep.md`, `literature_nstar.md`.

Pilot `e9_n6_k1#0`, run 51565124686, finished invalid: V6 only. Repeat run 51579004422 is valid; recorded TPSmax_cap 3176.2 is one pilot, not \(\psi(n=6)\). Counted runs `e9_n6_k1#1`–`#5` are valid: 2698.7, 2401.7, 3243.8, 2486.5, 2395.1 TPS. `e9_an.py` gives \(\psi(n=6,k=1)=0.97\) \([0.85, 1.11]\). The interval excludes \(\varphi=0.50\) and includes \(\psi=1\). Note: `data/processed/e9_n6_pilot.md`. Commit 002dd12 put `e0_uplink.yml`, `e0_gencap.yml`, `e10_flap20_hold` and `restore_holdoff_s` on `main`. Generator-capacity run dispatched as 51763556625.

The sections below are the campaign journal as of 21.12.2026 and are kept as history.

Repo: `bpenyak/bft-testbed`. Results branch: `campaign-data`.

## Progress (capped by `need_valid`)

| Block | Status | Valid |
|-------|--------|-------|
| E1 TPSmax \(n\in\{4,5,6,8,10\}\) | **done** (n=10 closed again by `#8`) | 5/5 each (n=5: 6) |
| E4 crash \(f\)/\(f+1\) | **done** | 3/3 each n |
| E5-core + e5n6 silent | **done** | 3/3 each |
| E7 controller | **done** | baseline/fault_ramp/load_osc 5/5 |
| E7b (ABC plan) | **done** (19.12.2026) | 5/5 each |
| **v1.2 E11** | **running** | `e11_e1_n10_rt4` 1/3; `e11_silent_k1_rt4` 1/3; `e11_silent_k2_rt4` 0/3 (+ pilot #0) |
| **v1.2 E9 / E10** | queued (gates) | E9 waits on 3× `e11_silent_k1_rt4`; E10 on 5× `e9_n10_k1` |

E7b: the E6b gate on the detector failed (test split: +0.05 p_d vs the +0.10 required), so the
detector is not changed. Two cheap arms remain: static QBFT (controller in shadow mode; the twin
of `e7_fault_ramp`) and the override threshold below 1/n (tau = 0.09), which on E7 fault_ramp
would have fired 29-45 s after onset with no false flag in 4.6 h of healthy runs
(`analysis/tau_replay.py`, `analysis/static_vs_adaptive.py`).

E7b result (medians, 5 runs per arm): p95 latency with one silent validator 10.6 s static,
10.5 s at tau = 0.14, 2.0 s at tau = 0.09 (fault-free 2.0 s); with two silent validators 11.5 s,
2.0 s, 2.0 s. tau = 0.09: first PROTECT 35 s after onset, new set in a block after 46 s,
0 PROTECT in 5 fault-free runs (as tau = 0.14).

Geometric-mean `TPSmax_cap` in `numbers.tex` (tx/s): n=4 **3252**, n=5 **3212**, n=6 **2701**,
n=8 **2709**, n=10 **2563**. Fitted \(L_r=2329\) ≪ MMC case-(ii) threshold (~75k at \(d=2\)) →
**60 validators not certifiable** (unchanged verdict).

## `e1_n10#8` stored valid; `numbers.tex` recomputed (21.12.2026 ~16:20 UTC)

`e1_n10#8` (run 50791095271) finished 12:41 UTC, **valid** (all gates true), `TPSmax_cap` 2522
at \(\lambda=2500\). Valid n=10 sample is now reps **1, 5, 6, 7, 8** (rep 3 remains invalid).
Orchestrator dispatched E11 immediately (`e11_e1_n10_rt4#1` at 12:42 UTC).

`python analysis/fetch.py` then E1/E2/E7/cost refresh + `unified.py` (full `run_all.py` E6
bootstrap was interrupted twice by process kill; E4/E5/E6 block reused from 19.12 summary —
unchanged by the n=10 swap). Key macro deltas vs the pre-audit 5-run set that still included #3:

| Macro | Before | After |
|---|---|---|
| \(\mathrm{TPS}_r\) / `\resTPSmaxNten` | 2583 | **2563** |
| \(L_r\) / `\resLr` | 2346 | **2329** (−0.7 %) |
| B1 LCB @60 / `\resBoneLCB` | 391 | **388** |
| B2 LCB @60 / `\resBtwoLCB` | 65 | **65** |
| `\resUniNcapADOne` (150 TPS, \(d=1\)) | 156 | **155** |
| `\resUniNcapElDOne` / `ElDTwo` | 11 / 10 | **11 / 10** |
| `\resUniShortfall` | 32 | **32** |
| `\resMsgsPerBlockNten` | 70232 | **76218** (E2 re-fit with #8) |

Case remains **(ii), not certified**. Campaign need_valid for the closed E1–E7b block is 109/109
again; v1.2 adds E11/E9/E10 on top.

## Correction of 21.12.2026: `e1_n10#3` is invalid (superseded by `#8` above)

An audit re-evaluated all 116 stored-valid records with `run/report.py` on the run artifacts.
One counted run differed: `e1_n10#3` (run 49695094785). Its CI report job had stored it as
invalid (`V1_mesh_rtt` false). Commit b6ce50b7 on `campaign-data` (16.12.2026 03:14 UTC) then
marked it valid "after V1 re-eval (RTT tol 15 ms)". The data do not support that: the link
between ranks 2 and 8 measured 139.1 / 147.8 ms (baseline 82.6 / 95.9 ms, so it could not be
equalised to 80 ms), outside 80 +- 5, 10 and 15 ms; the other 108 peer measurements of the run
are within 1.7 ms of 80. Commit 50939a58 restores the file stored by CI byte for byte (decision
of the author, 21.12.2026). The second difference, `e1_n4#0`, is a rep-0 test run stored before
the V6 rule was tightened; rep 0 is not counted anywhere.

Consequences (historical, before `#8`): E1 at n = 10 had 4 valid runs; removing #3 alone would
have moved \(L_r\) 2346 → 2306. With `#8` in the sample instead, see the recomputation section
above (\(L_r\) 2346 → 2329).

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
