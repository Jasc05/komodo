"""Gestión centralizada de rutas de archivos y directorios de KOMODO.

Compatible con ejecución en desarrollo y ejecutable empaquetado por PyInstaller
tanto en Windows como en Linux.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QStandardPaths

# Carpeta de datos personalizada opcional (usada con --data-dir)
_custom_data_dir: Path | None = None


def set_custom_data_dir(path: str | Path | None) -> None:
    """Configura una ruta personalizada para los datos de la aplicación."""
    global _custom_data_dir
    _custom_data_dir = Path(path).resolve() if path else None


def get_custom_data_dir() -> Path | None:
    """Devuelve la ruta personalizada configurada, si existe."""
    return _custom_data_dir


def is_dev_environment() -> bool:
    """Determina si la app corre con datos alternativos de pruebas."""
    return _custom_data_dir is not None


def resource_path(relative_path: str) -> Path:
    """Obtiene la ruta absoluta a un recurso, compatible con PyInstaller.

    En ejecución normal busca relativo al paquete komodo; con PyInstaller busca en
    sys._MEIPASS.
    """
    if hasattr(sys, "_MEIPASS"):
        base_path = Path(sys._MEIPASS)
        candidate = base_path / "komodo" / relative_path
        if candidate.exists():
            return candidate
        return base_path / relative_path

    # Modo desarrollo
    base_path = Path(__file__).resolve().parent.parent
    return base_path / relative_path


def get_app_data_dir() -> Path:
    """Devuelve la carpeta de datos de usuario de KOMODO.

    Windows: %APPDATA%/Komodo
    Linux: ~/.local/share/Komodo
    O la ruta pasada con --data-dir si está configurada.
    """
    if _custom_data_dir is not None:
        _custom_data_dir.mkdir(parents=True, exist_ok=True)
        return _custom_data_dir

    # Nombre de aplicación estándar para Qt
    if not QCoreApplication.applicationName():
        QCoreApplication.setApplicationName("Komodo")
    if not QCoreApplication.organizationName():
        QCoreApplication.setOrganizationName("")

    app_data = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    data_dir = Path(app_data)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_logs_dir() -> Path:
    """Carpeta donde se guardan los archivos de log."""
    logs_dir = get_app_data_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def get_inventory_file() -> Path:
    """Ruta del archivo inventory.json."""
    return get_app_data_dir() / "inventory.json"


def get_settings_file() -> Path:
    """Ruta del archivo settings.json."""
    return get_app_data_dir() / "settings.json"


def get_known_hosts_file() -> Path:
    """Ruta del archivo known_hosts gestionado por KOMODO."""
    return get_app_data_dir() / "known_hosts"


def get_history_file() -> Path:
    """Ruta del archivo local history.jsonl con registros de operaciones."""
    return get_app_data_dir() / "history.jsonl"


def get_history_pending_file() -> Path:
    """Ruta de history_pending.json: operaciones aún no escritas en el historial remoto de su equipo (acción 29)."""
    return get_app_data_dir() / "history_pending.json"


def get_reports_dir() -> Path:
    """Carpeta local donde se guardan los informes de evaluación (acción 30)."""
    folder = get_app_data_dir() / "informes"
    folder.mkdir(parents=True, exist_ok=True)
    return folder

