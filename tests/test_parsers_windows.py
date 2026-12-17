"""Pruebas unitarias para parsers puros de salidas de Windows."""

from __future__ import annotations

from komodo.adapters.windows import parse_windows_resources, parse_windows_system_info
from tools.dev_lab.fixtures import (
    WINDOWS_RESOURCES_JSON,
    WINDOWS_SYSTEM_INFO_JSON,
)


def test_parse_windows_system_info() -> None:
    info = parse_windows_system_info(WINDOWS_SYSTEM_INFO_JSON)

    assert info.hostname == "bossgame"
    assert "Windows 11" in info.os_name
    assert "22631" in info.os_version
    assert "64" in info.architecture
    assert "Intel" in info.cpu_model
    assert info.cpu_cores == 12
    assert info.installed_ram_gib is not None
    assert 15.0 <= info.installed_ram_gib <= 17.0


def test_parse_windows_system_info_with_surrounding_noise() -> None:
    # Simular salida con mensajes de bienvenida o aviso previo al JSON
    noisy = f"Bienvenido al servidor\r\n{WINDOWS_SYSTEM_INFO_JSON}\r\nSesion terminada."
    info = parse_windows_system_info(noisy)

    assert info.hostname == "bossgame"
    assert "Windows 11" in info.os_name


def test_parse_windows_resources() -> None:
    res = parse_windows_resources(WINDOWS_RESOURCES_JSON)

    assert res.cpu_percent == 14.5
    assert res.ram_total_b == 16643136 * 1024
    assert res.ram_available_b == 9824512 * 1024
    assert res.ram_used_b is not None
    assert len(res.disks) == 1
    assert res.disks[0].mount_point == "C:"
