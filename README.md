# ASUS TUF F17 (FX706HF) Linux Custom Fan Controller

Custom Linux kernel module (`fx706_fan`) and userspace fan-curve daemon (`fx706-fand`) for the **ASUS TUF Gaming F17 FX706HF (RTX 2050)** running Ubuntu 26.04 (Linux 7.0+) with **Secure Boot enabled**.

Stock `asus-nb-wmi` / `asus-armoury` on this laptop exposes RPMs and platform profiles (`quiet`, `balanced`, `performance`), but does **not** expose manual PWM or custom fan curves. This project adds hardware-backed `hwmon` fan control via the laptop's EC port interface while keeping Secure Boot (`lockdown: integrity`) active.

## How It Works (Reverse-Engineered EC Protocol)

Static read-only inspection of `AsusWinIO64.dll` and `AsusSAIO.sys` (from the Windows driver store) showed that x86_64 FX706HF uses the EC command path (`IOCTL 0x80102070` in Windows) backed by I/O ports **`0x25C` (Data)** and **`0x25D` (Command/Status)**—separate from ACPI EC `0x62/0x66`.

### Handshake
1. Drain OBF (`inb(0x25D) & 0x01`) by reading `0x25C` (100 µs polling).
2. Wait for IBF clear (`inb(0x25D) & 0x02 == 0`), write preamble `0xFF` to `0x25D`.
3. Wait for IBF clear, write command (`0xBB` or `0xDD`) to `0x25D`.
4. For each payload byte: wait for IBF clear, write byte to `0x25C`.
5. Wait for IBF clear; for reads, wait for OBF set (`0x25D & 0x01`) and read 1 byte from `0x25C`.

### Command Table

| Operation | Cmd (`0x25D`) | Payload (`0x25C`) | Dir | Meaning |
| :--- | :--- | :--- | :--- | :--- |
| EC Ready Probe | `0xBB` | `[0x50]` | Read | Non-zero (`0x05`) = ready |
| Fan Count | `0xDD` | `[0x02, 0x30, 0x00]` | Read | `2` fans on FX706HF |
| Fan RPM High/Low | `0xDD` | `[0x02, 0x34, 0x00]` / `[0x02, 0x33, 0x00]` | Read | `RPM = (Hi << 8) \| Lo` |
| Select Fan | `0xDD` | `[0x82, 0x32, idx]` | Write | `0` = CPU, `1` = GPU |
| Manual / Auto Mode | `0xDD` | `[0x82, 0x31, mode]` | Write | `1` = Manual, `0` = BIOS Auto |
| Set PWM Duty | `0xDD` | `[0x82, 0x35, duty]` | Write | `0x00`–`0xFF` (`0`–`255`) |

## Project Layout

```text
├── kernel/
│   ├── fx706_fan.c        # hwmon kernel module + watchdog + PM/reboot hooks
│   ├── Makefile           # Out-of-tree kbuild Makefile
│   └── dkms.conf          # DKMS auto-build/install config
├── daemon/
│   └── fx706-fand.py      # 9-point CPU/GPU fan curve daemon
├── config/
│   └── fx706-fan.json     # Curves, hysteresis, kickstart, failsafes
├── systemd/
│   └── fx706-fan.service  # Systemd service unit
└── scripts/
    ├── install.sh         # End-to-end MOK + DKMS + daemon installer
    └── sign-manual.sh     # Manual sign-file helper for .ko artifacts

Build, MOK Sign, and Execution Guide
​1. Generate & Enroll MOK Key (Secure Boot)
sudo apt update && sudo apt install -y build-essential dkms openssl linux-headers-$(uname -r)
sudo mkdir -p /var/lib/shim-signed/mok
sudo openssl req -new -x509 -newkey rsa:2048 \
    -keyout /var/lib/shim-signed/mok/MOK.priv \
    -outform DER -out /var/lib/shim-signed/mok/MOK.der \
    -nodes -days 3650 -subj "/CN=FX706HF Local Fan Module/"
sudo chmod 600 /var/lib/shim-signed/mok/MOK.priv
sudo mokutil --import /var/lib/shim-signed/mok/MOK.der

Reboot and on the blue Perform MOK management screen choose Enroll MOK -> Continue -> Yes, enter the password you set, and reboot. Verify with mokutil --list-enrolled | grep "FX706HF".
​2. Build & Sign Manually (Optional Test)
cd kernel
make
../scripts/sign-manual.sh ./fx706_fan.ko
sudo insmod ./fx706_fan.ko allow_write=0   # Read-only probe first
sudo dmesg | grep fx706_fan | tail -n 5
sudo rmmod fx706_fan

3. Install Permanently via DKMS + Systemd
./scripts/install.sh

This installs fx706-fan/1.0 into DKMS (so future kernel updates rebuild it), sets allow_write=1 via /etc/modprobe.d/fx706_fan.conf, installs /usr/local/bin/fx706-fand.py and /etc/fx706-fan.json, and starts fx706-fan.service.
​4. Execution & Daily Operations
​Live telemetry: watch -n 2 cat /run/fx706-fan-status.json
​Edit curve & hot-reload: sudo nano /etc/fx706-fan.json && sudo systemctl reload fx706-fan
​Instant stock BIOS auto fallback: sudo systemctl stop fx706-fan
​Service logs: journalctl -u fx706-fan.service -f
​Safety Mechanisms
​Default read-only module param: allow_write=0 blocks PWM writes until explicitly enabled.
​15s kernel watchdog: Reverts to BIOS auto if manual updates stop.
​Suspend/hibernate/shutdown hooks: Restores BIOS auto before sleep/reboot; daemon re-engages manual mode on wake.
​D3cold-aware GPU polling: Skips nvidia-smi when 0000:01:00.0/power/runtime_status is suspended.
​Thermal failsafe: Forces 255 PWM if CPU >= 94°C or GPU >= 86°C.
​Uninstall
sudo systemctl disable --now fx706-fan.service
sudo rm -f /etc/systemd/system/fx706-fan.service /usr/local/bin/fx706-fand.py /etc/fx706-fan.json
sudo rm -f /etc/modules-load.d/fx706_fan.conf /etc/modprobe.d/fx706_fan.conf
sudo modprobe -r fx706_fan 2>/dev/null || true
sudo dkms remove -m fx706-fan -v 1.0 --all 2>/dev/null || true
sudo rm -rf /usr/src/fx706-fan-1.0

