#!/usr/bin/env bash
# E0_probe: one node of the step-2 reconnaissance (notes/EXPERIMENT_PROTOCOL.md, 4a).
# Runs on a GitHub-hosted runner already joined to the tailnet.
# Env: N, IDX, RUN_TAG, BESU_IMAGE, OUT, MIN_BLOCKS (default 30).
# Writes only public material to $OUT (uploaded as a public artifact).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
LIB=(python3 "$HERE/probe_lib.py")
: "${N:?}" "${IDX:?}" "${RUN_TAG:?}" "${BESU_IMAGE:?}" "${OUT:?}"
MIN_BLOCKS=${MIN_BLOCKS:-30}
export SHARE="${RUNNER_TEMP:-/tmp}/share"
DATA="${RUNNER_TEMP:-/tmp}/besu-data"
WORK="${RUNNER_TEMP:-/tmp}/work"
mkdir -p "$OUT" "$SHARE/flags" "$DATA" "$WORK"
chmod 777 "$DATA" "$WORK"

log() { echo "[$(date -u +%H:%M:%S) n$IDX] $*"; }
status() { echo "{\"stage\": \"$1\", \"ok\": $2}" >> "$OUT/stages.jsonl"; }
besu() { docker run --rm -v "$DATA:/data" -v "$WORK:/work" "$BESU_IMAGE" "$@"; }

# --- 0. tools and environment (before the barrier, so slow installs do not stall peers)
log "installing tools"
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iperf3 faketime nftables >/dev/null
docker pull -q "$BESU_IMAGE" >/dev/null
docker image inspect --format '{{json .RepoDigests}}' "$BESU_IMAGE" > "$OUT/besu_image_digest.json"
"${LIB[@]}" env-info > "$OUT/env.json"

# Node key is created inside the node and never leaves it; only address and public key are shared.
besu --data-path=/data public-key export --to=/data/key.pub >/dev/null
besu --data-path=/data public-key export-address --to=/data/address >/dev/null
cp "$DATA/key.pub" "$DATA/address" "$SHARE/"

# --- 1. tailnet barrier
log "waiting for $N nodes in the tailnet ($RUN_TAG)"
"${LIB[@]}" peers --timeout 1200
cp "$SHARE/peers.json" "$OUT/peers.json"
TSIP=$("${LIB[@]}" ip)
python3 -m http.server "8000" --bind "$TSIP" --directory "$SHARE" >/dev/null 2>&1 &
"${LIB[@]}" barrier http_up
status tailnet true

# --- 2. network: iperf3 in N-1 slots (each slot is a permutation: one client per server)
iperf3 -s -D -B "$TSIP" -p 5201
"${LIB[@]}" barrier iperf_ready
for k in $(seq 1 $((N - 1))); do
  peer=$(( (IDX + k) % N ))
  "${LIB[@]}" barrier "iperf_s$k"
  iperf3 -c "$("${LIB[@]}" ip "$peer")" -B "$TSIP" -p 5201 -t 5 -J > "$OUT/iperf_to_n$peer.json" || true
done
"${LIB[@]}" barrier iperf_done

for peer in $(seq 0 $((N - 1))); do
  [ "$peer" -eq "$IDX" ] && continue
  ip=$("${LIB[@]}" ip "$peer")
  tailscale ping -c 15 "$ip" > "$OUT/tsping_n$peer.txt" 2>&1 || true
  ping -c 20 -i 0.2 "$ip" > "$OUT/ping_n$peer.txt" 2>&1 || true
done
tailscale status --json > "$OUT/ts_status.json"
"${LIB[@]}" barrier net_done
status network true

# --- 3. fault tooling (D4 level 1); netem on tailscale0 runs in an exclusive slot per node
for j in $(seq 0 $((N - 1))); do
  "${LIB[@]}" barrier "fault_slot$j"
  if [ "$j" -eq "$IDX" ]; then
    peer=$(( (IDX + 1) % N ))
    "${LIB[@]}" fault-probe --peer-ip "$("${LIB[@]}" ip "$peer")" --delay-ms 50 > "$OUT/faults.json" || true
  fi
done
"${LIB[@]}" barrier faults_done
status faults true

# --- 4. Besu QBFT network of N validators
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
docker run -d --name besu --network host -v "$DATA:/data" "$BESU_IMAGE" \
  --data-path=/data --genesis-file=/data/genesis.json \
  --p2p-host="$TSIP" --p2p-interface="$TSIP" --p2p-port=30303 \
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
