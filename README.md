# Venom RX Digital Nexus Linux Display Viewer for Linux

## Description

`venomrx-digital` is a lightweight Linux bridge that reads CPU temperature, system usage, and fan RPM, then sends the data to a compatible Venom RX Digital Nexus / HT DIGITAL USB display. It uses Python 3's standard library and `lm-sensors`, and automatically finds the supported HID device.

Linux telemetry support for the **Venom RX Digital Nexus** / **HT DIGITAL** USB display. The project reads CPU temperature, CPU and memory utilization, and CPU fan speed, then sends the telemetry to a compatible HID device.

Search terms: **Venom RX Digital Nexus**, **HT DIGITAL**, `5131:2007`, `0x5131:0x2007`, and **FBB**. The primary device is USB VID/PID `0x5131:0x2007`; PID variants `0x2009` and `0x200A` are also detected and granted access by the included udev rule.

## Features

- Automatic discovery of supported `/dev/hidrawX` devices through sysfs.
- AMD temperature detection through `k10temp`, `zenpower`, or `zenergy` by default.
- Optional sensor chip selection for Intel and other systems, for example `--temp-chip coretemp`.
- CPU fan selection with `fan2` as the default and automatic fallback to the first fan reporting a non-zero RPM.
- 64-byte HID wire payload, implemented with Python 3 standard library modules only.
- Optional `--dry-run` mode for inspecting the payload without writing to a display.

## Requirements

- Linux with Python 3.
- `lm-sensors` installed and configured. The `sensors` command must be available to the service.
- A compatible Venom RX / HT DIGITAL USB display.
- `sudo` access for installation.

Install and configure `lm-sensors` using your distribution's package manager, then run `sudo sensors-detect` when appropriate. Confirm that `sensors` reports the CPU temperature and fan readings before starting the service.

## Install

From the repository directory, run:

```sh
sudo ./install.sh
```

The installer copies `ht_digital_temp.py` to `/usr/local/bin/`, installs the udev rule and systemd unit, reloads udev and systemd, then enables and starts the service. The service auto-detects the supported HID device; it does not rely on a fixed `hidraw` number.

## Manual installation

```sh
sudo install -D -m 0755 ht_digital_temp.py /usr/local/bin/ht_digital_temp.py
sudo install -D -m 0644 99-ht-digital.rules /etc/udev/rules.d/99-ht-digital.rules
sudo install -D -m 0644 venomrx-digital.service /etc/systemd/system/venomrx-digital.service
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
sudo systemctl daemon-reload
sudo systemctl enable --now venomrx-digital.service
```

Reconnect the display if it was already plugged in and is not detected after the udev rules reload.

## Sensor selection

The default temperature reader looks for AMD `k10temp`, `zenpower`, or `zenergy` data, preferring labels such as `Tctl` and `Tdie`. For an Intel system, select the `coretemp` chip:

```sh
sudo /usr/local/bin/ht_digital_temp.py --temp-chip coretemp
```

You can identify the chip names shown by lm-sensors with:

```sh
sensors
```

The default preferred fan label is `fan2`, which commonly maps to `CPU_FAN` on ASUS boards. To see the labels and readings on your system, run:

```sh
sensors | grep -i fan
```

Select another label, such as `cpu_fan`, or ask the script to use the first `fanN` reading above 0 RPM:

```sh
sudo /usr/local/bin/ht_digital_temp.py --fan-label cpu_fan
sudo /usr/local/bin/ht_digital_temp.py --fan-label auto
```

When the selected label is missing or reports 0 RPM, the script falls back to the first `fanN` entry with a non-zero reading. Fan RPM is sent as an integer value split across the protocol's two fan bytes; for example, `979 RPM` is encoded as `9` and `79`, not as a percentage.

## Device selection

If the display is not auto-detected, inspect available HID devices and pass the matching path explicitly:

```sh
ls -l /dev/hidraw*
sudo /usr/local/bin/ht_digital_temp.py --device /dev/hidrawX
```

The script scans `/sys/class/hidraw/hidraw*/device/uevent` for VID `5131` and PID `2007`, `2009`, or `200A` when `--device` is omitted.

## Run manually

```sh
sudo /usr/local/bin/ht_digital_temp.py
sudo /usr/local/bin/ht_digital_temp.py --temp-chip coretemp --fan-label fan1
sudo /usr/local/bin/ht_digital_temp.py --dry-run --once
```

Use `--help` to see options for device path, intervals, Fahrenheit output, display mode, and report ID behavior.

## Service management

```sh
sudo systemctl status venomrx-digital.service
sudo systemctl restart venomrx-digital.service
sudo systemctl stop venomrx-digital.service
```

To follow service logs:

```sh
sudo journalctl -u venomrx-digital.service -f
```

## HID protocol notes

The USB wire payload is 64 bytes. The payload header begins with `00 01 02`. In the Windows `node-hid` implementation, byte `0x01` is treated as the Report ID and stripped by `node-hid`, leaving `00 01 02` at the start of the payload on the USB wire.

On Linux, an unnumbered `hidraw` report write can have its first zero byte stripped by the kernel. The script therefore prefixes the 64-byte payload with `0x00` by default, writing 65 bytes to `hidraw` so that the intended 64-byte wire payload beginning `00 01 02` reaches the display. `--no-report-id` disables this prefix for devices or setups that require a raw 64-byte write.

The implementation follows the 64-byte layout observed from the Windows device protocol and captured USB traffic. Product IDs `0x2009` and `0x200A` are supported by device discovery; display-specific fields may vary between hardware revisions.

## License

This project is distributed under the MIT License. See [LICENSE](LICENSE).
