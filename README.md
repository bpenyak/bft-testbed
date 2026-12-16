# bft-testbed — багатомашинний стенд Besu QBFT

Публічний репозиторій: https://github.com/bpenyak/bft-testbed (акаунт `bpenyak`).  
Стаття / розділ 4 дисертації: батьківська тека `paper_4/` (протокол, вимоги, статус).

**Статус кампанії:** [`docs/CAMPAIGN_STATUS.md`](docs/CAMPAIGN_STATUS.md)  
**Протокол (журнал):** у робочій копії статті `../notes/EXPERIMENT_PROTOCOL.md` (v0.5 → v1.0 після зведення).

Станом на **16.12.2026:** **E1 закрито** (≥5 валідних TPSmax на \(n\in\{4,5,6,8,10\}\)); **E4 n=4** = 3/3; **E5-core** триває. Результати — гілка `campaign-data`. Оркестратор: `campaign.yml` (черга не на паузі).

`C:\pol\paper_3` не використовується (D8). Формули LCB/NNLS — узгоджені зі статтею MMC (`parer_2/analysis`).

## Структура

| Тека / файл | Призначення |
|---|---|
| `.github/workflows/run.yml` | Один експериментальний прогін (`config` + `rep` + `spares`) |
| `.github/workflows/campaign.yml` | Оркестратор черги `campaign/queue.json` |
| `.github/workflows/e0_probe.yml`, `nat_check.yml` | Розвідка сітки / NAT |
| `campaign/` | `orchestrate.py`, `queue.json`, `make_configs.py`, `status.py`, `watch_once.py` |
| `configs/runs/` | E1 / E4 / E5 / E7 / пілоти |
| `infra/net/` | WireGuard mesh, equalize RTT 80±15 мс, selection.json |
| `run/` | `node.sh`, `driver.py`, `report.py`, `controller.py`, `contract.py`, Validators.sol |
| `load/`, `metrics/`, `faults/` | генератор, лічильник леджера, збої рівня 1 |
| `analysis/` | `tpsmax.py`, `mmc.py`, `detector.py`, `faults_an.py`, `e7_an.py`, `fetch.py`, `run_all.py`, … |
| `docs/` | статус кампанії для репозиторію |

## Кампанія (операційно)

```powershell
# статус з робочої станції (потрібен gh auth як bpenyak)
$env:GH_TOKEN = (gh auth token -u bpenyak)
cd experiments
python campaign/status.py
python campaign/watch_once.py   # також будить campaign.yml, якщо немає активних run.yml

# ручний старт оркестратора
gh workflow run campaign.yml -R bpenyak/bft-testbed
```

Результати: `results/<config>/r<rep>.json` на гілці `campaign-data` (лише rep≥1 у підгонку).  
Артефакти прогонів: `gh run download <id> -R bpenyak/bft-testbed`.

## Безпека

Ключі валідаторів і WireGuard генеруються на ранері, не в артефактах і не в git.  
JSON-RPC лише на `wg0`; метрики на loopback. У CI — лише `GITHUB_TOKEN`.
