#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run this installer with sudo: sudo ./install.sh" >&2
    exit 1
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
install -D -m 0755 "${SCRIPT_DIR}/ht_digital_temp.py" /usr/local/bin/ht_digital_temp.py
install -D -m 0644 "${SCRIPT_DIR}/99-ht-digital.rules" /etc/udev/rules.d/99-ht-digital.rules
install -D -m 0644 "${SCRIPT_DIR}/venomrx-digital.service" /etc/systemd/system/venomrx-digital.service

udevadm control --reload-rules
udevadm trigger --subsystem-match=hidraw
systemctl daemon-reload
systemctl enable --now venomrx-digital.service

echo "Venom RX Digital Nexus service installed and enabled."
echo "Check it with: sudo systemctl status venomrx-digital.service"
