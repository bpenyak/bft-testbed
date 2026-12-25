#!/usr/bin/env bash
# One runner of an experimental run (notes/EXPERIMENT_PROTOCOL.md; step 3).
# Mesh of n+1 nodes (infra/net/mesh.py, D2a): ranks 0..n-1 are QBFT validators,
# rank n is the load generator and coordinator (genesis, run start, run end).
# Env: JOB_IDX, JOBS, CONFIG (configs/runs/*.json), BESU_IMAGE, OUT
#      + GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA, RUN_KEY for signalling.
# Only public material goes to $OUT (public artifact) and $SHARE (mesh-only HTTP).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
LIB=(python3 "$ROOT/infra/probe/probe_lib.py")
MESH=(python3 "$ROOT/infra/net/mesh.py")
: "${JOB_IDX:?}" "${JOBS:?}" "${CONFIG:?}" "${BESU_IMAGE:?}" "${OUT:?}"
REP=${REP:-1}
mkdir -p "$OUT"
# Effective config of this replicate: seed offset and replicate tag.
python3 - "$CONFIG" "$REP" "$OUT/config.json" <<'EOF'
import json, os, sys
src, rep, dst = sys.argv[1], int(sys.argv[2]), sys.argv[3]
c = json.load(open(src))
c["config"] = os.path.splitext(os.path.basename(src))[0]
c["rep"] = rep
c["seed"] = c["seed"] + 1000 * rep
c["name"] = f"{c['config']}#{rep}"
steps = c["load"]["steps"]
if isinstance(steps, dict) and "lambda_frac" in steps:
    # lambda = frac * median TPSmax_cap of the valid E1 runs (branch campaign-data)
    import base64, statistics, urllib.request
    def gh(path):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/contents/{path}?ref=campaign-data",
            headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                     "Accept": "application/vnd.github+json"})
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    caps = []
    for it in gh(f"results/{steps['lambda_from']}"):
        r = json.loads(base64.b64decode(gh(it["path"])["content"]))
        if r.get("valid") and r.get("rep", 1) >= 1 and (r.get("summary") or {}).get("tpsmax_cap"):
            caps.append(r["summary"]["tpsmax_cap"])
    if not caps:
        sys.exit(f"no valid results of {steps['lambda_from']} to set lambda")
    steps["tpsmax_ref"] = statistics.median(caps)
    steps["tpsmax_ref_runs"] = len(caps)
    steps["lambda"] = int(round(steps["lambda_frac"] * steps["tpsmax_ref"]))
json.dump(c, open(dst, "w"), indent=1)
EOF
CONFIG="$OUT/config.json"
cfg() { python3 -c "import json,sys; c=json.load(open('$CONFIG')); print(eval(sys.argv[1], {}, {'c': c}))" "$1"; }
NV=$(cfg 'c["n"]')
NS=$(cfg 'c.get("standby", 0)')        # E7: standby full nodes, ranks NV..NV+NS-1
NB=$((NV + NS))                         # Besu nodes; rank NB is the generator
NEED=$((NB + 1))
ADAPTIVE=$(cfg '1 if c.get("adaptive") else 0')
TARGET_RTT_MS=$(cfg 'c.get("target_rtt_ms", 80)')
PERIOD=$(cfg 'c["besu"]["block_period_s"]')
REQ_TIMEOUT=$(cfg 'c["besu"]["request_timeout_s"]')
CONSENSUS=$(cfg 'c["besu"].get("consensus", "qbft")')
if [ "$CONSENSUS" = ibft2 ]; then
  EXTRA_TYPE=IBFT_EXTRA_DATA
  RPC_API=IBFT
elif [ "$CONSENSUS" = qbft ]; then
  EXTRA_TYPE=QBFT_EXTRA_DATA
  RPC_API=QBFT
else
  echo "unsupported consensus $CONSENSUS" >&2
  exit 1
fi
if [ "$ADAPTIVE" = 1 ] && [ "$CONSENSUS" != qbft ]; then
  echo "adaptive validator contract requires QBFT" >&2
  exit 1
fi
RUN_TIMEOUT=$(cfg 'c.get("run_timeout_s", 7200)')
export SHARE="${RUNNER_TEMP:-/tmp}/share"
DATA="${RUNNER_TEMP:-/tmp}/besu-data"
WORK="${RUNNER_TEMP:-/tmp}/work"
mkdir -p "$OUT" "$SHARE/flags" "$DATA" "$WORK"
chmod 777 "$DATA" "$WORK"

log() { echo "[$(date -u +%H:%M:%S) j$JOB_IDX] $*"; }
status() { echo "{\"stage\": \"$1\", \"ok\": $2, \"t\": $(date +%s)}" >> "$OUT/stages.jsonl"; }
DOCKER_USER="$(id -u):$(id -g)"
besu() { docker run --rm --user "$DOCKER_USER" -v "$DATA:/data" -v "$WORK:/work" "$BESU_IMAGE" "$@"; }

