"""Acción 26: restaurar un respaldo en una carpeta de restauración SEPARADA y comparar.

El respaldo (`Respaldos/<nombre>/datos` + `MANIFIESTO.csv`) y los originales no se tocan: el contenido se
copia a `Archivos/Restauraciones/<nombre>` y cada archivo se compara con tres referencias:
  1. el respaldo (copia fiel),
  2. el SHA-256 de origen que anotó el manifiesto al crear el respaldo (integridad extremo a extremo),
  3. el original que hoy existe en el equipo (informativo: puede haber cambiado después del respaldo).
La comparación queda en `COMPARACION.csv` dentro de la carpeta restaurada como evidencia.
"""

from __future__ import annotations

import csv
import io
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from komodo.adapters.base import EntryKind
from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_path_segment, validate_student_id
from komodo.services import activity_log
from komodo.services.backup_service import (
    BACKUP_FOLDER,
    DATA_FOLDER,
    MANIFEST_NAME,
    MAX_BYTES,
    MAX_DIRS,
    MAX_FILES,
)
from komodo.services.file_explorer_service import remote_root
from komodo.services.file_models import FileOutcome, RestoreItem, RestoreResult
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    fail,
    translate_sftp_error,
    unique_name,
)
from komodo.services.remote_tree import walk_tree

ACTION_RESTORE = 26
RESTORE_PARENT = ["Archivos", "Restauraciones"]
COMPARISON_NAME = "COMPARACION.csv"
MAX_MANIFEST_BYTES = 2 * 1024 * 1024

ProgressFn = Callable[[int, str], None]


@dataclass
class Manifest:
    origin: str = ""
    created_at: str = ""
    rows: dict[str, tuple[int, str | None]] = field(default_factory=dict)   # ruta → (tamaño, sha de origen)


def parse_manifest(text: str) -> Manifest:
    """Lee el manifiesto de la acción 25. Lanza ValueError si no tiene el formato esperado."""
    manifest = Manifest()
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            key, _, value = line[1:].partition(":")
            if key.strip() == "origen":
                manifest.origin = value.strip()
            elif key.strip() == "fecha":
                manifest.created_at = value.strip()
        elif line.strip():
            body.append(line)
    if not body or not body[0].startswith("ruta,tamano_bytes,sha256_origen"):
        raise ValueError("El manifiesto no tiene la cabecera esperada.")
    for fields in csv.reader(io.StringIO("\n".join(body[1:]))):
        if len(fields) < 5:
            raise ValueError("Una fila del manifiesto está incompleta.")
        path, size, sha_src = fields[0], fields[1], fields[2]
        try:
            manifest.rows[path] = (int(size), sha_src.lower() or None)
        except ValueError as exc:
            raise ValueError(f"Tamaño no válido para «{path}».") from exc
    return manifest


def build_comparison(result: RestoreResult, student_id: str) -> str:
    def q(text: str) -> str:
        return '"' + text.replace('"', '""') + '"' if any(c in text for c in ',"') else text

    lines = [
        "# Comparación de restauración KOMODO",
        f"# fecha: {time.strftime('%Y-%m-%dT%H:%M:%S%z')}",
        f"# estudiante: {student_id}",
        f"# equipo: {result.device}",
        f"# respaldo: {BACKUP_FOLDER}/{result.backup_name}",
        f"# archivos: {len(result.items)}",
        "ruta,tamano_bytes,sha256_manifiesto,sha256_respaldo,sha256_restaurado,integridad,original_actual",
    ]
    for i in result.items:
        lines.append(",".join([q(i.path), str(i.size_b), i.sha_manifest or "", i.sha_backup or "",
                               i.sha_restored or "", "si" if i.integrity_ok else "no", i.original]))
    return "\n".join(lines) + "\n"


def _origin_parts(label: str) -> list[str]:
    return [] if not label or label.startswith("(") else [p for p in label.split("/") if p]


