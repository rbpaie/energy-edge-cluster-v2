#!/usr/bin/env bash
# ============================================================
# FIX 1: Upgrade Docker on ubnt1 from 19.03.13 → latest (28.x)
# Run FROM ubnt1 directly (not via SSH)
# ============================================================
set -e

echo "=== Current Docker version ==="
docker --version

echo ""
echo "=== Removing old Docker packages ==="
sudo apt-get remove -y docker docker-engine docker.io containerd runc 2>/dev/null || true

echo ""
echo "=== Installing prerequisites ==="
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg lsb-release

echo ""
echo "=== Adding Docker GPG key and repo ==="
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu \
  $(lsb_release -cs) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

echo ""
echo "=== Installing Docker CE ==="
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

echo ""
echo "=== Verifying new Docker version ==="
docker --version

echo ""
echo "=== Checking running containers survived upgrade ==="
docker ps

echo ""
echo "✅ Done. Docker upgraded on ubnt1."
echo "   Containers should still be running (Docker preserves them across upgrades)."
