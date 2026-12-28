#!/usr/bin/env python3
import glob
import json
import os
import signal
import subprocess
import sys
import time

CFG_PATH = "/etc/fx706-fan.json"
STATUS_PATH = "/run/fx706-fan-status.json"
DGPU_PM_PATH = "/sys/bus/pci/devices/0000:01:00.0/power/runtime_status"

running = True
reload_cfg = False


def on_stop(signum, frame):
    global running
    running = False


def on_hup(signum, frame):
    global reload_cfg
    reload_cfg = True


signal.signal(signal.SIGTERM, on_stop)
signal.signal(signal.SIGINT, on_stop)
signal.signal(signal.SIGHUP, on_hup)


def find_hwmon(target):
    for d in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            with open(os.path.join(d, "name")) as f:
                if f.read().strip() == target:
                    return d
        except OSError:
            pass
    return None


def read_text(path):
    with open(path) as f:
        return f.read().strip()


def write_text(path, val):
    with open(path, "w") as f:
        f.write(str(val))


def read_cpu_temp(coretemp_dir):
    if coretemp_dir:
        try:
            return int(read_text(os.path.join(coretemp_dir, "temp1_input"))) / 1000.0
        except (OSError, ValueError):
            pass
    temps = []
    for p in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            temps.append(int(read_text(p)) / 1000.0)
        except (OSError, ValueError):
            pass
    return max(temps) if temps else 60.0


def read_gpu_temp():
    if os.path.exists(DGPU_PM_PATH):
        try:
            if read_text(DGPU_PM_PATH) == "suspended":
                return 0.0, False
        except OSError:
            pass
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            timeout=1.5,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return float(out.splitlines()[0]), True
    except Exception:
        return 0.0, False


def eval_curve(temp, points, was_spinning, hyst):
    pts = sorted(points, key=lambda x: x[0])
    first_on = next((p for p in pts if p[1] > 0), None)
    if first_on is not None:
        on_t, on_pwm = first_on
        if not was_spinning and temp < on_t:
            return 0
        if was_spinning and temp < (on_t - hyst):
            return 0
        if was_spinning and temp < on_t:
            return int(on_pwm)

    if temp <= pts[0][0]:
        return int(pts[0][1])
    if temp >= pts[-1][0]:
        return int(pts[-1][1])

    for i in range(len(pts) - 1):
        t0, p0 = pts[i]
        t1, p1 = pts[i + 1]
        if t0 <= temp <= t1:
            if p0 == 0 and p1 > 0:
                return int(p1) if was_spinning else 0
            ratio = (temp - t0) / float(t1 - t0)
            return int(round(p0 + ratio * (p1 - p0)))
    return int(pts[-1][1])


def load_config():
    with open(CFG_PATH) as f:
        return json.load(f)


def main():
    global reload_cfg
    fx = find_hwmon("fx706_fan")
    if not fx:
        print("fx706_fan hwmon device not found", file=sys.stderr)
        sys.exit(1)
    coretemp = find_hwmon("coretemp")
    cfg = load_config()

    pwm1_en = os.path.join(fx, "pwm1_enable")
    pwm1_p = os.path.join(fx, "pwm1")
    pwm2_p = os.path.join(fx, "pwm2")
    fan1_p = os.path.join(fx, "fan1_input")
    fan2_p = os.path.join(fx, "fan2_input")

    cpu_ema = read_cpu_temp(coretemp)
    gpu_ema = 0.0
    cpu_spinning = False
    gpu_spinning = False

    write_text(pwm1_en, 1)

    try:
        while running:
            if reload_cfg:
                try:
                    cfg = load_config()
                    print("Reloaded config", flush=True)
                except Exception as e:
                    print(f"Config reload error: {e}", file=sys.stderr, flush=True)
                reload_cfg = False

            cpu_raw = read_cpu_temp(coretemp)
            gpu_raw, gpu_active = read_gpu_temp()

            cpu_ema = 0.65 * cpu_raw + 0.35 * cpu_ema
            gpu_ema = (0.65 * gpu_raw + 0.35 * gpu_ema) if gpu_active else 0.0

            hyst = float(cfg.get("hysteresis_c", 4.0))
            kick = int(cfg.get("kickstart_pwm", 65))

            cpu_pwm = eval_curve(cpu_ema, cfg["cpu_curve"], cpu_spinning, hyst)
            gpu_pwm = eval_curve(gpu_ema, cfg["gpu_curve"], gpu_spinning, hyst) if gpu_active else 0

            if cpu_ema >= float(cfg.get("shared_heatpipe_cpu_c", 80)):
                gpu_pwm = max(gpu_pwm, int(cfg.get("shared_heatpipe_min_gpu_pwm", 70)))

            emergency = (
                cpu_raw >= float(cfg.get("emergency_cpu_c", 94))
                or gpu_raw >= float(cfg.get("emergency_gpu_c", 86))
            )
            if emergency:
                cpu_pwm = 255
                gpu_pwm = 255

            send_cpu = max(cpu_pwm, kick) if (not cpu_spinning and 0 < cpu_pwm < kick) else cpu_pwm
            send_gpu = max(gpu_pwm, kick) if (not gpu_spinning and 0 < gpu_pwm < kick) else gpu_pwm

            send_cpu = max(0, min(255, send_cpu))
            send_gpu = max(0, min(255, send_gpu))

            try:
                if read_text(pwm1_en) != "1":
                    write_text(pwm1_en, 1)
                write_text(pwm1_p, send_cpu)
                write_text(pwm2_p, send_gpu)
            except PermissionError:
                write_text(pwm1_en, 1)
                write_text(pwm1_p, send_cpu)
                write_text(pwm2_p, send_gpu)

            cpu_spinning = cpu_pwm > 0
            gpu_spinning = gpu_pwm > 0

            try:
                rpm1 = int(read_text(fan1_p))
                rpm2 = int(read_text(fan2_p))
            except Exception:
                rpm1, rpm2 = -1, -1

            try:
                tmp = STATUS_PATH + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(
                        {
                            "cpu_temp": round(cpu_raw, 1),
                            "gpu_temp": round(gpu_raw, 1) if gpu_active else None,
                            "gpu_awake": gpu_active,
                            "cpu_pwm": send_cpu,
                            "gpu_pwm": send_gpu,
                            "cpu_rpm": rpm1,
                            "gpu_rpm": rpm2,
                            "emergency": emergency,
                        },
                        f,
                    )
                os.replace(tmp, STATUS_PATH)
            except OSError:
                pass

            time.sleep(float(cfg.get("poll_interval_sec", 2.0)))
    finally:
        try:
            write_text(pwm1_en, 2)
        except OSError:
            pass


if __name__ == "__main__":
    main()
