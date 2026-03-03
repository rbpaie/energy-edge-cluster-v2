#!/usr/bin/env bash
# ============================================================
# FIX 2: Upgrade Ubuntu 20.10 → 22.04 LTS on ALL nodes
#
# ⚠ IMPORTANT: Ubuntu 20.10 → 22.04 LTS is a TWO-STEP upgrade:
#   Step A: 20.10 → 21.04 → 21.10 → 22.04  (release-by-release)
#   OR
#   Step B: Fresh flash of Ubuntu 22.04 LTS on each SD card (RECOMMENDED)
#
# RECOMMENDED: Flash fresh SD cards (safer, cleaner, avoids broken upgrades).
# This script handles the in-place upgrade path if you prefer not to reflash.
#
# Run this script ON EACH NODE individually (not in parallel).
# Start with workers (ubnt2-ubnt7) before upgrading the controller (ubnt1).
# ============================================================

set -e

echo "=== Current OS ==="
lsb_release -a

echo ""
echo "⚠  WARNING: This is a multi-step in-place OS upgrade."
echo "   Containers will be stopped during the upgrade."
echo "   Ensure you have physical or console access to recover if SSH breaks."
echo ""
read -p "Continue? (yes/no): " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
  echo "Aborted."
  exit 0
fi

echo ""
echo "=== Step 1: Saving container list before upgrade ==="
docker ps -a --format "table {{.Names}}\t{{.Image}}\t{{.Command}}" | tee ~/docker_containers_backup.txt
echo "Container list saved to ~/docker_containers_backup.txt"

echo ""
echo "=== Step 2: Full system update on current OS ==="
sudo apt-get update && sudo apt-get upgrade -y && sudo apt-get dist-upgrade -y
sudo apt-get autoremove -y

echo ""
echo "=== Step 3: Ensure update-manager-core is installed ==="
sudo apt-get install -y update-manager-core

echo ""
echo "=== Step 4: Set release upgrade policy to 'normal' (allows non-LTS) ==="
sudo sed -i 's/^Prompt=.*/Prompt=normal/' /etc/update-manager/release-upgrades

echo ""
echo "=== Step 5: Begin Ubuntu release upgrade ==="
echo "   You will be prompted interactively during the upgrade."
echo "   Accept defaults unless you have specific package preferences."
echo ""
sudo do-release-upgrade

# NOTE: After this script, you must repeat for each intermediate release:
#   20.10 → 21.04 (run script again)
#   21.04 → 21.10 (run script again)
#   21.10 → 22.04 (run script again, change Prompt=lts)
#
# After reaching 22.04 LTS, set:
#   sudo sed -i 's/^Prompt=.*/Prompt=lts/' /etc/update-manager/release-upgrades
#
# After full upgrade, re-install Docker CE (the old docker.io is removed):
#   Run script 01_fix_docker_ubnt1.sh on each node.

echo ""
echo "=== Post-upgrade: verify OS ==="
lsb_release -a

echo ""
echo "=== Post-upgrade: restart Docker and containers ==="
sudo systemctl restart docker
docker start $(docker ps -aq) 2>/dev/null || true
docker ps

echo ""
echo "✅ OS upgrade step complete. Check output above for any errors."
echo "   Reboot is recommended: sudo reboot"
