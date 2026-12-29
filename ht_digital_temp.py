#!/usr/bin/env python3
"""
Send CPU telemetry from lm-sensors to a Venom RX HT DIGITAL USB HID display.

Protocol reverse-engineered from main/util/device_hid.js.
"""

import argparse
import datetime
import glob
import json
import math
import os
import re
import subprocess
import sys
import time
from typing import Optional

DEFAULT_SEND_INTERVAL = 0.2      # 200 ms (from device_hid.js startSendData)
DEFAULT_SENSOR_INTERVAL = 1.0    # 1000 ms (from system.js SystemClass.timeout)
PACKET_SIZE = 64
SUPPORTED_HID_IDS = ("00005131:00002007", "00005131:00002009", "00005131:0000200A")


def clamp_byte(value: float) -> int:
    """Floor and clamp a numeric value into unsigned byte range 0..255."""
    return max(0, min(255, int(math.floor(value))))


def split_temp(temp_c: float) -> tuple[int, int]:
    """Split temperature into integer part and 2-digit fractional part (0..99)."""
    temp_c = max(0.0, min(999.0, float(temp_c)))
    whole = math.floor(temp_c)
    frac = math.floor((temp_c - whole) * 100)
    return clamp_byte(whole), clamp_byte(frac)


def detect_hidraw_device() -> Optional[str]:
    """Find a supported HT DIGITAL HID device through its sysfs uevent."""
    paths = glob.glob("/sys/class/hidraw/hidraw*/device/uevent")
    paths.sort(key=lambda path: int(re.search(r"hidraw(\d+)", path).group(1)))
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as uevent:
                contents = uevent.read().upper()
        except OSError:
            continue
        if any(hid_id in contents for hid_id in SUPPORTED_HID_IDS):
            match = re.search(r"/hidraw(\d+)/device/uevent$", path)
            if match:
                return f"/dev/hidraw{match.group(1)}"
    return None


