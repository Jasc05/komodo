"""Pruebas unitarias para parsers puros de salidas de Linux."""

from __future__ import annotations

from komodo.adapters.linux import parse_linux_resources, parse_linux_system_info
from tools.dev_lab.fixtures import (
    LINUX_BOARD_MODEL,
    LINUX_LSCPU,
    LINUX_MEMINFO,
    LINUX_OS_RELEASE,
)


def test_parse_linux_system_info_complete() -> None:
    raw = (
        f"##HOSTNAME\nraspi01\n"
        f"##OSREL\n{LINUX_OS_RELEASE}\n"
        f"##KERNEL\n6.6.20+rpt-rpi-2712\n"
        f"##ARCH\naarch64\n"
        f"##LSCPU\n{LINUX_LSCPU}\n"
        f"##BOARD\n{LINUX_BOARD_MODEL}\n"
        f"##MEM\n{LINUX_MEMINFO}\n"
    )
    info = parse_linux_system_info(raw)

    assert info.hostname == "raspi01"
    assert "Debian GNU/Linux 12" in info.os_name
    assert "6.6.20" in info.os_version
    assert "ARM64" in info.architecture
    assert info.cpu_model == "Cortex-A76"
    assert info.cpu_cores == 4
    assert "Raspberry Pi 5" in (info.board_model or "")
    assert info.installed_ram_gib is not None
    assert 7.5 <= info.installed_ram_gib <= 8.5


def test_parse_linux_system_info_missing_fields() -> None:
    # Salida con campos ausentes o vacíos: nunca debe devolver None ni lanzar excepción
    raw = "##HOSTNAME\nraspi02\n##ARCH\nx86_64\n"
    info = parse_linux_system_info(raw)

    assert info.hostname == "raspi02"
    assert info.os_name == "No disponible"
    assert info.cpu_model == "No disponible"
    assert "x86_64" in info.architecture


def test_parse_linux_resources() -> None:
    raw = (
        "cpu  1000 0 200 8000 0 0 0 0 0 0\n"
        "cpu  1100 0 220 8100 0 0 0 0 0 0\n"
        f"##MEM\n{LINUX_MEMINFO}\n"
        "##DF\n/dev/root 61928340 12450200 46328140 22% /\n"
    )
    res = parse_linux_resources(raw)

    assert res.cpu_percent is not None
    # delta_total = (1100+220+8100) - (1000+200+8000) = 9420 - 9200 = 220
    # delta_idle = 8100 - 8000 = 100
    # cpu = (1 - 100/220) * 100 ≈ 54.5%
    assert 50.0 <= res.cpu_percent <= 60.0

    assert res.ram_total_b is not None
    assert res.ram_used_b is not None
    assert res.ram_available_b is not None
    assert res.ram_percent is not None

    assert len(res.disks) == 1
    d = res.disks[0]
    assert d.mount_point == "/"
    assert d.total_bytes == 61928340
    assert d.used_bytes == 12450200
