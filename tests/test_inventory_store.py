"""Pruebas unitarias para el almacenamiento persistente del inventario (Acción 3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Device, OSKind
from komodo.services.inventory_store import InventoryStore


@pytest.fixture
def temp_data_dir(tmp_path: Path) -> Path:
    set_custom_data_dir(tmp_path)
    return tmp_path


def test_seed_devices_generation(temp_data_dir: Path) -> None:
    devices = InventoryStore.load()
    assert len(devices) == 4
    by_name = {d.name: d for d in devices}
    assert set(by_name) == {"BOSGAME-SRV", "raspi01", "raspi02", "raspi03"}

    boss = by_name["BOSGAME-SRV"]
    assert boss.id == "bosgame" and boss.ip == "192.168.10.223"
    assert boss.os_kind == OSKind.WINDOWS and boss.uses_psrp and boss.protocol_label == "PSRP/WinRM"
    assert boss.port == 5985 and boss.smb_port == 445 and boss.service_port == 18080
    assert boss.suggested_user == "BOSGAME-SRV\\Semestral"

    for name, ip in (("raspi01", "192.168.10.224"), ("raspi02", "192.168.10.225"), ("raspi03", "192.168.10.226")):
        raspi = by_name[name]
        assert raspi.os_kind == OSKind.LINUX and raspi.ip == ip and raspi.port == 22
        assert not raspi.uses_psrp and raspi.protocol_label == "SSH"
        assert raspi.service_port == 18080
        assert raspi.suggested_user == "semestral"


def test_old_inventory_is_migrated_keeping_student_devices(temp_data_dir: Path) -> None:
    import json

    old = {
        "schema_version": 1,
        "devices": [
            {"id": "bossgame", "name": "bossgame", "ip": "192.168.0.10", "port": 22, "os_kind": "windows",
             "is_seed": True},
            {"id": "mio", "name": "mio", "ip": "10.0.0.5", "port": 22, "os_kind": "linux"},
        ],
    }
    (temp_data_dir / "inventory.json").write_text(json.dumps(old), encoding="utf-8")
    devices = InventoryStore.load()
    names = [d.name for d in devices]
    assert names[:4] == ["BOSGAME-SRV", "raspi01", "raspi02", "raspi03"] and "mio" in names
    assert "bossgame" not in names
    saved = json.loads((temp_data_dir / "inventory.json").read_text(encoding="utf-8"))
    assert saved["schema_version"] >= 2


def test_legacy_windows_device_protocol_inference() -> None:
    legacy_ssh = Device.from_dict({"id": "w", "name": "w", "ip": "10.0.0.1", "port": 22, "os_kind": "windows"})
    legacy_winrm = Device.from_dict({"id": "x", "name": "x", "ip": "10.0.0.2", "port": 5985, "os_kind": "windows"})
    assert legacy_ssh.protocol_label == "SSH" and not legacy_ssh.uses_psrp
    assert legacy_winrm.uses_psrp
    assert Device.from_dict(legacy_winrm.to_dict()).uses_psrp


def test_atomic_save_and_reload(temp_data_dir: Path) -> None:
    devices = InventoryStore.load()
    new_dev = Device(
        id="servidor_extra",
        name="servidor_extra",
        ip="192.168.0.50",
        port=2222,
        os_kind=OSKind.LINUX,
        description="Equipo de prueba",
    )
    devices.append(new_dev)
    InventoryStore.save(devices)

    reloaded = InventoryStore.load()
    assert len(reloaded) == 5
    assert any(d.id == "servidor_extra" for d in reloaded)


def test_corrupted_json_recovery(temp_data_dir: Path) -> None:
    # 1. Crear inventario válido
    devices = InventoryStore.load()
    InventoryStore.save(devices)

    # 2. Corromper inventory.json
    inv_file = temp_data_dir / "inventory.json"
    with open(inv_file, "w", encoding="utf-8") as f:
        f.write("{ json incompleto y corrupto...")

    # 3. Debe recuperar desde .bak o resembrar sin lanzar excepción
    recovered = InventoryStore.load()
    assert len(recovered) == 4


def test_validate_unique(temp_data_dir: Path) -> None:
    devices = InventoryStore.load()

    # Mismo nombre (diferente mayúscula) -> rechazado
    ok, err = InventoryStore.validate_unique(devices, "BOSGAME-srv", "192.168.10.99", 22)
    assert ok is False
    assert "Ya existe un equipo" in err

    # Misma IP y puerto -> rechazado
    ok, err = InventoryStore.validate_unique(devices, "otro_equipo", "192.168.10.224", 22)
    assert ok is False
    assert "ya está asignada" in err

    # Distinto nombre y combinación -> aceptado
    ok, err = InventoryStore.validate_unique(devices, "equipo_nuevo", "192.168.10.99", 22)
    assert ok is True

    # Al editarse a sí mismo se excluye
    ok, err = InventoryStore.validate_unique(
        devices, "BOSGAME-SRV", "192.168.10.223", 5985, exclude_id="bosgame"
    )
    assert ok is True


def test_no_passwords_in_inventory_file(temp_data_dir: Path) -> None:
    devices = InventoryStore.load()
    InventoryStore.save(devices)

    inv_file = temp_data_dir / "inventory.json"
    content = inv_file.read_text(encoding="utf-8").lower()

    # Requisito de seguridad: ninguna contraseña en JSON
    assert "password" not in content
    assert "passwd" not in content
    assert "secret" not in content
