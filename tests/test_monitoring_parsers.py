"""Acciones 9 a 13: analizadores de salida (Linux y Windows) con textos de ejemplo, sin red."""

from __future__ import annotations

import json

import pytest

from komodo.adapters.linux import (
    LINUX_STORAGE_COMMAND,
    parse_linux_cpu,
    parse_linux_memory,
    parse_linux_network,
    parse_linux_processes,
    parse_linux_storage,
)
from komodo.adapters.windows import (
    MAX_COMMAND_CHARS,
    WINDOWS_MEMORY_SCRIPT,
    WINDOWS_NETWORK_SCRIPT,
    WINDOWS_PROCESS_SCRIPT,
    WINDOWS_STORAGE_SCRIPT,
    parse_windows_cpu,
    parse_windows_memory,
    parse_windows_network,
    parse_windows_processes,
    parse_windows_storage,
    ps_command,
    windows_cpu_script,
)
from komodo.services.monitor_service import clamp_cpu_window
from tools.dev_lab import monitor_fixtures as fx

# ----------------------------------------------------------------------------- CPU / Linux


def test_linux_cpu_from_two_samples() -> None:
    raw = (
        "##T\ncpu  100 0 100 800 0 0 0 0 0 0\ncpu0 50 0 50 400 0 0 0 0 0 0\ncpu1 50 0 50 400 0 0 0 0 0 0\n"
        "##T\ncpu  150 0 150 900 50 0 0 0 0 0\ncpu0 75 0 75 450 25 0 0 0 0 0\ncpu1 75 0 75 450 25 0 0 0 0 0\n"
        "##LOAD\n0.10 0.20 0.30 1/200 99\n"
    )
    reading = parse_linux_cpu(raw, 1)
    # Δ total = 250, Δ ocioso (idle+iowait) = 150 → 40 % ocupado
    assert reading.percent == pytest.approx(40.0)
    assert len(reading.per_core) == 2 and reading.logical_cores == 2
    assert reading.load_avg == (0.10, 0.20, 0.30)


def test_linux_cpu_garbage_gives_none_not_exception() -> None:
    reading = parse_linux_cpu("basura sin formato", 2)
    assert reading.percent is None


def test_linux_cpu_equal_samples_do_not_divide_by_zero() -> None:
    block = "cpu  1 1 1 1 0 0 0 0 0 0\n"
    reading = parse_linux_cpu(f"##T\n{block}##T\n{block}##LOAD\n", 1)
    assert reading.percent is None


# ----------------------------------------------------------------------------- RAM


def test_linux_memory_uses_memavailable() -> None:
    meminfo = (
        "MemTotal:        8000000 kB\nMemFree:          500000 kB\nMemAvailable:    5000000 kB\n"
        "Buffers: 100000 kB\nCached: 2000000 kB\nSwapTotal: 1000000 kB\nSwapFree: 900000 kB\n"
    )
    mem = parse_linux_memory("##MEM\n" + meminfo)
    assert mem.total_b == 8000000 * 1024
    assert mem.available_b == 5000000 * 1024
    assert mem.used_b == (8000000 - 5000000) * 1024
    assert mem.available_is_estimate is False
    assert mem.swap_used_b == 100000 * 1024


def test_linux_memory_without_memavailable_is_labeled_estimate() -> None:
    meminfo = "MemTotal: 1000 kB\nMemFree: 100 kB\nBuffers: 50 kB\nCached: 150 kB\n"
    mem = parse_linux_memory("##MEM\n" + meminfo)
    assert mem.available_is_estimate is True
    assert mem.available_b == 300 * 1024


# ----------------------------------------------------------------------------- Almacenamiento


