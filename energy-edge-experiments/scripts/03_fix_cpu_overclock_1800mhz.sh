#!/usr/bin/env bash
# ============================================================
# FIX 3: Enable 1800 MHz CPU on all RPi4 nodes
#
# Default: 1500 MHz. RPi4 BCM2711 supports 1800 MHz with slight
# voltage increase. Run this on EACH node (or loop via SSH from ubnt1).
#
# ⚠  Requires adequate cooling. With passive heatsinks, monitor temps.
#    Thermal throttle kicks in at 80°C (drops back to 1500 MHz).
#    Consider active cooling (fan) if sustained load is expected.
# ============================================================

set -e

CONFIG_FILE="/boot/firmware/config.txt"

# On older Ubuntu 20.10 the path may be /boot/config.txt
if [ ! -f "$CONFIG_FILE" ]; then
  CONFIG_FILE="/boot/config.txt"
fi

echo "=== Current CPU frequency ==="
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq
lscpu | grep "CPU max MHz"

echo ""
echo "=== Current config.txt (relevant lines) ==="
grep -E "over_voltage|arm_freq|force_turbo" "$CONFIG_FILE" 2>/dev/null || echo "(none found)"

echo ""
echo "=== Backing up config.txt ==="
sudo cp "$CONFIG_FILE" "${CONFIG_FILE}.bak.$(date +%Y%m%d)"

echo ""
echo "=== Applying 1800 MHz overclock settings ==="

# Remove any existing overclock lines first
sudo sed -i '/^over_voltage=/d' "$CONFIG_FILE"
sudo sed -i '/^arm_freq=/d'     "$CONFIG_FILE"
sudo sed -i '/^force_turbo=/d'  "$CONFIG_FILE"

# Append new overclock block
sudo tee -a "$CONFIG_FILE" > /dev/null <<'EOF'

# --- Energy-Edge Cluster: 1800 MHz overclock (added by fix script) ---
over_voltage=6
arm_freq=1800
# force_turbo=1  # Uncomment only if ondemand governor doesn't hit 1800
EOF

echo ""
echo "=== New overclock settings ==="
grep -E "over_voltage|arm_freq|force_turbo" "$CONFIG_FILE"

echo ""
echo "✅ Settings written. Reboot required: sudo reboot"
echo "   After reboot, verify with:"
echo "     cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq"
echo "     lscpu | grep 'CPU max MHz'"

# ── To apply to ALL nodes from ubnt1 in one go ──────────────────────────
# Uncomment the block below and run this script locally on ubnt1:
#
# for node in ubnt1 ubnt2 ubnt3 ubnt4 ubnt5 ubnt6 ubnt7; do
#   echo "=== Applying to $node ==="
#   ssh $node 'bash -s' < 03_fix_cpu_overclock_1800mhz.sh
# done
#
# Then reboot all workers:
# for node in ubnt2 ubnt3 ubnt4 ubnt5 ubnt6 ubnt7; do
#   ssh $node "sudo reboot" &
# done
# wait
# sudo reboot   # reboot ubnt1 last
