"""Almacenamiento persistente y seguro del inventario de equipos (Acción 3)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from komodo.config.constants import DEFAULT_DEVICES, INVENTORY_SCHEMA_VERSION
from komodo.config.paths import get_inventory_file
from komodo.core.models import Device


class InventoryStore:
    """Gestiona la lectura y escritura atómica de inventory.json."""

    @classmethod
    def get_seed_devices(cls) -> list[Device]:
        """Devuelve los 4 equipos estándar del laboratorio."""
        return [Device.from_dict(d) for d in DEFAULT_DEVICES]

    @classmethod
    def load(cls) -> list[Device]:
        """Carga los equipos guardados o genera la semilla inicial si no existe."""
        path = get_inventory_file()
        bak_path = path.with_suffix(".json.bak")

        if not path.exists():
            if bak_path.exists():
                try:
                    return cls._read_file(bak_path)
                except Exception:
                    pass
            # Primer arranque: sembrar los 4 equipos obligatorios
            seeds = cls.get_seed_devices()
            cls.save(seeds)
            return seeds

        try:
            return cls._migrate(*cls._read_with_version(path))
        except Exception:
            # Archivo corrupto: intentar recuperar .bak o resembrar
            if bak_path.exists():
                try:
                    return cls._read_file(bak_path)
                except Exception:
                    pass
            seeds = cls.get_seed_devices()
            cls.save(seeds)
            return seeds

    @classmethod
    def _read_with_version(cls, path: Path) -> tuple[list[Device], int]:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        devices = [Device.from_dict(item) for item in data.get("devices", [])]
        return devices, int(data.get("schema_version", 1))

    @classmethod
    def _read_file(cls, path: Path) -> list[Device]:
        return cls._migrate(*cls._read_with_version(path))

    @classmethod
    def _migrate(cls, devices: list[Device], version: int) -> list[Device]:
        """Inventarios anteriores a la versión 2 traían los equipos de otra red y por SSH.

        Los 4 equipos semilla se reemplazan por los del manual vigente (192.168.10.x, Windows por PSRP/WinRM);
        los equipos que el estudiante registró por su cuenta se conservan tal cual.
        """
        if version >= INVENTORY_SCHEMA_VERSION:
            return devices
        migrated = cls.get_seed_devices() + [d for d in devices if not d.is_seed]
        try:
            cls.save(migrated)
        except Exception:
            pass
        return migrated

    @classmethod
    def save(cls, devices: list[Device]) -> None:
        """Guarda la lista de equipos de forma atómica y sin credenciales."""
        path = get_inventory_file()
        bak_path = path.with_suffix(".json.bak")
        tmp_path = path.with_suffix(".json.tmp")

        payload = {
            "schema_version": INVENTORY_SCHEMA_VERSION,
            "devices": [d.to_dict() for d in devices],
        }

        # Comprobar seguridad: ninguna clave de contraseña
        content_str = json.dumps(payload, ensure_ascii=False, indent=2)
        lower_content = content_str.lower()
        if "password" in lower_content or "passwd" in lower_content or "secret" in lower_content:
            raise ValueError("Violación de seguridad: se detectó un campo de contraseña en el inventario.")

        if path.exists():
            try:
                shutil.copy2(path, bak_path)
            except Exception:
                pass

        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(content_str)

        os.replace(tmp_path, path)

    @classmethod
    def validate_unique(
        cls,
        devices: list[Device],
        name: str,
        ip: str,
        port: int,
        exclude_id: str | None = None,
    ) -> tuple[bool, str]:
        """Comprueba que no existan duplicados por nombre ni por par (IP, puerto)."""
        name_lower = name.strip().lower()
        ip_clean = ip.strip()

        for d in devices:
            if exclude_id and d.id == exclude_id:
                continue

            if d.name.strip().lower() == name_lower:
                return False, f"Ya existe un equipo registrado con el nombre '{d.name}'."

            if d.ip.strip() == ip_clean and d.port == port:
                return False, f"La combinación {ip_clean}:{port} ya está asignada a '{d.name}'."

        return True, ""