class RestoreService:
    @classmethod
    def restore(
        cls, device: Device, student_id: str, base_dir: str, backup_name: str, session_id: str = "",
        cancel_token: CancelToken | None = None, progress_cb: ProgressFn | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_RESTORE, device.name)
        payload = RestoreResult(device=device.name, backup_name=backup_name, outcome=FileOutcome.FAILED)

        def report(percent: int, message: str) -> None:
            if progress_cb is not None:
                progress_cb(percent, message)

        ok, msg = validate_student_id(student_id)
        if ok:
            ok, msg = validate_path_segment(backup_name)
        if not ok:
            return timer.invalid(msg, "Elige una carpeta de respaldo dentro de «Respaldos».", payload)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        created = False
        try:
            report(3, "Comprobando el respaldo")
            backup_dir = rf.resolve_dir(root, [BACKUP_FOLDER, backup_name])
            manifest_entry, data_entry = backup_dir.find(MANIFEST_NAME), backup_dir.find(DATA_FOLDER)
            if manifest_entry is None or manifest_entry.kind != EntryKind.FILE or data_entry is None \
                    or data_entry.kind != EntryKind.FOLDER:
                raise fail(ErrorCode.INVALID_INPUT,
                           f"«{backup_name}» no parece un respaldo de KOMODO (falta «{MANIFEST_NAME}» o «{DATA_FOLDER}»).",
                           "Elige una carpeta creada con «Respaldar carpeta».")
            if (manifest_entry.size_b or 0) > MAX_MANIFEST_BYTES:
                raise fail(ErrorCode.INVALID_INPUT, "El manifiesto es demasiado grande.", "Crea un respaldo más pequeño.")
            try:
                with rf.sftp().open(rf.sftp_path(rf.join(backup_dir.real, MANIFEST_NAME)), "rb") as handle:
                    manifest = parse_manifest(handle.read(MAX_MANIFEST_BYTES + 1).decode("utf-8-sig"))
            except ValueError as exc:
                raise fail(ErrorCode.PARSE_ERROR, f"No se pudo leer el manifiesto: {exc}",
                           "El respaldo puede estar dañado; no se restauró nada.") from exc
            except UnicodeDecodeError as exc:
                raise fail(ErrorCode.PARSE_ERROR, "El manifiesto no está en UTF-8.", "No se restauró nada.") from exc
            payload.origin_label, payload.backup_date = manifest.origin, manifest.created_at

            report(10, "Recorriendo los archivos del respaldo")
            tree = walk_tree(rf, root, [BACKUP_FOLDER, backup_name, DATA_FOLDER], MAX_DIRS, MAX_FILES * 2,
                             cancel_token)
            files = [n for n in tree.nodes if n.kind == EntryKind.FILE and not n.problem]
            for node in tree.nodes:
                if node.problem or node.kind not in (EntryKind.FILE, EntryKind.FOLDER):
                    payload.notes.append(f"Omitido en el respaldo: {node.path} ({node.problem or 'tipo no permitido'}).")
            if tree.truncated or len(files) > MAX_FILES or sum(n.size_b for n in files) > MAX_BYTES:
                raise fail(ErrorCode.INVALID_INPUT, f"El respaldo supera el límite de restauración ({MAX_FILES} archivos o 200 MB).",
                           "Restaura un respaldo más pequeño.")
            if not files:
                raise fail(ErrorCode.INVALID_INPUT, "El respaldo no contiene archivos en «datos».", "Elige otro respaldo.")
            in_backup = {n.path for n in files}
            payload.missing = sorted(set(manifest.rows) - in_backup)
            payload.extras = sorted(in_backup - set(manifest.rows))
            by_path = {n.path: n for n in files}

            # --- carpeta de restauración separada
            report(18, "Preparando la carpeta de restauración")
            archivos = rf.resolve_dir(root, [])
            parent_real = rf.join(archivos.real, RESTORE_PARENT[0])
            if archivos.find(RESTORE_PARENT[0]) is None:
                made = rf.run(lambda a: a.make_dirs([parent_real]))
                if not made.ok:
                    raise fail(ErrorCode.PERMISSION_DENIED, f"No se pudo crear «{RESTORE_PARENT[0]}»: {made.message}",
                               "Prepara la carpeta del estudiante (acción 7).")
            restore_parent_real = rf.join(parent_real, RESTORE_PARENT[1])
            made = rf.run(lambda a: a.make_dirs([restore_parent_real]))
            if not made.ok:
                raise fail(ErrorCode.PERMISSION_DENIED, f"No se pudo crear «{'/'.join(RESTORE_PARENT)}»: {made.message}",
                           "Revisa los permisos de la carpeta del estudiante.")
            parent_dir = rf.resolve_dir(root, RESTORE_PARENT)
            name = unique_name(backup_name, parent_dir.names(), rf.is_windows)
            target = rf.join(parent_dir.real, name)
            payload.restore_rel = "/".join([*RESTORE_PARENT, name])
            payload.restore_path = target

            # --- sumas del respaldo, copia y sumas de lo restaurado
            report(25, "Calculando las sumas SHA-256 del respaldo")
            ordered = sorted(by_path)
            src_paths = [by_path[p].real for p in ordered]
            src_hash = rf.run(lambda a: a.file_hashes(src_paths))
            if any(h.sha256 is None for h in src_hash.values()):
                raise fail(ErrorCode.COMMAND_FAILED, "No se pudo leer algún archivo del respaldo.",
                           "Revisa permisos; no se restauró nada.")
            dst_paths = {p: _join(rf, target, p) for p in ordered}
            dirs = [target, *{_join(rf, target, "/".join(p.split("/")[:-1])) for p in ordered if "/" in p}]
            dirs = sorted(set(dirs), key=len)
            report(40, "Copiando al destino de restauración")
            made = rf.run(lambda a: a.make_dirs(dirs))
            created = True
            if not made.ok:
                raise fail(ErrorCode.PERMISSION_DENIED if made.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo crear la carpeta de restauración: {made.message}", "Revisa permisos y espacio libre.")
            if cancel_token is not None and cancel_token.is_cancelled():
                raise InterruptedError("Restauración cancelada por el usuario.")
            copied = rf.run(lambda a: a.copy_files([(by_path[p].real, dst_paths[p]) for p in ordered], overwrite=False))
            if not copied.ok:
                raise fail(ErrorCode.PERMISSION_DENIED if copied.code == "denied" else ErrorCode.COMMAND_FAILED,
                           f"No se pudo copiar el contenido: {copied.message}", "Revisa permisos y espacio libre.")
            report(60, "Comprobando lo restaurado (SHA-256)")
            restored = rf.run(lambda a: a.file_hashes(list(dst_paths.values())))

            # --- los originales de hoy (solo lectura)
            report(75, "Comparando con los originales actuales")
            originals = cls._original_hashes(rf, root, manifest, ordered)
            for rel in ordered:
                size, sha_manifest = manifest.rows.get(rel, (by_path[rel].size_b, None))
                item = RestoreItem(path=rel, size_b=src_hash[by_path[rel].real].size_b or size, sha_manifest=sha_manifest,
                                   sha_backup=src_hash[by_path[rel].real].sha256, sha_restored=restored[dst_paths[rel]].sha256,
                                   in_manifest=rel in manifest.rows)
                state, digest = originals.get(rel, ("no comparado", None))
                item.original, item.sha_original = state, digest
                if state == "existe":
                    item.original = "igual" if digest and digest == item.sha_restored else "modificado"
                payload.items.append(item)

            # --- evidencia de la comparación
            report(88, "Guardando la comparación")
            try:
                text = build_comparison(payload, student_id)
                with rf.sftp().open(rf.sftp_path(rf.join(target, COMPARISON_NAME)), "wb") as handle:
                    handle.write(text.encode("utf-8"))
                listed = rf.resolve_dir(root, [*RESTORE_PARENT, name]).find(COMPARISON_NAME)
                payload.comparison_written = listed is not None and listed.kind == EntryKind.FILE
            except Exception as exc:  # noqa: BLE001 - es evidencia: se informa, no se oculta
                payload.notes.append(f"No se pudo escribir {COMPARISON_NAME}: {translate_sftp_error(exc, device.name).info.user_message}")
            payload.verified = (not payload.mismatches and not payload.missing and payload.comparison_written)
            if payload.mismatches:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                raise fail(ErrorCode.COMMAND_FAILED, f"{len(payload.mismatches)} archivo(s) restaurados no coinciden con el respaldo.",
                           "No uses esa carpeta restaurada; el respaldo puede estar dañado.",
                           ", ".join(m.path for m in payload.mismatches[:3]))
            payload.outcome = FileOutcome.COMPLETED
            row = activity_log.build_row(
                session_id, timer.operation_id, student_id, device.name, "Restaurar respaldo",
                f"{BACKUP_FOLDER}/{backup_name}", payload.restore_rel, "ok" if payload.verified else "advertencia", "",
                f"{len(payload.items)} archivos, integridad verificada")
            if not activity_log.append_remote(rf, root, row):
                payload.notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            if payload.missing:
                payload.notes.append(f"{len(payload.missing)} archivo(s) del manifiesto faltan en el respaldo.")
            report(100, "Restauración completada")
            status = Status.OK if payload.verified else Status.WARNING
            return timer.done(payload, status=status, executed=True, verified=payload.verified, notes=payload.notes)
        except Exception as raw:  # noqa: BLE001
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            if created:
                payload.notes.append(f"La carpeta «{payload.restore_rel}» quedó incompleta: no la uses.")
            if payload.outcome != FileOutcome.INTEGRITY_FAILED:
                payload.outcome = FileOutcome.CANCELLED if exc.cancelled else FileOutcome.FAILED
            return timer.failed(exc, payload, notes=payload.notes)
        finally:
            rf.close()

    @staticmethod
    def _original_hashes(rf: RemoteFiles, root: str, manifest: Manifest, ordered: list[str]
                         ) -> dict[str, tuple[str, str | None]]:
        """Estado de los originales (solo lectura): («existe», sha) / («no existe», None) / («no comparado», None)."""
        parts = _origin_parts(manifest.origin)
        try:
            tree = walk_tree(rf, root, parts, MAX_DIRS, MAX_FILES * 4, skip_top={BACKUP_FOLDER} if not parts else None)
        except FileOpError:
            return {p: ("no existe", None) for p in ordered}      # la carpeta de origen ya no está
        real = {n.path: n.real for n in tree.nodes if n.kind == EntryKind.FILE and n.real}
        present = [p for p in ordered if p in real]
        hashes = rf.run(lambda a: a.file_hashes([real[p] for p in present])) if present else {}
        out: dict[str, tuple[str, str | None]] = {}
        for rel in ordered:
            if rel in real and hashes.get(real[rel]) and hashes[real[rel]].sha256:
                out[rel] = ("existe", hashes[real[rel]].sha256)
            elif tree.truncated and rel not in real:
                out[rel] = ("no comparado", None)
            else:
                out[rel] = ("no existe", None)
        return out


def _join(rf: RemoteFiles, base: str, relative: str) -> str:
    path = base
    for part in [p for p in relative.split("/") if p]:
        path = rf.join(path, part)
    return path
