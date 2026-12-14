# experiments/ — інструменти стенду

Ця тека — корінь окремого публічного репозиторію стенду (`../notes/PROBE_RUNBOOK.md`).
Готово: розвідка кроку 2 й інструменти кроку 3 (прогін, генератор, лічильники, збої).
Решта — специфікація для подальших кроків.

Протокол: `../notes/EXPERIMENT_PROTOCOL.md`; розгортання: `../notes/ROADMAP.md` (D2).
Тут лише **що** має робити кожен компонент. Усі інструменти пишуться заново;
`C:\pol\paper_3` не використовується (`../notes/DECISIONS.md`, D8). Єдина допустима
основа — власний код статті MMC (`C:\pol\parer_2\analysis`).

## Структура

| Тека / файл | Призначення | Основа |
|---|---|---|
| `.github/workflows/e0_probe.yml` | **Готово, PASS.** Крок 2: 3 ранери + запасний, сітка WireGuard, RTT до/після вирівнювання, iperf3, Besu QBFT \(n=3\); завдання `report` рахує ворота G1–G4 і видаляє гілку `mesh-signal` | новий |
| `.github/workflows/nat_check.yml` | **Готово.** Діагностика: клас NAT, регіон, пряма досяжність усіх пар | новий |
| `infra/net/` | **Готово.** `rendezvous.py` (STUN, обмін записами через гілку репозиторію), `mesh.py` (відбір придатних ранерів, WireGuard `wg0`, вирівнювання RTT `netem`) — мережа за D2a, основа для всіх подальших прогонів | новий |
| `infra/probe/` | **Готово.** `node.sh` (сценарій вузла з бар'єрами через HTTP на `wg0`), `probe_lib.py` (бар'єри, genesis, перевірки), `make_report.py` (звіт) | новий |
| `infra/natcheck/` | **Готово.** `nat_check.py`, `nat_report.py` | новий |
| `configs/matrix.yaml` | Матриця v0.2 з рівнями `core`/`extended`/`optional` (`../notes/SUFFICIENCY.md`) | — |
| `.github/workflows/run.yml`, `run/` | **Готово (крок 3).** Один прогін = один запуск workflow з конфігом `configs/runs/<name>.json`. `plan.py`: матриця \(n+1\) завдань + запасні; `node.sh`: сітка, вирівнювання RTT, ранги \(0..n-1\) — валідатори (RPC лише на `wg0`), ранг \(n\) — генератор і координатор (genesis з рахунками відправників, `driver.py`); `report.py`: ворота V1–V6, `REPORT.md` | новий |
| `load/loadgen.py` | **Готово.** Відкритий пуассонівський потік; P процесів з окремими пулами відправників; підписи готуються до початку сходинки; відправник з помилкою вибуває | новий |
| `metrics/ledger_counter.py` | **Готово.** Опитування блоків (`blocks.jsonl`); committed і затримка вікна; правило проходження з причиною провалу (M2–M3, операційне M3 з v0.4) | новий |
| `metrics/resources.py` | **Готово.** Щосекунди: CPU процесу Besu, системний CPU, байти й пакети nftables на `wg0` (P2P 30303 вхід/вихід, RPC 8545); кожні 10 с — знімок метрик Besu. Поблоковий розподіл і роль лідера — в аналізі | новий |
| `faults/faults.py` | **Готово.** Рівень 1 (D4): крах, мовчання, вибіркове мовчання, розділення, мерехтіння (`iptables` на 30303), затримка/втрати (`netem` у класах вирівнювання), зсув годинника (`faketime` у контейнері Besu, через `run/node.sh`); `faults.jsonl`, відкат за SIGTERM | новий |
| `detector/round_detector.py` | Поблоковий індикатор: номер раунду + commit seals з `extraData` (розд. «Детектор» у протоколі) | новий |
| `adaptive/controller.py` | Правило (3) Ужгородської статті: \(\tau\), \(T_{\min}\), поріг впевненості, \(w\); режими `NORMAL`/`PROTECT`/`DEGRADE` (D1: заміна резервними через контракт валідаторів, обмеження на шлюзі); `switches.jsonl` | новий |
| `analysis/tpsmax.py` | **Готово.** TPSmax на прогін, `limited_by`, `valid_for_fit` | новий |
| `analysis/lcb.py` | \(s\), \(\nu\), \(L_k\), \(B^{\mathrm{LCB}}_d\), випадки (i)–(iii) | формули як у `parer_2/analysis/simulate.py` |
| `analysis/fit_poly_nnls.py` | NNLS для \(T(n)\) і \(W_r(n)\), прапорець кривизни, відкладена перевірка E3 | частково `parer_2/analysis` |
| `analysis/resources.py` | \(c_0, c_2\) по ресурсах, умова \(c_2 n_r n_t \le c_0\), пряма оцінка каналу лідера | новий |
| `analysis/adaptive_eval.py` | \(N_{sw}\), \(T_{\text{recov}}\), \(p_{\text{miss}}\) vs межі теорем 1–2 з виміряними \(p_d, p_f, \rho\) | новий |
| `analysis/emit_numbers_tex.py` | `data/processed/*.json` → `../numbers.tex` (усі макроси з поточного `numbers.tex`) | новий |
| `analysis/make_figures.py` | Рис. 1–3 у `../figures/` (PDF) | новий |
| `requirements.txt`, `Makefile` | Залежності й цілі `e0 e1 … analyse numbers figures` | — |

## Формат даних

`data/raw/<exp>/<run_id>/`: артефакти `run-job-*` і `run-report-*`. На кожен вузол:
`config.json`, `env.json`, `chrony.txt`, `mesh.json`, `rtt_final.json`, `stages.jsonl`;
валідатор: `resources.csv`, `metrics.prom.gz`, `faults.jsonl`, `besu.log.gz`; генератор:
`blocks.jsonl`, `steps.jsonl`, `submissions.csv.gz`, `run_summary.json`, `genesis.json`;
звіт: `report.json`, `REPORT.md`.
`data/processed/`: `e1.json`, `e2.json`, `e3.json`, `forecast.json`, `e4_e5.json`,
`e6.json`, `e7.json` — джерела для `emit_numbers_tex.py`.

## Безпека

Ключі валідаторів і WireGuard генеруються на кожному ранері, не друкуються в логи, не
потрапляють в артефакти й git (`.gitignore`). Секретів у CI немає, крім вбудованого
`GITHUB_TOKEN`.
