# Campaign status (paper 4 / dissertation ch. 4)

Updated: **2026-12-16**. Repo: `bpenyak/bft-testbed`. Results branch: `campaign-data`.

## Progress (capped by `need_valid`)

| Block | Status | Valid |
|-------|--------|-------|
| E1 TPSmax \(n\in\{4,5,6,8,10\}\) | **done** | 5/5 each (n=5: 6) |
| E4 crash \(f\)/\(f+1\) | n=4 **done** | e4_n4 3/3; other n pending |
| E5-core | **in progress** | ≥1/3 on delay200, skew5, partition55, loss25, selective |
| E6–E7 | after E5 | pilots OK |
| **Campaign** | ~**33/94** | `campaign.yml` unpaused |

Median `TPSmax_cap` (tx/s): n=4 **3204**, n=5 **3021**, n=6 **2628**, n=8 **2710**, n=10 **2617**.  
Raw \(L_r(10)\approx2617\) ≪ MMC case-(ii) threshold (~75k at \(d=2\)) → **60 validators not certifiable** under the MMC load model (expected outcome).

## Ops notes

- RTT verify tolerance **±15 ms**; Besu `--sync-min-peers=1`.
- E1 adaptive: stop coarse on `generator_ok=false` or p95≥15 s; recover drain before fine; extend fine until capacity fail.
- Orchestrator scans **full** pending queue for jobs that fit free slots (do not stall behind `e1_n10`).

Workstation: `python campaign/status.py`, `python campaign/watch_once.py`.
