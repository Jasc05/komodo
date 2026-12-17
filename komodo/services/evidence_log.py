"""Registro local de evidencias y operaciones en history.jsonl (base de la Acción 29)."""

from __future__ import annotations

import json
import time
from typing import Any

from komodo.config.paths import get_history_file
from komodo.core.results import OperationResult

# Diccionario con los nombres de las 31 acciones para etiquetar el historial
ACTION_NAMES: dict[int, str] = {
    1: "Mostrar los equipos del laboratorio",
    2: "Mostrar el resumen de recursos",
    3: "Registrar o actualizar un equipo",
    4: "Establecer una conexión autenticada",
    5: "Cerrar una conexión",
    6: "Identificar al estudiante",
    7: "Preparar la carpeta del estudiante",
    8: "Consultar información del equipo",
    9: "Consultar el uso de CPU",
    10: "Consultar el uso de RAM",
    11: "Consultar almacenamiento",
    12: "Consultar procesos",
    13: "Consultar configuración de red",
    14: "Probar conectividad",
    15: "Comprobar un puerto autorizado",
    16: "Consultar servicios",
    17: "Iniciar un servicio",
    18: "Detener un servicio",
    19: "Reiniciar un servicio",
    20: "Explorar la carpeta del estudiante",
    21: "Crear una subcarpeta",
    22: "Enviar un archivo",
    23: "Descargar un archivo",
    24: "Copiar un archivo",
    25: "Crear un respaldo",
    26: "Restaurar un respaldo",
    27: "Analizar temporales de práctica",
    28: "Limpiar temporales seleccionados",
    29: "Guardar y consultar el historial",
    30: "Generar un informe de evaluación",
    31: "Recuperar archivo desde ruta revelada",
}


class EvidenceLog:
    """Registrador local en formato JSON Lines para auditoría y trazabilidad."""

    @classmethod
    def record_operation(
        cls,
        op_result: OperationResult,
        session_id: str = "",
        student_id: str = "",
        source: str = "cliente",
        destination: str = "",
        evidence_ref: str = "",
        device_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        """Registra una operación ejecutada (incluso si falló) en history.jsonl."""
        log_file = get_history_file()
        action_name = ACTION_NAMES.get(op_result.action_id, f"Acción {op_result.action_id}")
        tz_name = time.strftime("%z")

        err_dict = None
        if op_result.error:
            err_dict = {
                "code": op_result.error.code.value,
                "message": op_result.error.user_message,
                # Sin contraseñas ni detalles sensibles
            }

        entry = {
            "session_id": session_id,
            "operation_id": op_result.operation_id,
            "student_id": student_id,
            "device": op_result.target,
            "timestamp": op_result.started_at or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "timezone": tz_name,
            "action_id": op_result.action_id,
            "action_name": action_name,
            "source": source,
            "destination": destination or op_result.target,
            "status": op_result.status.value,
            "executed": op_result.executed,
            "verified": op_result.verified,
            "error": err_dict,
            "evidence_ref": evidence_ref,
            "elapsed_ms": op_result.elapsed_ms,
            "notes": list(op_result.notes),
            "device_id": device_id,
            "details": details or {},
        }

        # Filtrado de seguridad
        line_str = json.dumps(entry, ensure_ascii=False)
        lower_line = line_str.lower()
        if "password" in lower_line or "passwd" in lower_line:
            return  # No escribir si contiene secretos

        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line_str + "\n")
        except Exception:
            pass

    @classmethod
    def read_all(cls) -> list[dict[str, Any]]:
        """Todas las operaciones guardadas, de la más antigua a la más reciente (líneas dañadas se omiten)."""
        log_file = get_history_file()
        entries: list[dict[str, Any]] = []
        try:
            with open(log_file, encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        try:
                            item = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(item, dict):
                            entries.append(item)
        except OSError:
            return []
        return entries

    @classmethod
    def get_recent(cls, limit: int = 8) -> list[dict[str, Any]]:
        """Devuelve las últimas N operaciones registradas."""
        log_file = get_history_file()
        if not log_file.exists():
            return []

        entries: list[dict[str, Any]] = []
        try:
            with open(log_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
            for line in reversed(lines):
                if line.strip():
                    try:
                        entries.append(json.loads(line))
                        if len(entries) >= limit:
                            break
                    except json.JSONDecodeError:
                        continue
        except Exception:
            return []

        return entries
