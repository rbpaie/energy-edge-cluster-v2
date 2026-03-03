#!/usr/bin/env bash
# ============================================================
# FIX 4: Recreate containers on ubnt3 (and optionally ubnt4-ubnt6)
#         to reset Docker "5 years / 20 months" stale creation timestamps.
#
# Run FROM ubnt1 via SSH, or directly on each worker node.
# ============================================================

set -e

# ── Configuration ────────────────────────────────────────────────────────
INFERENCE_IMAGE="energy-edge/inference:arm64"
INFERENCE_PORT_HTTP=8080
INFERENCE_PORT_ALT=8001
NODE_EXPORTER_IMAGE="prom/node-exporter:latest"
NODE_EXPORTER_PORT=9100

# Worker nodes to recreate (edit as needed)
WORKERS=("ubnt3" "ubnt4" "ubnt5" "ubnt6")

# ── Helper: recreate inference + node_exporter on a given node ───────────
recreate_node() {
  local NODE=$1
  local CTR_NAME="inference-pi-${NODE##ubnt}"   # e.g. ubnt3 → inference-pi-3

  echo ""
  echo "====== Recreating containers on $NODE ======"

  ssh "$NODE" bash -s <<REMOTE
set -e
echo "--- Current containers ---"
docker ps -a --format "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.CreatedAt}}"

echo ""
echo "--- Stopping and removing old containers ---"
docker stop ${CTR_NAME} node_exporter 2>/dev/null || true
docker rm   ${CTR_NAME} node_exporter 2>/dev/null || true

echo ""
echo "--- Recreating inference server ---"
docker run -d \
  --name ${CTR_NAME} \
  --restart always \
  -p ${INFERENCE_PORT_ALT}:${INFERENCE_PORT_ALT} \
  -p ${INFERENCE_PORT_HTTP}:${INFERENCE_PORT_HTTP} \
  ${INFERENCE_IMAGE}

echo ""
echo "--- Recreating node_exporter ---"
docker run -d \
  --name node_exporter \
  --restart always \
  --net="host" \
  --pid="host" \
  -v "/:/host:ro,rslave" \
  ${NODE_EXPORTER_IMAGE} \
  --path.rootfs=/host

echo ""
echo "--- New container status ---"
docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.CreatedAt}}"
echo "✅ Done on $NODE"
REMOTE
}

# ── Main ─────────────────────────────────────────────────────────────────
echo "=== Recreating containers on stale nodes: ${WORKERS[*]} ==="
echo ""
echo "⚠  This will briefly interrupt inference service on each node (~5s)."
echo "   The EA scheduler will route around each node during the restart."
echo ""
read -p "Continue? (yes/no): " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
  echo "Aborted."
  exit 0
fi

for node in "${WORKERS[@]}"; do
  recreate_node "$node"
done

echo ""
echo "=== Verifying all workers from ubnt1 ==="
for node in "${WORKERS[@]}"; do
  echo "--- $node ---"
  ssh "$node" "docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.CreatedAt}}'"
  echo ""
done

echo "✅ All done. Container timestamps are now fresh."
