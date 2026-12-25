#!/usr/bin/env bash
# Aggregate uplink of one runner-class node. Rank 0 sends; the other selected
# ranks receive. Measured on the raw tunnel and again after 80 ms equalisation.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
LIB=(python3 "$ROOT/infra/probe/probe_lib.py")
MESH=(python3 "$ROOT/infra/net/mesh.py")
: "${JOB_IDX:?}" "${JOBS:?}" "${NEED:?}" "${TARGET_RTT_MS:?}" "${OUT:?}"
export SHARE="${RUNNER_TEMP:-/tmp}/share"
mkdir -p "$OUT" "$SHARE/flags"

log() { echo "[$(date -u +%H:%M:%S) j$JOB_IDX] $*"; }
status() { echo "{\"stage\": \"$1\", \"ok\": $2}" >> "$OUT/stages.jsonl"; }

log "installing tools"
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools iperf3 >/dev/null
"${LIB[@]}" env-info > "$OUT/env.json"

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

iperf_phase() {
  local tag=$1
  if [ "$IDX" -eq 0 ]; then
    "${LIB[@]}" barrier "srv_${tag}"
    iperf3 -c "$("${LIB[@]}" ip 1)" -B "$WGIP" -p 5201 -t 8 -J > "$OUT/one_${tag}.json" || true
    "${LIB[@]}" barrier "one_${tag}"
    "${LIB[@]}" barrier "srvagg_${tag}"
    local pids=()
    local peer
    for peer in $(seq 1 $((NEED - 1))); do
      iperf3 -c "$("${LIB[@]}" ip "$peer")" -B "$WGIP" -p 5201 -P 4 -t 10 -J \
        > "$OUT/agg_${tag}_to_n${peer}.json" &
      pids+=($!)
    done
    local pid
    for pid in "${pids[@]}"; do wait "$pid" || true; done
    "${LIB[@]}" barrier "agg_${tag}"
  else
    if [ "$IDX" -eq 1 ]; then
      iperf3 -s -D -B "$WGIP" -p 5201
    fi
    "${LIB[@]}" barrier "srv_${tag}"
    "${LIB[@]}" barrier "one_${tag}"
    sudo pkill -x iperf3 || true
    iperf3 -s -D -B "$WGIP" -p 5201
    "${LIB[@]}" barrier "srvagg_${tag}"
    "${LIB[@]}" barrier "agg_${tag}"
    sudo pkill -x iperf3 || true
  fi
}

iperf_phase raw
"${MESH[@]}" equalize --target-rtt "$TARGET_RTT_MS"
"${LIB[@]}" barrier equalized
"${MESH[@]}" verify --target-rtt "$TARGET_RTT_MS" --tolerance 15
status network true
iperf_phase equalized
echo uplink > "$OUT/role"
status done true