# --- 0. tools and environment
log "installing tools"
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools faketime nftables >/dev/null
docker pull -q "$BESU_IMAGE" >/dev/null
docker image inspect --format '{{json .RepoDigests}}' "$BESU_IMAGE" > "$OUT/besu_image_digest.json"
"${LIB[@]}" env-info > "$OUT/env.json"
chronyc tracking > "$OUT/chrony.txt" 2>&1 || timedatectl timesync-status > "$OUT/chrony.txt" 2>&1 || true

# --- 1. mesh of n+1 nodes, RTT equalisation (gates V1)
set +e
"${MESH[@]}" up --need "$NEED"
rc=$?
set -e
if [ "$rc" -eq 3 ]; then
  log "spare runner, not selected"; status selected false
  GH_TOKEN="$GITHUB_TOKEN" gh workflow run campaign.yml -R "$GITHUB_REPOSITORY" >/dev/null 2>&1 || true
  exit 0
elif [ "$rc" -ne 0 ]; then
  status mesh false; exit 1
fi
export IDX N="$NEED"
IDX=$(cat "$OUT/rank")
WGIP=$("${LIB[@]}" ip)
python3 -m http.server 8000 --bind "$WGIP" --directory "$SHARE" >/dev/null 2>&1 &
# On failure tell the peers (they poll flags/abort) instead of leaving them at a barrier.
on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ]; then
    touch "$SHARE/flags/abort"; status aborted true; log "aborting run (rc=$rc)"
    docker logs besu 2>&1 | gzip > "$OUT/besu.log.gz" || true
    sleep 60
  fi
}
trap on_exit EXIT
"${LIB[@]}" barrier http_up
"${LIB[@]}" barrier baseline_done
"${MESH[@]}" equalize --target-rtt "$TARGET_RTT_MS"
"${LIB[@]}" barrier equalized
# ±15 ms: ±5 and ±10 still rejected good E1 runs (e1_n8#3 at 73 ms; e1_n10#3 V1-only fail with TPSmax)
"${MESH[@]}" verify --target-rtt "$TARGET_RTT_MS" --tolerance 15
"${LIB[@]}" barrier net_done
status network true

# --- 2. keys and genesis (validators: keys; generator: senders, genesis)
if [ "$IDX" -lt "$NB" ]; then
  ROLE=$([ "$IDX" -lt "$NV" ] && echo validator || echo standby)
  # Besu no longer creates a missing node key; the key file never leaves this runner.
  (umask 077; printf '0x%s' "$(openssl rand -hex 32)" > "$DATA/key")
  besu --data-path=/data public-key export --to=/data/key.pub >/dev/null
  besu --data-path=/data public-key export-address --to=/data/address >/dev/null
  cp "$DATA/key.pub" "$DATA/address" "$SHARE/"
  cp "$DATA/address" "$OUT/address"          # public: maps rank -> validator (E6 truth)
else
  ROLE=generator
  python3 -m venv "$WORK/venv"
  "$WORK/venv/bin/pip" install -q eth-account==0.13.4 aiohttp==3.11.10 coincurve==20.0.0
  PY="$WORK/venv/bin/python"
  "$PY" "$HERE/driver.py" senders --config "$CONFIG" --out "$WORK/alloc.json"
fi
echo "$ROLE" > "$OUT/role"
"${LIB[@]}" barrier keys_ready
if [ "$ROLE" = generator ]; then
  for i in $(seq 0 $((NB - 1))); do
    mkdir -p "$WORK/collected/n$i"
    "${LIB[@]}" fetch "$i" address "$WORK/collected/n$i/address"
    "${LIB[@]}" fetch "$i" key.pub "$WORK/collected/n$i/key.pub"
  done
  python3 -c "import json,sys; json.dump([{'rank': i, 'address': open(f'$WORK/collected/n{i}/address').read().strip()} for i in range($NB)], open('$SHARE/nodes.json','w'))"
  "${LIB[@]}" validators --validators "$NV" --collected "$WORK/collected" --out "$WORK/validators.json"
  CONTRACT=()
  if [ "$ADAPTIVE" = 1 ]; then
    # Validator set from the contract (E7, actuation A1); extraData lists no validators.
    docker run --rm -v "$HERE:/src:ro" ethereum/solc:0.8.19 --optimize --evm-version london \
      --bin-runtime /src/Validators.sol > "$WORK/solc.txt"
    "$PY" "$HERE/contract.py" genesis --solc-out "$WORK/solc.txt" \
      --validators "$WORK/validators.json" --seed "$(cfg 'c["seed"]')" --out "$WORK/contract.json"
    cp "$WORK/contract.json" "$OUT/"
    echo '[]' > "$WORK/extra_validators.json"
    CONTRACT=(--contract "$WORK/contract.json")
  else
    cp "$WORK/validators.json" "$WORK/extra_validators.json"
  fi
  besu rlp encode --from=/work/extra_validators.json --type="$EXTRA_TYPE" --to=/work/extra_data.txt >/dev/null
  "${LIB[@]}" genesis --validators "$NV" --nodes "$NB" --collected "$WORK/collected" \
    --extra-data "$WORK/extra_data.txt" --alloc "$WORK/alloc.json" "${CONTRACT[@]}" \
    --block-period "$PERIOD" --request-timeout "$REQ_TIMEOUT" --consensus "$CONSENSUS"
  cp "$SHARE/genesis.json" "$SHARE/static-nodes.json" "$SHARE/nodes.json" "$OUT/"
  touch "$SHARE/flags/genesis_ready"
