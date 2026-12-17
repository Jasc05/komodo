"""Acción 20: explorar la carpeta del estudiante sin poder salir de su espacio asignado.

La seguridad no depende de revisar el texto de la ruta: se resuelve la ruta REAL (siguiendo
enlaces) y solo se lista si queda dentro de la raíz real asignada. Además cada nivel que se
añade se valida por separado (sin «..», separadores ni caracteres de control).
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime
from pathlib import Path

from komodo.adapters.base import EntryKind, FileEntry, FolderListing, OSAdapter
from komodo.adapters.factory import adapter_for  # noqa: F401  (reexportado para pruebas)
from komodo.core.models import Device, OSKind
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_relative_parts, validate_student_id
from komodo.services.remote_query import run_remote_query

LOCAL_NAME = "Esta computadora"


def remote_root(base_dir: str, student_id: str, os_kind: OSKind) -> str:
    """Carpeta asignada: `<base>/<ID>` (Linux) o `<base>\\<ID>` (Windows)."""
    if os_kind == OSKind.WINDOWS:
        return f"{base_dir.rstrip('\\/')}\\{student_id}"
    return f"{base_dir.rstrip('/')}/{student_id}"


def _invalid(target: str, message: str, step: str) -> OperationResult:
    return OperationResult(
        operation_id=f"OP-{uuid.uuid4().hex[:8]}", action_id=20, target=target, status=Status.ERROR,
        started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), executed=False,
        error=ErrorInfo(ErrorCode.INVALID_INPUT, message, step),
    )


def _validate(student_id: str, relative: list[str]) -> str | None:
    ok, msg = validate_student_id(student_id)
    if not ok:
        return msg
    ok, msg = validate_relative_parts(relative)
    return None if ok else msg


def _with_block_error(res: OperationResult, listing: FolderListing) -> OperationResult:
    """Un listado bloqueado es una respuesta válida del equipo, pero se informa como error."""
    if listing.blocked:
        import dataclasses

        step = (
            "Quédate dentro de tu carpeta; los enlaces que apuntan fuera no se siguen."
            if listing.blocked_code == "outside" else "Vuelve a la carpeta anterior o prepara la carpeta."
        )
        return dataclasses.replace(
            res, status=Status.ERROR, verified=True, notes=[listing.blocked],
            error=ErrorInfo(
                ErrorCode.INVALID_INPUT if listing.blocked_code != "no-root" else ErrorCode.COMMAND_FAILED,
                listing.blocked, step,
                f"ruta real: {listing.path}" if listing.path else "",
            ),
        )
    if listing.truncated:
        res.notes.append("El listado quedó incompleto porque la salida superó el límite permitido.")
    return res


class FileExplorerService:
    @classmethod
    def list_remote(
        cls, device: Device, student_id: str, base_dir: str, relative: list[str] | None = None,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        relative = list(relative or [])
        problem = _validate(student_id, relative)
        if problem:
            return _invalid(device.name, problem, "Usa nombres de carpeta sin «..», barras ni caracteres especiales.")
        root = remote_root(base_dir, student_id, device.os_kind)

        def query(adapter: OSAdapter) -> FolderListing:
            return adapter.list_folder(root, relative)

        res = run_remote_query(device, 20, query, cancel_token=cancel_token)
        if res.status != Status.OK or not isinstance(res.result, FolderListing):
            return res
        return _with_block_error(res, res.result)

    @classmethod
    def list_local(
        cls, base_dir: str, student_id: str, relative: list[str] | None = None
    ) -> OperationResult:
        """La misma regla en esta computadora: ruta real dentro de `<base>/<ID>`."""
        relative = list(relative or [])
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        start = time.perf_counter()
        problem = _validate(student_id, relative)
        if problem:
            return _invalid(LOCAL_NAME, problem, "Usa nombres de carpeta sin «..», barras ni caracteres especiales.")
        listing = cls._scan_local(Path(base_dir).expanduser() / student_id, relative)
        res = OperationResult(
            operation_id=f"OP-{uuid.uuid4().hex[:8]}", action_id=20, target=LOCAL_NAME, status=Status.OK,
            result=listing, executed=True, verified=True, started_at=started,
            elapsed_ms=int((time.perf_counter() - start) * 1000),
        )
        return _with_block_error(res, listing)

    @staticmethod
    def _scan_local(root: Path, relative: list[str]) -> FolderListing:
        from komodo.adapters.linux import _LIST_ERRORS

        listing = FolderListing(relative=relative, source="Path.resolve + os.scandir (no sigue enlaces)",
                                collected_at=time.strftime("%H:%M:%S"))

        def block(code: str) -> FolderListing:
            listing.blocked_code, listing.blocked = code, _LIST_ERRORS[code]
            return listing

        try:
            real_root = root.resolve(strict=True)
        except (OSError, RuntimeError):
            return block("no-root")
        listing.root = str(real_root)
        try:
            real = real_root.joinpath(*relative).resolve(strict=True)
        except (OSError, RuntimeError):
            return block("not-found")
        listing.path = str(real)
        if real != real_root and real_root not in real.parents:
            return block("outside")
        if not real.is_dir():
            return block("not-dir")
        try:
            with os.scandir(real) as it:
                for entry in it:
                    listing.entries.append(FolderLocal.entry(entry))
        except OSError:
            listing.blocked_code, listing.blocked = "error", "No se pudo leer la carpeta (permisos)."
        return listing


class FolderLocal:
    @staticmethod
    def entry(entry: os.DirEntry) -> FileEntry:
        try:
            info = entry.stat(follow_symlinks=False)
            modified = datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")
            size = info.st_size
        except OSError:
            modified, size = None, None
        if entry.is_symlink():
            try:
                target = os.readlink(entry.path)
            except OSError:
                target = None
            return FileEntry(entry.name, EntryKind.SYMLINK, None, modified, target)
        if entry.is_dir(follow_symlinks=False):
            return FileEntry(entry.name, EntryKind.FOLDER, None, modified)
        if entry.is_file(follow_symlinks=False):
            return FileEntry(entry.name, EntryKind.FILE, size, modified)
        return FileEntry(entry.name, EntryKind.OTHER, None, modified)
