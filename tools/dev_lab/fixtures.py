"""Fixtures realistas de hardware y sistema para los servidores de pruebas."""

from __future__ import annotations

import json

# --- Fixtures de Raspberry Pi 5 (Linux ARM64 - Bookworm) ---

LINUX_OS_RELEASE = """PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"
NAME="Debian GNU/Linux"
VERSION_ID="12"
VERSION="12 (bookworm)"
VERSION_CODENAME=bookworm
ID=debian
HOME_URL="https://www.debian.org/"
SUPPORT_URL="https://www.debian.org/support"
BUG_REPORT_URL="https://bugs.debian.org/"
"""

LINUX_LSCPU = """Architecture:           aarch64
  CPU op-mode(s):        32-bit, 64-bit
  Byte Order:            Little Endian
CPU(s):                  4
  On-line CPU(s) list:   0-3
Vendor ID:               ARM
  Model name:            Cortex-A76
    Model:               1
    Thread(s) per core:  1
    Core(s) per cluster: 4
    Socket(s):           -
    Cluster(s):          1
    Stepping:            r4p1
    CPU(s) scaling MHz:  60%
    CPU max MHz:         2400.0000
    CPU min MHz:         1500.0000
"""

LINUX_MEMINFO = """MemTotal:        8237952 kB
MemFree:         4823104 kB
MemAvailable:    6148300 kB
Buffers:          182400 kB
Cached:          1342120 kB
SwapCached:            0 kB
"""

LINUX_BOARD_MODEL = "Raspberry Pi 5 Model B Rev 1.0\n"

# --- Fixtures de BOSGAME (Windows 11 Pro) ---

WINDOWS_SYSTEM_INFO_JSON = json.dumps({
    "hostname": "bossgame",
    "os": "Microsoft Windows 11 Pro",
    "version": "10.0.22631",
    "build": "22631",
    "arch": "64-bit",
    "arch_raw": "AMD64",
    "cpu": "12th Gen Intel(R) Core(TM) i5-1240P",
    "cores": 12,
    "threads": 16,
    "ram_bytes": 17042571264,  # ~16 GiB
})

WINDOWS_RESOURCES_JSON = json.dumps({
    "cpu": 14.5,
    "ram_total_kb": 16643136,
    "ram_free_kb": 9824512,
    "disk": "C:",
    "disk_size": 511000000000,
    "disk_free": 328000000000,
})