def read_cpu_temp_celsius(temp_chip: Optional[str] = None) -> float:
    """Read CPU temperature from lm-sensors, optionally selecting a chip name."""
    try:
        proc = subprocess.run(
            ["sensors", "-j"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        data = json.loads(proc.stdout)
        return _extract_temp_from_json(data, temp_chip)
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        # Fallback to plain-text `sensors` output
        proc = subprocess.run(
            ["sensors"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        temp = _extract_temp_from_text(proc.stdout, temp_chip)
        if temp is not None:
            return temp
        raise RuntimeError(
            f"Tidak dapat menemukan pembacaan suhu CPU dari lm-sensors"
            f"{f' untuk chip {temp_chip}' if temp_chip else ''}."
        )


def read_cpu_fan_rpm(fan_label: str = "fan2") -> int:
    """Read a preferred fan label, then fall back to the first fan above 0 RPM."""
    try:
        proc = subprocess.run(
            ["sensors"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        if fan_label and fan_label.lower() != "auto":
            match = re.search(
                rf"(?im)^\s*{re.escape(fan_label)}\s*:\s*(\d+)\s*RPM\b",
                proc.stdout,
            )
            if match and int(match.group(1)) > 0:
                return int(match.group(1))
        for match in re.finditer(r"(?im)^\s*fan\d+\s*:\s*(\d+)\s*RPM\b", proc.stdout):
            if int(match.group(1)) > 0:
                return int(match.group(1))
    except (subprocess.SubprocessError, FileNotFoundError):
        pass
    return 0


def _extract_temp_from_json(data: dict, temp_chip: Optional[str] = None) -> float:
    """Extract a temperature from the requested chip or AMD defaults."""
    preferred_drivers = ("k10temp", "zenpower", "zenergy")
    preferred_labels = ("Tctl", "Tdie", "Tccd1", "Package id 0", "Core 0")

    if temp_chip:
        for chip_name, chip_data in data.items():
            if chip_name.lower().startswith(temp_chip.lower()) and isinstance(chip_data, dict):
                temp = _pick_temp_from_chip(chip_data, preferred_labels)
                if temp is not None:
                    return temp
        raise RuntimeError(f"Sensor chip '{temp_chip}' tidak ditemukan di output `sensors -j`.")

    # 1) Search preferred AMD drivers first
    for driver_prefix in preferred_drivers:
        for chip_name, chip_data in data.items():
            if not chip_name.lower().startswith(driver_prefix):
                continue
            if not isinstance(chip_data, dict):
                continue
            temp = _pick_temp_from_chip(chip_data, preferred_labels)
            if temp is not None:
                return temp

    # 2) Fallback: any chip that exposes Tctl / Tdie
    for chip_data in data.values():
        if not isinstance(chip_data, dict):
            continue
        temp = _pick_temp_from_chip(chip_data, ("Tctl", "Tdie"))
        if temp is not None:
            return temp

    raise RuntimeError("Sensor suhu AMD k10temp/zenpower (Tctl/Tdie) tidak ditemukan.")


def _extract_temp_from_text(output: str, temp_chip: Optional[str] = None) -> Optional[float]:
    if temp_chip:
        lines = output.splitlines()
        selected = []
        in_chip = False
        for line in lines:
            if line and not line[0].isspace() and ":" not in line:
                in_chip = line.strip().lower().startswith(temp_chip.lower())
            if in_chip:
                selected.append(line)
        output = "\n".join(selected)
        patterns = (
            r"(?:Tctl|Tdie|Tccd\d*|Package id \d+|Core \d+)\s*:\s*\+?([0-9]+(?:\.[0-9]+)?)\s*°?C",
            r"temp\d+_input\s*:\s*\+?([0-9]+(?:\.[0-9]+)?)\s*°?C",
        )
    else:
        patterns = (
            r"(?:Tctl|Tdie)\s*:\s*\+?([0-9]+(?:\.[0-9]+)?)\s*°?C",
            r"Tccd1\s*:\s*\+?([0-9]+(?:\.[0-9]+)?)\s*°?C",
        )
    for pattern in patterns:
        match = re.search(pattern, output, re.IGNORECASE)
        if match:
            return float(match.group(1))
    return None


def _pick_temp_from_chip(chip_data: dict, preferred_labels: tuple[str, ...]) -> Optional[float]:
    for label in preferred_labels:
        entry = chip_data.get(label)
        if isinstance(entry, dict):
            for key, val in entry.items():
                if key.endswith("_input") and isinstance(val, (int, float)):
                    return float(val)

    # Generic fallback: first temp*_input inside this chip
    for entry in chip_data.values():
        if isinstance(entry, dict):
            for key, val in entry.items():
                if re.fullmatch(r"temp\d+_input", key) and isinstance(val, (int, float)):
                    return float(val)
    return None


def read_cpu_utilization() -> int:
    """Optional pure-stdlib CPU usage helper via /proc/stat (delta between calls)."""
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            parts = f.readline().split()[1:]
        values = [int(x) for x in parts]
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)
    except OSError:
        return 0

    prev = getattr(read_cpu_utilization, "_prev", None)
    read_cpu_utilization._prev = (total, idle)
    if prev is None:
        return 0

    dt = total - prev[0]
    di = idle - prev[1]
    if dt <= 0:
        return 0
    return clamp_byte(100.0 * (dt - di) / dt)


def read_mem_utilization() -> int:
    """Optional pure-stdlib RAM usage helper via /proc/meminfo."""
    try:
        meminfo = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                key, val = line.split(":", 1)
                meminfo[key] = int(val.strip().split()[0])
        total = meminfo.get("MemTotal", 0)
        available = meminfo.get("MemAvailable", 0)
        if total <= 0:
            return 0
        return clamp_byte(100.0 * (total - available) / total)
    except (OSError, ValueError):
        return 0


def build_packet(
    cpu_temp_c: float,
    cpu_usage: int = 0,
    mem_usage: int = 0,
    fan_rpm: int = 0,
    fahrenheit: bool = False,
    display_mode: int = 0,
) -> bytes:
    """
    Build the 64-byte USB wire HID payload verified against Wireshark Frame 54
    (Endpoint 0x02 OUT, URB_INTERRUPT, Packet Data Length: 64).

    In Windows, node-hid strips byte 0 (0x01) as the Report ID, so the device
    receives 00 01 02 ... on the wire (all indices shifted left by 1 vs JS).

    Wire byte layout (64 bytes):
      [0..2]   Header: 0, 1, 2
      [3]      cpu_TempStart (integer part)
      [4]      cpu_TempEnd (fractional part * 100)
      [5]      tempInt (0 = Celsius, 1 = Fahrenheit)
      [6]      cpu_UnitInt (CPU usage %)
      [7..8]   cpu_PowerDrawStart, cpu_PowerDrawEnd
      [9..10]  cpu_RefreshRateStart, cpu_RefreshRateEnd (// 100, % 100)
      [11..12] cpu_VidStart, cpu_VidEnd
      [13..14] gpu_TempStart, gpu_TempEnd
      [15]     tempInt
      [16]     gpu_UnitInt (GPU usage %)
      [17..18] gpu_PowerDrawStart, gpu_PowerDrawEnd
      [19..20] gpu_RefreshRateStart, gpu_RefreshRateEnd
      [21..22] fan_RefreshRateStart, fan_RefreshRateEnd
      [23..24] waterPump_RefreshRateStart, waterPump_RefreshRateEnd
      [25]     yearStar (first digit of year, e.g. 2 for 2026)
      [26]     yearEnd (last 2 digits of year, e.g. 26 for 2026)
      [27]     month (1..12)
      [28]     day of month (1..31)
      [29]     hours (0..23)
      [30]     minutes (0..59)
      [31]     seconds (0..59)
      [32]     day of week (JS getDay(): 0 = Sunday .. 6 = Saturday)
      [33]     mem utilization (%)
      [34]     cpu_PowerDrawExtra (// 100)
      [35]     gpu_PowerDrawExtra (// 100)
      [36..39] reserved (0)
      [40]     displayMode (0 = temperature, 1 = power)
      [41]     displayMode (0 = usage, 1 = power)
      [42..63] padding (0)
    """
    display_temp = (cpu_temp_c * 9.0 / 5.0 + 32.0) if fahrenheit else cpu_temp_c
    cpu_temp_start, cpu_temp_end = split_temp(display_temp)
    temp_unit = 1 if fahrenheit else 0

    now = datetime.datetime.now()
    year_str = str(now.year)
    year_star = int(year_str[:1])      # Mirrors JS: _year.slice(0, 1)
    year_end = int(year_str[2:])       # Mirrors JS: _year.slice(2)
    js_day = (now.weekday() + 1) % 7   # Python Mon=0..Sun=6 -> JS Sun=0..Sat=6

    pkt = bytearray(PACKET_SIZE)

    # Header (3 bytes, matching Wireshark Frame 54)
    pkt[0] = 0
    pkt[1] = 1
    pkt[2] = 2

    # CPU telemetry (shifted left by 1 vs device_hid.js)
    pkt[3] = cpu_temp_start
    pkt[4] = cpu_temp_end
    pkt[5] = temp_unit
    pkt[6] = clamp_byte(cpu_usage)

    # GPU temp unit mirrors CPU temp unit in the original JS
    pkt[15] = temp_unit

    # Date & time
    pkt[25] = clamp_byte(year_star)
    pkt[26] = clamp_byte(year_end)
    pkt[27] = clamp_byte(now.month)
    pkt[28] = clamp_byte(now.day)
    pkt[29] = clamp_byte(now.hour)
    pkt[30] = clamp_byte(now.minute)
    pkt[31] = clamp_byte(now.second)
    pkt[32] = clamp_byte(js_day)

    # Memory usage
    pkt[33] = clamp_byte(mem_usage)

    # CPU fan speed: hundreds in byte 21, remainder in byte 22 (e.g. 979 -> 9, 79).
    fan_rpm = max(0, int(fan_rpm))
    pkt[21] = clamp_byte(fan_rpm // 100)
    pkt[22] = clamp_byte(fan_rpm % 100)

    # Display mode (used by PID 0x2009 / 0x200A variants, ignored or 0 on 0x2007)
    pkt[40] = clamp_byte(display_mode)
    pkt[41] = clamp_byte(display_mode)

    return bytes(pkt)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Send CPU telemetry from lm-sensors to a HT DIGITAL HID display."
    )
    parser.add_argument(
        "-d", "--device", default=None,
        help="hidraw device path (auto-detected when omitted)",
    )
    parser.add_argument(
        "--temp-chip", default=None,
        help="lm-sensors chip prefix to read (default: auto-detect AMD k10temp/zenpower)",
    )
    parser.add_argument(
        "--fan-label", default="fan2",
        help="preferred lm-sensors fan label (default: fan2; use auto for first fan above 0 RPM)",
    )
    parser.add_argument(
        "--send-interval", type=float, default=DEFAULT_SEND_INTERVAL,
        help=f"Interval kirim paket ke hidraw dalam detik (default: {DEFAULT_SEND_INTERVAL})",
    )
    parser.add_argument(
        "--sensor-interval", type=float, default=DEFAULT_SENSOR_INTERVAL,
        help=f"Interval baca lm-sensors dalam detik (default: {DEFAULT_SENSOR_INTERVAL})",
    )
    parser.add_argument(
        "--fahrenheit", action="store_true",
        help="Kirim suhu dalam satuan Fahrenheit (default: Celsius)",
    )
    parser.add_argument(
        "--display-mode", type=int, default=0,
        help="Nilai byte 41 & 42 (0 = suhu/utilisasi, 1 = daya)",
    )
    parser.add_argument(
        "--no-report-id", action="store_true",
        help="Kirim 64 byte mentah tanpa prefix Report ID 0x00 (default: prefix 0x00 -> 65 byte agar kernel hidraw tidak memotong byte 0x00 pertama pada payload)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Cetak paket hex tanpa menulis ke perangkat hidraw",
    )
    parser.add_argument(
        "--once", action="store_true",
        help="Kirim satu paket lalu keluar",
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Jangan cetak status ke terminal (berguna untuk systemd)",
    )
    args = parser.parse_args()

    if not args.device and not args.dry_run:
        args.device = detect_hidraw_device()
        if not args.device:
            print(
                "ERROR: No supported HT DIGITAL hidraw device found "
                "(VID 5131, PID 2007/2009/200A). Use --device to set a path manually.",
                file=sys.stderr,
            )
            return 1

    fd: Optional[int] = None
    if not args.dry_run:
        try:
            fd = os.open(args.device, os.O_WRONLY)
        except PermissionError:
            print(
                f"ERROR: Tidak ada izin menulis ke {args.device}. "
                "Jalankan dengan sudo atau tambahkan udev rule untuk VID 5131 / PID 2007.",
                file=sys.stderr,
            )
            return 1
        except OSError as exc:
            print(f"ERROR: Gagal membuka {args.device}: {exc}", file=sys.stderr)
            return 1

    last_sensor_read = 0.0
    cpu_temp_c = 0.0
    cpu_usage = 0
    mem_usage = 0
    fan_rpm = 0

    try:
        while True:
            now = time.monotonic()
            sensor_updated = False
            if now - last_sensor_read >= args.sensor_interval or last_sensor_read == 0.0:
                cpu_temp_c = read_cpu_temp_celsius(args.temp_chip)
                cpu_usage = read_cpu_utilization()
                mem_usage = read_mem_utilization()
                fan_rpm = read_cpu_fan_rpm(args.fan_label)
                last_sensor_read = now
                sensor_updated = True

            payload = build_packet(
                cpu_temp_c=cpu_temp_c,
                cpu_usage=cpu_usage,
                mem_usage=mem_usage,
                fan_rpm=fan_rpm,
                fahrenheit=args.fahrenheit,
                display_mode=args.display_mode,
            )
            # On Linux hidraw with unnumbered reports, the kernel strips byte 0.
            # Prepending 0x00 ensures the exact 64-byte payload (starting with
            # 00 01 02 ...) from Wireshark Frame 54 reaches the USB wire.
            packet = payload if args.no_report_id else (b"\x00" + payload)

            if args.dry_run:
                print(
                    f"CPU={cpu_temp_c:.2f}C usage={cpu_usage}% mem={mem_usage}% fan={fan_rpm}RPM "
                    f"write_len={len(packet)} wire_len={len(payload)} "
                    f"wire_hex={payload.hex(' ')}"
                )
            else:
                written = os.write(fd, packet)
                if written != len(packet):
                    print(
                        f"WARNING: Hanya menulis {written}/{len(packet)} byte ke {args.device}",
                        file=sys.stderr,
                    )
                if sensor_updated and not args.quiet:
                    unit = "F" if args.fahrenheit else "C"
                    shown_temp = (cpu_temp_c * 9.0 / 5.0 + 32.0) if args.fahrenheit else cpu_temp_c
                    print(
                        f"[{datetime.datetime.now().strftime('%H:%M:%S')}] "
                        f"CPU={shown_temp:.2f}{unit} usage={cpu_usage}% mem={mem_usage}% fan={fan_rpm}RPM "
                        f"-> {args.device} ({written}B)",
                        flush=True,
                    )

            if args.once:
                break
            time.sleep(args.send_interval)
    except KeyboardInterrupt:
        print("\nDihentikan oleh pengguna.")
    except OSError as exc:
        print(f"ERROR I/O saat menulis ke {args.device}: {exc}", file=sys.stderr)
        return 1
    finally:
        if fd is not None:
            os.close(fd)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