fi
GEN=$NB
"${LIB[@]}" fetch "$GEN" flags/genesis_ready "$WORK/genesis_ready"
"${LIB[@]}" barrier genesis_ready

# --- 3. validators/standby: Besu, resource accounting, faults; generator: driver
if [ "$ROLE" != generator ]; then
  "${LIB[@]}" fetch "$GEN" genesis.json "$DATA/genesis.json"
  "${LIB[@]}" fetch "$GEN" static-nodes.json "$DATA/static-nodes.json"
  SKEW=$(cfg "next((f['offset_s'] for f in c.get('faults', []) if f['type'] == 'clock_skew' and $IDX in f['ranks']), '')")
  FT=()
  if [ -n "$SKEW" ]; then
    LIBFT=$(dpkg -L libfaketime | grep 'libfaketime.so.1$' | head -1)
    FT=(-v "$LIBFT:/opt/faketime.so:ro" -e LD_PRELOAD=/opt/faketime.so
        -e FAKETIME="$(case $SKEW in -*) echo "$SKEW";; *) echo "+$SKEW";; esac)s"
        -e FAKETIME_DONT_FAKE_MONOTONIC=1)
    log "clock skew ${SKEW}s for Besu"
  fi
  BESU_EXTRA=$(cfg '" ".join(c["besu"].get("extra_flags", []))')
  log "starting Besu"
  # JSON-RPC listens only on the WireGuard address (private mesh, not the internet).
  # shellcheck disable=SC2086
  docker run -d --name besu --network host --user "$DOCKER_USER" "${FT[@]}" \
    -v "$DATA:/data" "$BESU_IMAGE" \
    --data-path=/data --genesis-file=/data/genesis.json \
    --p2p-host="$WGIP" --p2p-interface="$WGIP" --p2p-port=30303 \
    --discovery-enabled=false \
    --rpc-http-enabled --rpc-http-host="$WGIP" --rpc-http-port=8545 \
    --rpc-http-api=ETH,NET,"$RPC_API",ADMIN,TXPOOL --host-allowlist='*' \
    --rpc-http-max-active-connections=1000 \
    --min-gas-price=0 \
    --sync-min-peers=1 \
    --tx-pool-max-prioritized=100000 --tx-pool-max-future-by-sender=1000 \
    --metrics-enabled --metrics-host=127.0.0.1 --metrics-port=9545 $BESU_EXTRA >/dev/null
  python3 "$ROOT/metrics/resources.py" --out "$OUT" > "$OUT/resources.log" 2>&1 &
  RES_PID=$!
  ( "${LIB[@]}" fetch "$GEN" run_start.json "$WORK/run_start.tmp" --timeout "$RUN_TIMEOUT" \
    && mv "$WORK/run_start.tmp" "$WORK/run_start.json" ) &
  sudo python3 "$ROOT/faults/faults.py" --config "$CONFIG" --rank "$IDX" --n "$NB" \
    --start-file "$WORK/run_start.json" --mesh "$OUT/mesh.json" --out "$OUT" \
    > "$OUT/faults.log" 2>&1 &
  FAULT_PID=$!
  status besu_started true
  set +e
  "${LIB[@]}" fetch "$GEN" flags/run_done "$WORK/run_done" --timeout "$RUN_TIMEOUT"
  rc=$?
  set -e
  status run_done "$([ $rc -eq 0 ] && echo true || echo false)"
  sudo kill -TERM "$FAULT_PID" 2>/dev/null || true
  kill -TERM "$RES_PID" 2>/dev/null || true
  wait "$FAULT_PID" "$RES_PID" 2>/dev/null || true
  curl -s "http://127.0.0.1:9545/metrics" | gzip > "$OUT/besu_metrics_final.prom.gz" || true
  docker logs besu 2>&1 | gzip > "$OUT/besu.log.gz" || true
  docker rm -f besu >/dev/null || true
else
  set +e
  "$PY" "$HERE/driver.py" run --config "$CONFIG" 2>&1 | tee "$OUT/driver.log"
  rc=${PIPESTATUS[0]}
  set -e
  status driver "$([ $rc -eq 0 ] && echo true || echo false)"
  touch "$SHARE/flags/run_done"
fi

# --- 4. leave together: peers may still poll this node's flags for a few seconds
"${LIB[@]}" barrier leave --timeout 600 || true
sleep 15
log "done"
