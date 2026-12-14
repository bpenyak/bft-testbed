#!/usr/bin/env bash
# E0_probe: one runner of the step-2 reconnaissance (notes/EXPERIMENT_PROTOCOL.md, 4a).
# Network: infra/net/mesh.py (WireGuard mesh, repo signalling, RTT equalisation; D2a).
# Env: JOB_IDX, JOBS, NEED, TARGET_RTT_MS, BESU_IMAGE, OUT, MIN_BLOCKS (default 30)
#      + GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA, RUN_KEY for signalling.
# Writes only public material to $OUT (uploaded as a public artifact).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
LIB=(python3 "$HERE/probe_lib.py")
MESH=(python3 "$HERE/../net/mesh.py")
: "${JOB_IDX:?}" "${JOBS:?}" "${NEED:?}" "${TARGET_RTT_MS:?}" "${BESU_IMAGE:?}" "${OUT:?}"
MIN_BLOCKS=${MIN_BLOCKS:-30}
export SHARE="${RUNNER_TEMP:-/tmp}/share"
DATA="${RUNNER_TEMP:-/tmp}/besu-data"
WORK="${RUNNER_TEMP:-/tmp}/work"
mkdir -p "$OUT" "$SHARE/flags" "$DATA" "$WORK"
chmod 777 "$DATA" "$WORK"

log() { echo "[$(date -u +%H:%M:%S) j$JOB_IDX] $*"; }
status() { echo "{\"stage\": \"$1\", \"ok\": $2}" >> "$OUT/stages.jsonl"; }
DOCKER_USER="$(id -u):$(id -g)"
besu() { docker run --rm --user "$DOCKER_USER" -v "$DATA:/data" -v "$WORK:/work" "$BESU_IMAGE" "$@"; }

# --- 0. tools and environment
log "installing tools"
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools iperf3 faketime nftables >/dev/null
docker pull -q "$BESU_IMAGE" >/dev/null
docker image inspect --format '{{json .RepoDigests}}' "$BESU_IMAGE" > "$OUT/besu_image_digest.json"
"${LIB[@]}" env-info > "$OUT/env.json"

# --- 1. mesh: select NEED eligible runners out of JOBS, WireGuard, baseline RTT
set +e
"${MESH[@]}" up --need "$NEED"
rc=$?
set -e
if [ "$rc" -eq 3 ]; then
  log "spare runner, not selected"
  status selected false
  exit 0
elif [ "$rc" -ne 0 ]; then
  status mesh false
  exit 1
fi
export IDX N="$NEED"
IDX=$(cat "$OUT/rank")
WGIP=$("${LIB[@]}" ip)
python3 -m http.server 8000 --bind "$WGIP" --directory "$SHARE" >/dev/null 2>&1 &
"${LIB[@]}" barrier http_up
status mesh true

# --- 2. bandwidth on the raw tunnel (N-1 slots, one client per server per slot)
iperf3 -s -D -B "$WGIP" -p 5201
"${LIB[@]}" barrier iperf_ready
for k in $(seq 1 $((N - 1))); do
  peer=$(( (IDX + k) % N ))
  "${LIB[@]}" barrier "iperf_s$k"
  iperf3 -c "$("${LIB[@]}" ip "$peer")" -B "$WGIP" -p 5201 -t 5 -J > "$OUT/iperf_to_n$peer.json" || true
done
"${LIB[@]}" barrier iperf_done

# --- 3. RTT equalisation (netem per peer on wg0) and verification -- gate G2
"${LIB[@]}" barrier baseline_done
"${MESH[@]}" equalize --target-rtt "$TARGET_RTT_MS"
"${LIB[@]}" barrier equalized
"${MESH[@]}" verify --target-rtt "$TARGET_RTT_MS" --tolerance 5
sudo wg show wg0 latest-handshakes > "$OUT/wg_handshakes.txt" || true
"${LIB[@]}" fault-probe > "$OUT/faults.json" || true
"${LIB[@]}" barrier net_done
status network true

# --- 4. Besu QBFT network of N validators over wg0
# Besu no longer creates a missing node key; the key file never leaves this runner.
(umask 077; printf '0x%s' "$(openssl rand -hex 32)" > "$DATA/key")
besu --data-path=/data public-key export --to=/data/key.pub >/dev/null
besu --data-path=/data public-key export-address --to=/data/address >/dev/null
cp "$DATA/key.pub" "$DATA/address" "$SHARE/"
"${LIB[@]}" barrier keys_ready
if [ "$IDX" -eq 0 ]; then
  for i in $(seq 0 $((N - 1))); do
    mkdir -p "$WORK/collected/n$i"
    "${LIB[@]}" fetch "$i" address "$WORK/collected/n$i/address"
    "${LIB[@]}" fetch "$i" key.pub "$WORK/collected/n$i/key.pub"
  done
  "${LIB[@]}" validators --collected "$WORK/collected" --out "$WORK/validators.json"
  besu rlp encode --from=/work/validators.json --type=QBFT_EXTRA_DATA --to=/work/extra_data.txt >/dev/null
  "${LIB[@]}" genesis --collected "$WORK/collected" --extra-data "$WORK/extra_data.txt"
  touch "$SHARE/flags/genesis_ready"
fi
"${LIB[@]}" fetch 0 flags/genesis_ready "$WORK/genesis_ready"
"${LIB[@]}" fetch 0 genesis.json "$DATA/genesis.json"
"${LIB[@]}" fetch 0 static-nodes.json "$DATA/static-nodes.json"
cp "$DATA/genesis.json" "$OUT/genesis.json"
cp "$DATA/static-nodes.json" "$OUT/static-nodes.json"
"${LIB[@]}" barrier genesis_fetched

log "starting Besu"
docker run -d --name besu --network host --user "$DOCKER_USER" -v "$DATA:/data" "$BESU_IMAGE" \
  --data-path=/data --genesis-file=/data/genesis.json \
  --p2p-host="$WGIP" --p2p-interface="$WGIP" --p2p-port=30303 \
  --discovery-enabled=false \
  --rpc-http-enabled --rpc-http-host=127.0.0.1 --rpc-http-port=8545 \
  --rpc-http-api=ETH,NET,QBFT,ADMIN --host-allowlist=localhost,127.0.0.1 \
  --min-gas-price=0 \
  --metrics-enabled --metrics-host=127.0.0.1 --metrics-port=9545 >/dev/null

if "${LIB[@]}" besu-wait --min-blocks "$MIN_BLOCKS" --timeout 600 > "$OUT/besu.json"; then
  status besu true
else
  status besu false
fi
curl -s http://127.0.0.1:9545/metrics > "$OUT/besu_metrics.txt" || true
"${LIB[@]}" barrier besu_done --timeout 900 || true
docker logs besu > "$OUT/besu.log" 2>&1 || true
docker stop besu >/dev/null || true

# --- 5. leave together: peers may still poll this node's flags for a few seconds
"${LIB[@]}" barrier leave --timeout 300 || true
sleep 15
log "done"