def test_linux_storage_keeps_mount_points_with_spaces_and_marks_kind() -> None:
    raw = (
        "Filesystem     Type     1-blocks        Used   Available Capacity Mounted on\n"
        "/dev/nvme0n1p2 ext4  500000000000 100000000000 400000000000      20% /\n"
        "/dev/sda1      vfat   16000000000  1000000000 15000000000       7% /mnt/usb datos\n"
        "srv:/export    nfs4    8000000000  2000000000  6000000000      25% /mnt/red\n"
    )
    vols = parse_linux_storage(raw)
    assert [v.mount_point for v in vols] == ["/", "/mnt/red", "/mnt/usb datos"]
    assert {v.mount_point: v.kind for v in vols}["/mnt/red"] == "Red"
    assert vols[0].percent_used == pytest.approx(20.0)  # usado / (usado + disponible), como df


def test_linux_storage_command_excludes_virtual_filesystems() -> None:
    assert "-x tmpfs" in LINUX_STORAGE_COMMAND and "-x devtmpfs" in LINUX_STORAGE_COMMAND


def test_linux_storage_empty_gives_empty_list() -> None:
    assert parse_linux_storage("") == []


# ----------------------------------------------------------------------------- Red


def test_linux_network_skips_loopback_and_reports_missing_fields() -> None:
    raw = fx.linux_network_output("raspi01")
    cfg = parse_linux_network(raw)
    names = [i.name for i in cfg.interfaces]
    assert "lo" not in names
    assert "eth0" in names
    wlan = next(i for i in cfg.interfaces if i.name == "wlan0")
    assert wlan.addresses == []  # sin IP: debe quedar vacío, nunca inventado


# ----------------------------------------------------------------------------- Windows


def _wrap(payload) -> str:
    """Simula la salida real de PowerShell: BOM y saltos de línea alrededor del JSON."""
    return "﻿" + json.dumps(payload) + "\r\n"


def test_windows_cpu_memory_storage_from_fixtures() -> None:
    cpu = parse_windows_cpu(fx.windows_cpu_json("bossgame", 2), 2)
    assert cpu.percent is not None and 0 <= cpu.percent <= 100
    mem = parse_windows_memory(fx.windows_memory_json("bossgame"))
    assert mem.total_b and mem.available_b is not None
    vols = parse_windows_storage(fx.windows_storage_json())
    assert vols and all(v.total_bytes for v in vols)


def test_windows_parsers_tolerate_bom_and_garbage() -> None:
    assert parse_windows_cpu(_wrap({"samples": [10, 20, 30]}), 2).percent == pytest.approx(20.0)
    assert parse_windows_cpu("Error de PowerShell", 2).percent is None
    assert parse_windows_storage("no es json") == []
    assert parse_windows_processes("").items == []


def test_windows_processes_and_network_fixtures() -> None:
    snap = parse_windows_processes(fx.windows_processes_json("bossgame"))
    assert any(p.name == "komodo-prueba.exe" for p in snap.items)
    cfg = parse_windows_network(fx.windows_network_json())
    assert cfg.interfaces
    # Un solo adaptador con IP aparece como objeto (no lista) en PowerShell: debe aceptarse igual
    single = parse_windows_network(_wrap({"Name": "Ethernet", "IPAddress": ["192.168.1.5"], "IPSubnet": ["255.255.255.0"]}))
    assert isinstance(single.interfaces, list)


@pytest.mark.parametrize(
    "script",
    [windows_cpu_script(10), WINDOWS_MEMORY_SCRIPT, WINDOWS_STORAGE_SCRIPT, WINDOWS_PROCESS_SCRIPT, WINDOWS_NETWORK_SCRIPT],
)
def test_windows_scripts_fit_cmd_limit(script: str) -> None:
    assert len(ps_command(script)) < MAX_COMMAND_CHARS


def test_cpu_window_is_clamped_to_safe_integer() -> None:
    assert clamp_cpu_window(0) == 1
    assert clamp_cpu_window(99) == 10
    assert clamp_cpu_window("3; rm -rf /") == 2  # nunca se inserta texto arbitrario en el comando remoto


def test_linux_process_fixture_reports_test_process() -> None:
    snap = parse_linux_processes(fx.linux_processes_output("raspi01"))
    proc = next(p for p in snap.items if p.name == "komodo-prueba")
    assert proc.pid == 4242
    assert proc.cpu_percent is not None and proc.cpu_percent > 0
