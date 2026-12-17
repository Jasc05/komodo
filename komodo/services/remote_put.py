"""Escribir un archivo pequeño en una carpeta del estudiante en el equipo, de forma comprobada.

Pasos: temporal `.komodo-<op>.part` → tamaño → SHA-256 calculado EN el equipo → renombrar sin sobrescribir →
volver a listar y comparar la suma del archivo final. Si algo falla se borra el temporal; el archivo final nunca
aparece incompleto. Lo usa el informe (acción 30).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from komodo.core.results import ErrorCode
from komodo.services.remote_files import FileOpError, RemoteFiles, fail, unique_name


@dataclass
class PutResult:
    name: str
    relative_path: str
    sha256: str
    size_b: int


def put_bytes(rf: RemoteFiles, root: str, folder: str, file_name: str, data: bytes, operation_id: str) -> PutResult:
    """Escribe `data` en `<root>/<folder>/<file_name>` (con nombre único si ya existe). Lanza FileOpError."""
    digest = hashlib.sha256(data).hexdigest()
    target = rf.resolve_dir(root, [folder])
    final_name = unique_name(file_name, target.names(), rf.is_windows)
    final_path = rf.join(target.real, final_name)
    temp = rf.join(target.real, f".komodo-{operation_id}.part")
    try:
        sftp = rf.sftp()
        with sftp.open(rf.sftp_path(temp), "wb") as handle:
            handle.write(data)
        size = sftp.stat(rf.sftp_path(temp)).st_size
        if size != len(data):
            raise fail(ErrorCode.COMMAND_FAILED, f"El equipo recibió {size} de {len(data)} bytes.",
                       "Vuelve a intentarlo.")
        if rf.hash_of(temp).sha256 != digest:
            raise fail(ErrorCode.COMMAND_FAILED, "La suma SHA-256 de la copia en el equipo no coincide.",
                       "El archivo no se dejó en la carpeta. Vuelve a intentarlo.")
        moved = rf.run(lambda a: a.move_file(temp, final_path, overwrite=False))
        if not moved.ok:
            raise fail(ErrorCode.COMMAND_FAILED, f"No se pudo dejar el archivo con su nombre final: {moved.message}",
                       "Vuelve a intentarlo.")
        temp = ""
        placed = rf.resolve_dir(root, [folder]).find(final_name)
        if placed is None or placed.size_b != len(data):
            raise fail(ErrorCode.COMMAND_FAILED, f"El archivo no aparece completo en «{folder}».",
                       "Actualiza el listado y comprueba el equipo.")
        if rf.hash_of(final_path).sha256 != digest:
            raise fail(ErrorCode.COMMAND_FAILED, "El archivo final no coincide con lo enviado.",
                       "Borra esa copia y vuelve a intentarlo.")
        return PutResult(final_name, f"{folder}/{final_name}", digest, len(data))
    except Exception as raw:
        if temp and not rf.remove_quietly(temp):
            if isinstance(raw, FileOpError):
                raw.info.next_step += f" Quedó un temporal sin borrar: {temp}"
        raise
