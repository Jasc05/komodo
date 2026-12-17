"""Acción 25: crear un respaldo de una carpeta del estudiante dentro de `Respaldos`.

Formato elegido: una COPIA de la carpeta (no un comprimido) en `Respaldos/<carpeta>_<fecha-hora>/datos/`,
más `MANIFIESTO.csv` con ruta, tamaño y SHA-256 de cada archivo (del origen y de la copia). Es recuperable
con el explorador de archivos, funciona igual en Windows y Linux (sin depender de tar ni de Compress-Archive)
y la acción 26 puede comparar archivo por archivo.

El respaldo nunca se incluye dentro de sí mismo: la carpeta `Respaldos` se excluye al recorrer el espacio y
no se permite respaldar `Respaldos`. Los enlaces no se siguen ni se copian (se listan como omitidos).
"""

from __future__ import annotations

import time
from collections.abc import Callable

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
from komodo.services.file_models import BackupItem, BackupResult, FileOutcome
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    fail,
    translate_sftp_error,
    unique_name,
)

ACTION_BACKUP = 25
BACKUP_FOLDER = "Respaldos"
DATA_FOLDER = "datos"
MANIFEST_NAME = "MANIFIESTO.csv"
MAX_FILES = 200
MAX_DIRS = 80
MAX_BYTES = 200 * 1000 * 1000

ProgressFn = Callable[[int, str], None]


def build_manifest(result: BackupResult, student_id: str) -> str:
    """Texto del manifiesto: comentarios con fecha y origen, luego una fila CSV por archivo."""
    lines = [
        "# Manifiesto de respaldo KOMODO",
        f"# fecha: {result.created_at} ({time.strftime('%z')})",
        f"# estudiante: {student_id}",
        f"# equipo: {result.device}",
        f"# origen: {result.source_label}",
        f"# archivos: {len(result.items)}",
        f"# bytes: {result.total_bytes}",
        "ruta,tamano_bytes,sha256_origen,sha256_respaldo,coincide",
    ]
    for item in result.items:
        path = item.path
        if any(c in path for c in ',"'):
            path = '"' + path.replace('"', '""') + '"'
        lines.append(f"{path},{item.size_b},{item.sha_source or ''},{item.sha_backup or ''},"
                     f"{'si' if item.matches else 'no'}")
    return "\n".join(lines) + "\n"


