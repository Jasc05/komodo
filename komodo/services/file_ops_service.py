"""Acciones 21 (crear subcarpeta) y 24 (copiar archivo) dentro del espacio del estudiante.

Todo se hace EN el equipo remoto: la interfaz solo envía la solicitud. Cada operación termina volviendo
a consultar el estado real (carpeta listada, sumas SHA-256), no confiando en el código de salida.
"""

from __future__ import annotations

from komodo.adapters.base import EntryKind
from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import (
    MAX_PATH_DEPTH,
    validate_path_segment,
    validate_relative_parts,
    validate_student_id,
)
from komodo.services import activity_log
from komodo.services.file_explorer_service import remote_root
from komodo.services.file_models import Collision, CopyResult, FileOutcome, FolderCreation
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    copy_name,
    fail,
    unique_name,
)

ACTION_CREATE = 21
ACTION_COPY = 24
CASEFOLD_NOTE = "Windows no distingue mayúsculas de minúsculas: «Datos» y «datos» son el mismo nombre."


def _check_common(student_id: str, relative: list[str], names: list[str]) -> str | None:
    ok, msg = validate_student_id(student_id)
    if not ok:
        return msg
    ok, msg = validate_relative_parts(relative)
    if not ok:
        return msg
    for name in names:
        ok, msg = validate_path_segment(name)
        if not ok:
            return msg
    return None


