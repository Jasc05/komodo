"""Servicio de gestión de identidad del estudiante y sesiones (Acción 6)."""

from __future__ import annotations

import secrets
import time

from komodo.config.constants import APP_NAME, APP_VERSION
from komodo.config.settings import SettingsStore
from komodo.core.models import StudentIdentity
from komodo.core.validators import validate_student_id


class IdentityService:
    """Gestiona la identificación del estudiante y el ciclo de vida de la sesión."""

    @staticmethod
    def generate_session_id() -> str:
        """Genera un identificador único de sesión en formato S-YYYYMMDD-HHMMSS-xxxx."""
        now_str = time.strftime("%Y%m%d-%H%M%S")
        rand_hex = secrets.token_hex(2)
        return f"S-{now_str}-{rand_hex}"

    @classmethod
    def create_identity(
        cls,
        full_name: str,
        group: str,
        student_id: str,
        validated_by_teacher: bool,
    ) -> tuple[StudentIdentity | None, str]:
        """Crea y valida una nueva identidad de estudiante asociada a una sesión única."""
        if not full_name.strip():
            return None, "El nombre completo del estudiante es obligatorio."

        if not group.strip():
            return None, "El grupo del curso es obligatorio (ej. 2GS231)."

        ok, err = validate_student_id(student_id)
        if not ok:
            return None, err

        if not validated_by_teacher:
            return None, "Debe confirmar que el identificador fue asignado o validado por el docente."

        session_id = cls.generate_session_id()
        identity = StudentIdentity(
            full_name=full_name.strip(),
            group=group.strip(),
            student_id=student_id.strip(),
            validated_by_teacher=validated_by_teacher,
            session_id=session_id,
        )

        # Guardar en ajustes para prellenar en el próximo arranque
        settings = SettingsStore.load()
        settings.last_student_name = identity.full_name
        settings.last_student_group = identity.group
        settings.last_student_id = identity.student_id
        SettingsStore.save(settings)

        return identity, ""

    @staticmethod
    def build_identificacion_txt(
        identity: StudentIdentity,
        device_name: str,
        device_ip: str,
    ) -> str:
        """Construye el contenido exacto requerido para el archivo identificacion.txt."""
        iso_date = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return (
            f"{APP_NAME} - Identificacion del estudiante\n"
            f"Estudiante: {identity.full_name}\n"
            f"Grupo: {identity.group}\n"
            f"Identificador: {identity.student_id}\n"
            f"Sesion: {identity.session_id}\n"
            f"Equipo: {device_name} ({device_ip})\n"
            f"Fecha: {iso_date}\n"
            f"Version de {APP_NAME}: {APP_VERSION}\n"
        )