class BackupService:
    @classmethod
    def create_backup(
        cls, device: Device, student_id: str, base_dir: str, source_relative: list[str],
        session_id: str = "", cancel_token: CancelToken | None = None, progress_cb: ProgressFn | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_BACKUP, device.name)
        label = "/".join(source_relative) or "(carpeta completa)"
        payload = BackupResult(device=device.name, source_label=label, backup_name="",
                               outcome=FileOutcome.FAILED, created_at=time.strftime("%Y-%m-%dT%H:%M:%S"))

        def report(percent: int, message: str) -> None:
            if progress_cb is not None:
                progress_cb(percent, message)

        ok, msg = validate_student_id(student_id)
        if ok:
            ok, msg = validate_relative_parts(source_relative)
        if not ok:
            return timer.invalid(msg, "Elige una carpeta válida dentro de tu espacio.", payload)
        if source_relative and source_relative[0] == BACKUP_FOLDER:
            return timer.invalid("No se respalda la carpeta «Respaldos»: un respaldo no puede incluirse a sí mismo.",
                                 "Elige otra carpeta (por ejemplo Archivos).", payload)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        created_any = False
        try:
            report(2, "Comprobando la carpeta de origen")
            src_dir = rf.resolve_dir(root, source_relative)
            root_dir = rf.resolve_dir(root, [])
            # --- recorrido: el listado real de cada carpeta, sin seguir enlaces
            files: list[tuple[list[str], str, int]] = []   # (carpeta relativa, nombre, tamaño)
            folders: list[list[str]] = []
            stack: list[list[str]] = [list(source_relative)]
            real_of: dict[tuple[str, ...], str] = {tuple(source_relative): src_dir.real}
            total = 0
            while stack:
                rel = stack.pop()
                directory = src_dir if rel == list(source_relative) else rf.resolve_dir(root, rel)
                real_of[tuple(rel)] = directory.real
                if len(real_of) > MAX_DIRS:
                    raise fail(ErrorCode.INVALID_INPUT, f"La carpeta tiene más de {MAX_DIRS} subcarpetas.",
                               "Elige una carpeta más pequeña para respaldar.", executed=True)
                if cancel_token is not None and cancel_token.is_cancelled():
                    raise InterruptedError("Respaldo cancelado por el usuario.")
                for entry in directory.listing.entries:
                    shown = "/".join([*rel[len(source_relative):], entry.name])
                    if rel == [] and entry.name == BACKUP_FOLDER:
                        payload.skipped.append(f"{shown} (carpeta de respaldos: se excluye)")
                        continue
                    valid, why = validate_path_segment(entry.name)
                    if not valid:
                        payload.skipped.append(f"{shown} (nombre no permitido)")
                        continue
                    if entry.kind == EntryKind.FOLDER:
                        if len(rel) + 1 > MAX_PATH_DEPTH:
                            payload.skipped.append(f"{shown} (demasiado profunda)")
                            continue
                        folders.append(rel[len(source_relative):] + [entry.name])
                        stack.append([*rel, entry.name])
                    elif entry.kind == EntryKind.FILE:
                        files.append((rel, entry.name, entry.size_b or 0))
                        total += entry.size_b or 0
                        if len(files) > MAX_FILES or total > MAX_BYTES:
                            raise fail(ErrorCode.INVALID_INPUT,
                                       f"La carpeta supera el límite de respaldo ({MAX_FILES} archivos o 200 MB).",
                                       "Elige una carpeta más pequeña; no se creó ningún respaldo.")
                    else:
                        what = "enlace" if entry.kind == EntryKind.SYMLINK else "elemento especial"
                        payload.skipped.append(f"{shown} ({what}: no se sigue ni se copia)")
            if not files:
                raise fail(ErrorCode.INVALID_INPUT, "La carpeta no tiene archivos para respaldar.",
                           "Elige una carpeta con contenido; no se creó ningún respaldo.", executed=True)
            payload.total_bytes = total
            # --- destino: Respaldos/<carpeta>_<fecha-hora>
            backups_entry = root_dir.find(BACKUP_FOLDER)
            if backups_entry is not None and backups_entry.kind != EntryKind.FOLDER:
                raise fail(ErrorCode.INVALID_INPUT, "«Respaldos» existe pero no es una carpeta.",
                           "Renómbrala o bórrala desde el equipo y prepara la carpeta de nuevo.")
            backups_real = rf.join(root_dir.real, BACKUP_FOLDER)
            if backups_entry is None:
                made = rf.run(lambda a: a.make_dirs([backups_real]))
                if not made.ok:
                    raise fail(ErrorCode.PERMISSION_DENIED, f"No se pudo crear «Respaldos»: {made.message}",
                               "Revisa los permisos de la carpeta del estudiante.")
            backups_dir = rf.resolve_dir(root, [BACKUP_FOLDER])
            stem = (source_relative[-1] if source_relative else student_id)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = unique_name(f"{stem}_{stamp}", backups_dir.names(), rf.is_windows)
            payload.backup_name = name
            dest = rf.join(backups_dir.real, name)
            data = rf.join(dest, DATA_FOLDER)
            payload.backup_path, payload.manifest_path = dest, rf.join(dest, MANIFEST_NAME)

            def dest_of(rel_dir: list[str], file_name: str) -> str:
                path = data
                for part in [*rel_dir, file_name]:
                    path = rf.join(path, part)
                return path

            pairs: list[tuple[str, str]] = []
            for rel, fname, _size in files:
                pairs.append((rf.join(real_of[tuple(rel)], fname), dest_of(rel[len(source_relative):], fname)))
            # --- sumas del origen
            report(10, "Calculando las sumas SHA-256 del origen")
            src_hashes = rf.run(lambda a: a.file_hashes([p[0] for p in pairs]))
            bad = [p for p, h in src_hashes.items() if h.sha256 is None]
            if bad:
                raise fail(ErrorCode.COMMAND_FAILED, f"No se pudo leer {len(bad)} archivo(s) del origen.",
                           "Revisa los permisos; no se creó ningún respaldo.", ", ".join(bad[:3]))
            # --- copia
            report(35, "Creando las carpetas del respaldo")
            dirs = [data, *[_join_all(rf, data, f) for f in folders]]
            made = rf.run(lambda a: a.make_dirs(dirs))
            created_any = True
            if not made.ok:
                raise fail(ErrorCode.PERMISSION_DENIED if made.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo crear el respaldo: {made.message}", "Revisa permisos y espacio libre.")
            report(45, "Copiando los archivos")
            copied = rf.run(lambda a: a.copy_files(pairs, overwrite=False))
            if not copied.ok:
                raise fail(ErrorCode.PERMISSION_DENIED if copied.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo copiar el contenido: {copied.message}", "Revisa permisos y espacio libre.")
            # --- sumas de la copia
            report(70, "Comprobando la copia (SHA-256)")
            dst_hashes = rf.run(lambda a: a.file_hashes([p[1] for p in pairs]))
            for (src, dst), (rel, fname, size) in zip(pairs, files, strict=True):
                shown = "/".join([*rel[len(source_relative):], fname])
                payload.items.append(BackupItem(
                    path=shown, size_b=src_hashes[src].size_b if src_hashes[src].size_b is not None else size,
                    sha_source=src_hashes[src].sha256, sha_backup=dst_hashes[dst].sha256,
                ))
            # --- manifiesto
            report(88, "Escribiendo el manifiesto")
            try:
                text = build_manifest(payload, student_id)
                with rf.sftp().open(rf.sftp_path(payload.manifest_path), "wb") as handle:
                    handle.write(text.encode("utf-8"))
                listed = rf.resolve_dir(root, [BACKUP_FOLDER, name]).find(MANIFEST_NAME)
                payload.manifest_written = listed is not None and listed.kind == EntryKind.FILE
            except Exception as exc:  # noqa: BLE001 - el manifiesto es evidencia: se informa, no se oculta
                payload.notes.append(f"No se pudo escribir el manifiesto: {translate_sftp_error(exc, device.name).info.user_message}")
            mismatches = payload.mismatches
            payload.verified = not mismatches and payload.manifest_written
            if mismatches:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                payload.notes.append(f"{len(mismatches)} archivo(s) del respaldo no coinciden con el origen.")
                raise fail(ErrorCode.COMMAND_FAILED,
                           f"{len(mismatches)} archivo(s) del respaldo no coinciden con el origen.",
                           "No uses este respaldo; vuelve a crearlo.", ", ".join(m.path for m in mismatches[:3]))
            payload.outcome = FileOutcome.COMPLETED
            report(96, "Anotando la operación")
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name, "Crear respaldo",
                                         label, f"{BACKUP_FOLDER}/{name}", "ok", "",
                                         f"{len(payload.items)} archivos, {payload.total_bytes} bytes")
            if not activity_log.append_remote(rf, root, row):
                payload.notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            status = Status.OK if payload.manifest_written else Status.WARNING
            report(100, "Respaldo completado")
            return timer.done(payload, status=status, executed=True, verified=payload.verified, notes=payload.notes)
        except Exception as raw:  # noqa: BLE001 - se traduce siempre a un resultado
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            if created_any:
                payload.notes.append(f"El respaldo quedó incompleto en «{BACKUP_FOLDER}/{payload.backup_name}»: no lo uses.")
            if payload.outcome != FileOutcome.INTEGRITY_FAILED:
                payload.outcome = FileOutcome.CANCELLED if exc.cancelled else FileOutcome.FAILED
            return timer.failed(exc, payload, notes=payload.notes)
        finally:
            rf.close()


def _join_all(rf: RemoteFiles, base: str, parts: list[str]) -> str:
    path = base
    for part in parts:
        path = rf.join(path, part)
    return path
