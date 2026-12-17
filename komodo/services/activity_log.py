"""Registro remoto: una fila en `actividad.csv` de la carpeta del estudiante en el equipo.

Las columnas son las que creó la acción 7 (id_sesion, id_operacion, estudiante, equipo, fecha_hora,
zona_horaria, accion, origen, destino, resultado, error, evidencia). Es una evidencia adicional «de
mejor esfuerzo»: si el archivo no existe, es un enlace o no se puede escribir, la operación principal
NO se afecta y el resultado dice honestamente que la copia remota no se escribió.
"""

from __future__ import annotations

import time

from komodo.adapters.base import EntryKind
from komodo.services.remote_files import FileOpError, RemoteFiles

CSV_FILE = "actividad.csv"


def csv_field(value: object) -> str:
    """Campo CSV con comillas cuando lleva coma, comillas o saltos de línea."""
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ")
    lowered = text.lower()
    if "password" in lowered or "passwd" in lowered:
        text = "[omitido]"
    if any(c in text for c in ',"'):
        text = '"' + text.replace('"', '""') + '"'
    return text


def build_row(
    session_id: str, operation_id: str, student_id: str, device: str, action: str,
    source: str, destination: str, result: str, error: str = "", evidence: str = "",
) -> str:
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    fields = [session_id, operation_id, student_id, device, now, time.strftime("%z"),
              action, source, destination, result, error, evidence]
    return ",".join(csv_field(f) for f in fields) + "\n"


def append_remote(rf: RemoteFiles, root: str, row: str) -> bool:
    """Añade la fila al CSV remoto; False si no se pudo (sin lanzar excepciones)."""
    try:
        directory = rf.resolve_dir(root, [])
        entry = directory.find(CSV_FILE)
        if entry is None or entry.kind != EntryKind.FILE:
            return False
        path = rf.sftp_path(rf.join(directory.real, CSV_FILE))
        with rf.sftp().open(path, "ab") as handle:
            handle.write(row.encode("utf-8"))
        return True
    except (FileOpError, OSError, EOFError):
        return False
    except Exception:
        return False
