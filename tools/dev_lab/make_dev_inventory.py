"""Generador de inventario de pruebas apuntando a 127.0.0.1 (dev_lab)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def create_dev_inventory(output_dir: Path) -> Path:
    """Crea un inventory.json con los 4 destinos en 127.0.0.1:2201-2204."""
    output_dir.mkdir(parents=True, exist_ok=True)
    inv_file = output_dir / "inventory.json"

    data = {
        "schema_version": 2,
        "devices": [
            {
                "id": "bossgame",
                "name": "bossgame",
                "ip": "127.0.0.1",
                "port": 2201,
                "os_kind": "windows",
                "protocol": "ssh",   # el laboratorio simulado imita Windows sobre SSH; el real usa PSRP
                "suggested_user": "adminlab",
                "description": "Mini PC BOSGAME con Windows (Entorno Local de Pruebas)",
                "is_seed": True,
            },
            {
                "id": "raspi01",
                "name": "raspi01",
                "ip": "127.0.0.1",
                "port": 2202,
                "os_kind": "linux",
                "suggested_user": "adminlab",
                "description": "Raspberry Pi 5 (Linux ARM64) - Monitoreo y archivos (Local)",
                "is_seed": True,
            },
            {
                "id": "raspi02",
                "name": "raspi02",
                "ip": "127.0.0.1",
                "port": 2203,
                "os_kind": "linux",
                "suggested_user": "adminlab",
                "description": "Raspberry Pi 5 (Linux ARM64) - Administración múltiple (Local)",
                "is_seed": True,
            },
            {
                "id": "raspi03",
                "name": "raspi03",
                "ip": "127.0.0.1",
                "port": 2204,
                "os_kind": "linux",
                "suggested_user": "adminlab",
                "description": "Raspberry Pi 5 (Linux ARM64) - Práctica (Local)",
                "is_seed": True,
            },
        ],
    }

    with open(inv_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Inventario de pruebas generado con éxito en: {inv_file}")
    return inv_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Genera inventario para dev_lab")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".dev_data"),
        help="Directorio donde se creará inventory.json",
    )
    args = parser.parse_args()
    create_dev_inventory(args.output_dir)


if __name__ == "__main__":
    main()
