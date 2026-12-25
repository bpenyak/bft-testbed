#!/usr/bin/env bash
# Generator-capacity node. NEED ranks: ranks 0..NEED-2 are RPC sinks, rank NEED-1
# is the campaign load generator. Mesh and 80 ms equalisation match the campaign.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
LIB=(python3 "$ROOT/infra/probe/probe_lib.py")
MESH=(python3 "$ROOT/infra/net/mesh.py")
: "${JOB_IDX:?}" "${JOBS:?}" "${NEED:?}" "${TARGET_RTT_MS:?}" "${OUT:?}"
export SHARE="${RUNNER_TEMP:-/tmp}/share"
WORK="${RUNNER_TEMP:-/tmp}/work"
mkdir -p "$OUT" "$SHARE/flags" "$WORK"

log() { echo "[$(date -u +%H:%M:%S) j$JOB_IDX] $*"; }
status() { echo "{\"stage\": \"$1\", \"ok\": $2}" >> "$OUT/stages.jsonl"; }

log "installing tools"
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools >/dev/null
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
# A failed generator must release the sinks instead of leaving them at a barrier.
on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ]; then
    touch "$SHARE/flags/abort"
    status aborted true
    log "aborting run (rc=$rc)"
    sleep 30
  fi
}
trap on_exit EXIT
"${LIB[@]}" barrier http_up
status mesh true

"${MESH[@]}" equalize --target-rtt "$TARGET_RTT_MS"
"${LIB[@]}" barrier equalized
"${MESH[@]}" verify --target-rtt "$TARGET_RTT_MS" --tolerance 15
status network true

GEN=$((NEED - 1))
if [ "$IDX" -lt "$GEN" ]; then
  echo sink > "$OUT/role"
  python3 "$HERE/sink.py" --bind "$WGIP" --port 8545 &
  echo $! > "$WORK/sink.pid"
  "${LIB[@]}" barrier sink_up
  "${LIB[@]}" barrier ramp_done
else
  echo generator > "$OUT/role"
  python3.12 -m venv "$WORK/venv"
  "$WORK/venv/bin/pip" install -q eth-account==0.13.4 aiohttp==3.11.10 coincurve==20.0.0
  "${LIB[@]}" barrier sink_up
  EPS=()
  for i in $(seq 0 $((GEN - 1))); do
    EPS+=("http://$("${LIB[@]}" ip "$i"):8545")
  done
  "$WORK/venv/bin/python" "$HERE/gencap.py" "${EPS[@]}"
  "${LIB[@]}" barrier ramp_done
fi
status done true