class FileOpsService:
    # ------------------------------------------------------------------ Acción 21

    @classmethod
    def create_folder(
        cls, device: Device, student_id: str, base_dir: str, relative: list[str], name: str,
        session_id: str = "", cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_CREATE, device.name)
        name = name.strip()
        problem = _check_common(student_id, relative, [name]) if name else "Escribe el nombre de la subcarpeta."
        if problem is None and len(relative) + 1 > MAX_PATH_DEPTH:
            problem = f"La ruta sería demasiado profunda (máx. {MAX_PATH_DEPTH} niveles)."
        if problem:
            return timer.invalid(problem, "Usa un nombre sin «..», barras ni caracteres especiales.",
                                 FolderCreation(name=name))
        root = remote_root(base_dir, student_id, device.os_kind)
        payload = FolderCreation(name=name)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        try:
            parent = rf.resolve_dir(root, relative)
            existing = parent.find(name)
            if existing is not None:
                if existing.kind != EntryKind.FOLDER:
                    raise fail(ErrorCode.INVALID_INPUT,
                               f"Ya existe un archivo llamado «{name}» en esa carpeta.",
                               "Elige otro nombre; no se modificó nada.")
                payload.existed, payload.path = True, rf.join(parent.real, name)
                payload.confirmed = True
                notes = ["La carpeta ya existía: no se modificó ni se borró su contenido."]
                return timer.done(payload, status=Status.WARNING, executed=True, verified=True, notes=notes)
            target = rf.join(parent.real, name)
            resp = rf.run(lambda a: a.make_dirs([target]))
            payload.command = resp.command
            if not resp.ok:
                raise fail(ErrorCode.PERMISSION_DENIED if resp.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo crear «{name}»: {resp.message}", "Revisa los permisos del equipo.")
            # Confirmación independiente: se resuelve la carpeta nueva y se vuelve a listar el padre
            created = rf.resolve_dir(root, [*relative, name])
            again = rf.resolve_dir(root, relative).find(name)
            payload.path = created.real
            payload.created = True
            payload.confirmed = again is not None and again.kind == EntryKind.FOLDER
            if not payload.confirmed:
                raise fail(ErrorCode.COMMAND_FAILED, f"El equipo respondió, pero «{name}» no aparece en el listado.",
                           "Actualiza el listado; no se da la carpeta por creada.")
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name, "Crear subcarpeta",
                                         "/".join(relative) or ".", payload.path, "ok", "", "carpeta confirmada")
            notes = [] if activity_log.append_remote(rf, root, row) else \
                ["No se pudo anotar la operación en actividad.csv del equipo."]
            return timer.done(payload, executed=True, verified=True, notes=notes)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        finally:
            rf.close()

    # ------------------------------------------------------------------ Acción 24

    @classmethod
    def copy_file(
        cls, device: Device, student_id: str, base_dir: str, source_relative: list[str], source_name: str,
        dest_relative: list[str] | None = None, dest_name: str | None = None,
        collision: Collision = Collision.ASK, session_id: str = "", cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_COPY, device.name)
        dest_relative = list(source_relative if dest_relative is None else dest_relative)
        wanted = (dest_name or "").strip() or copy_name(source_name)
        payload = CopyResult(device=device.name, source=source_name, destination="", outcome=FileOutcome.FAILED)
        problem = _check_common(student_id, source_relative, [source_name]) or \
            _check_common(student_id, dest_relative, [wanted])
        if problem:
            return timer.invalid(problem, "Elige un nombre y carpetas válidos dentro de tu espacio.", payload)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        temp_path = ""
        try:
            src_dir = rf.resolve_dir(root, source_relative)
            entry = src_dir.find(source_name)
            if entry is None:
                raise fail(ErrorCode.INVALID_INPUT, f"El origen «{source_name}» no existe en esa carpeta.",
                           "Actualiza el listado.")
            if entry.kind != EntryKind.FILE:
                kind = "un enlace (no se sigue)" if entry.kind == EntryKind.SYMLINK else "una carpeta"
                raise fail(ErrorCode.INVALID_INPUT, f"«{source_name}» es {kind}; solo se copian archivos.",
                           "Elige un archivo regular dentro de tu espacio.")
            same_dir = dest_relative == source_relative
            dst_dir = src_dir if same_dir else rf.resolve_dir(root, dest_relative)
            src_path = rf.join(src_dir.real, entry.name)
            final_name, overwrite = wanted, False
            clash = dst_dir.find(wanted)
            if clash is not None:
                if clash.kind != EntryKind.FILE:
                    raise fail(ErrorCode.INVALID_INPUT, f"En el destino ya hay un elemento «{clash.name}» que no es un archivo.",
                               "Elige otro nombre; no se modificó nada.")
                clash_path = rf.join(dst_dir.real, clash.name)
                same_file = clash_path.casefold() == src_path.casefold() if rf.is_windows else clash_path == src_path
                if same_file:
                    raise fail(ErrorCode.INVALID_INPUT, "El origen y el destino son el mismo archivo.",
                               "Elige otro nombre para la copia.")
                suggested = unique_name(wanted, dst_dir.names(), rf.is_windows)
                payload.existing, payload.suggested_name = clash, suggested
                if collision == Collision.ASK:
                    payload.outcome = FileOutcome.NEEDS_DECISION
                    return timer.done(payload, executed=False, notes=["Nada se copió: falta decidir qué hacer con el nombre repetido."])
                if collision == Collision.RENAME:
                    final_name, payload.renamed = suggested, True
                else:
                    overwrite, payload.overwritten = True, True
            dst_path = rf.join(dst_dir.real, final_name)
            payload.final_name = final_name
            payload.destination = "/".join([*dest_relative, final_name])
            before = rf.hash_of(src_path)
            payload.sha_source_before, payload.size_b = before.sha256, before.size_b
            temp_path = rf.join(dst_dir.real, f".komodo-{timer.operation_id}.tmp")
            resp = rf.run(lambda a: a.copy_files([(src_path, temp_path)], overwrite=False))
            if not resp.ok:
                temp_path = ""
                raise fail(ErrorCode.PERMISSION_DENIED if resp.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo copiar: {resp.message}", "Revisa permisos y espacio libre del equipo.")
            moved = rf.run(lambda a: a.move_file(temp_path, dst_path, overwrite=overwrite))
            if not moved.ok:
                raise fail(ErrorCode.COMMAND_FAILED, f"La copia se hizo pero no se pudo dejar con su nombre final: {moved.message}",
                           "El temporal se intentará borrar; no se da la copia por válida.")
            temp_path = ""
            hashes = rf.run(lambda a: a.file_hashes([src_path, dst_path]))
            after, copy = hashes.get(src_path), hashes.get(dst_path)
            payload.sha_source_after = after.sha256 if after else None
            payload.sha_copy = copy.sha256 if copy else None
            payload.original_kept = bool(after and after.sha256 and after.sha256 == before.sha256)
            payload.verified = bool(copy and copy.sha256 and copy.sha256 == before.sha256
                                    and copy.size_b == before.size_b)
            if not payload.verified:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                if not overwrite and not rf.remove_quietly(dst_path):
                    payload.notes.append(f"No se pudo borrar la copia dañada: {dst_path}")
                raise fail(ErrorCode.COMMAND_FAILED, "La suma de la copia no coincide con la del original.",
                           "No uses esa copia; vuelve a intentarlo.", f"origen {before.sha256} copia {payload.sha_copy}")
            payload.outcome = FileOutcome.COMPLETED
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name, "Copiar archivo",
                                         "/".join([*source_relative, source_name]), payload.destination, "ok", "",
                                         f"sha256 {before.sha256}")
            notes = [] if activity_log.append_remote(rf, root, row) else \
                ["No se pudo anotar la operación en actividad.csv del equipo."]
            return timer.done(payload, executed=True, verified=True, notes=notes)
        except FileOpError as exc:
            if temp_path and not rf.remove_quietly(temp_path):
                payload.notes.append(f"Quedó un temporal sin borrar en el equipo: {temp_path}")
            if payload.outcome != FileOutcome.INTEGRITY_FAILED:
                payload.outcome = FileOutcome.CANCELLED if exc.cancelled else FileOutcome.FAILED
            return timer.failed(exc, payload, notes=payload.notes)
        finally:
            rf.close()

