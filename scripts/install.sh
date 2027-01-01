#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KVER="$(uname -r)"
MOK_DIR="/var/lib/shim-signed/mok"

echo "[1/5] Installing build & DKMS packages..."
sudo apt update && sudo apt install -y build-essential dkms openssl "linux-headers-${KVER}"

echo "[2/5] Checking MOK key for Secure Boot..."
if [ ! -f "${MOK_DIR}/MOK.priv" ] \vert{}\vert{} [ ! -f "${MOK_DIR}/MOK.der" ]; then
    sudo mkdir -p "${MOK_DIR}"
    sudo openssl req -new -x509 -newkey rsa:2048 \
        -keyout "${MOK_DIR}/MOK.priv" \
        -outform DER -out "${MOK_DIR}/MOK.der" \
        -nodes -days 3650 -subj "/CN=FX706HF Local Fan Module/"
    sudo chmod 600 "${MOK_DIR}/MOK.priv"
    echo "Importing MOK key. Set a one-time password, then REBOOT and enroll it in MOK Management."
    sudo mokutil --import "${MOK_DIR}/MOK.der"
    exit 0
fi

echo "[3/5] Installing kernel module via DKMS..."
sudo rm -rf "/usr/src/fx706-fan-2.1"
sudo install -d -m 0755 -o root -g root "/usr/src/fx706-fan-2.1"
sudo install -m 0644 -o root -g root "${ROOT_DIR}/kernel/fx706_fan.c" "${ROOT_DIR}/kernel/Makefile" "${ROOT_DIR}/kernel/dkms.conf" "/usr/src/fx706-fan-2.1/"
sudo dkms remove -m fx706-fan -v 1.0 --all 2>/dev/null || true
sudo dkms remove -m fx706-fan -v 2.0 --all 2>/dev/null || true
sudo dkms remove -m fx706-fan -v 2.1 --all 2>/dev/null || true
sudo dkms add -m fx706-fan -v 2.1
sudo dkms build -m fx706-fan -v 2.1
sudo dkms install -m fx706-fan -v 2.1
sudo update-initramfs -u -k "${KVER}"

echo "fx706_fan" | sudo tee /etc/modules-load.d/fx706_fan.conf >/dev/null
echo "options fx706_fan allow_write=1" | sudo tee /etc/modprobe.d/fx706_fan.conf >/dev/null
sudo modprobe -r fx706_fan 2>/dev/null || true
sudo modprobe fx706_fan

echo "[4/5] Installing daemon & config..."
sudo cp "${ROOT_DIR}/daemon/fx706-fand.py" /usr/local/bin/fx706-fand.py
sudo chmod +x /usr/local/bin/fx706-fand.py
sudo cp "${ROOT_DIR}/config/fx706-fan.json" /etc/fx706-fan.json
sudo cp "${ROOT_DIR}/systemd/fx706-fan.service" /etc/systemd/system/fx706-fan.service

echo "[5/5] Enabling systemd service..."
sudo systemctl daemon-reload
sudo systemctl enable --now fx706-fan.service
systemctl status fx706-fan.service --no-pager -l || true
