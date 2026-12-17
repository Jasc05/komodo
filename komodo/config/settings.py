"""Gestión persistente de ajustes y preferencias en settings.json."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass
from typing import Any

from komodo.config.constants import (
    APP_AUTHOR,
    APP_GROUP,
    DEFAULT_COMMAND_TIMEOUT_S,
    DEFAULT_CONNECT_TIMEOUT_S,
    DEFAULT_CPU_WINDOW_S,
    DEFAULT_LOCAL_BASE,
    DEFAULT_NET_PROBE_INTERVAL_S,
    DEFAULT_PORT_CHECK_TIMEOUT_S,
    DEFAULT_PRACTICE_SERVICES_LINUX,
    DEFAULT_PRACTICE_SERVICES_WINDOWS,
    DEFAULT_RESOURCE_INTERVAL_S,
    REMOTE_BASE_LINUX,
    REMOTE_BASE_WINDOWS,
)
from komodo.config.paths import get_settings_file


@dataclass
class AppSettings:
    """Modelo de preferencias del usuario y tiempos de red."""

    schema_version: int = 1
    theme_mode: str = "auto"
    reduce_animations: bool = False
    net_probe_interval_s: int = DEFAULT_NET_PROBE_INTERVAL_S
    resource_interval_s: int = DEFAULT_RESOURCE_INTERVAL_S
    cpu_window_s: int = DEFAULT_CPU_WINDOW_S
    port_check_timeout_s: int = DEFAULT_PORT_CHECK_TIMEOUT_S
    connect_timeout_s: int = DEFAULT_CONNECT_TIMEOUT_S
    command_timeout_s: int = DEFAULT_COMMAND_TIMEOUT_S
    local_base_folder: str = DEFAULT_LOCAL_BASE
    remote_base_windows: str = REMOTE_BASE_WINDOWS
    remote_base_linux: str = REMOTE_BASE_LINUX
    last_student_name: str = APP_AUTHOR
    last_student_group: str = APP_GROUP
    last_student_id: str = ""
    # Servicios que la app puede iniciar/detener/reiniciar (separados por comas). Nada más se toca.
    practice_services_linux: str = DEFAULT_PRACTICE_SERVICES_LINUX
    practice_services_windows: str = DEFAULT_PRACTICE_SERVICES_WINDOWS
    # Linux: anteponer `sudo -n` (solo funciona si el docente lo permite sin contraseña)
    services_use_sudo: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        valid_keys = cls.__dataclass_fields__.keys()
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


class SettingsStore:
    """Lectura y escritura atómica de settings.json con respaldo automático."""

    @classmethod
    def load(cls) -> AppSettings:
        path = get_settings_file()
        bak_path = path.with_suffix(".json.bak")

        if not path.exists():
            if bak_path.exists():
                try:
                    with open(bak_path, "r", encoding="utf-8") as f:
                        return AppSettings.from_dict(json.load(f))
                except Exception:
                    pass
            settings = AppSettings()
            cls.save(settings)
            return settings

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return AppSettings.from_dict(data)
        except Exception:
            # Archivo corrupto: intentar restaurar respaldo
            if bak_path.exists():
                try:
                    with open(bak_path, "r", encoding="utf-8") as f:
                        return AppSettings.from_dict(json.load(f))
                except Exception:
                    pass
            return AppSettings()

    @classmethod
    def save(cls, settings: AppSettings) -> None:
        path = get_settings_file()
        bak_path = path.with_suffix(".json.bak")
        tmp_path = path.with_suffix(".json.tmp")

        # Respaldar existente
        if path.exists():
            try:
                shutil.copy2(path, bak_path)
            except Exception:
                pass

        # Escritura atómica
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(settings.to_dict(), f, indent=2, ensure_ascii=False)

        os.replace(tmp_path, path)
