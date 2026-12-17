"""Acciones 27 (analizar «Temporales») y 28 (limpiar lo seleccionado) del espacio del estudiante.

Reglas de seguridad:
  * Solo se examina `<espacio del estudiante>/Temporales`; jamás otra carpeta ni la propia «Temporales».
  * El análisis (27) NO modifica nada. La limpieza (28) borra únicamente lo que el estudiante marcó y
    confirmó, y antes REVALIDA cada ruta contra un recorrido nuevo: debe seguir existiendo, tener el mismo
    tipo y el mismo tamaño que vio al analizar, y no ser un enlace.
  * Los archivos se borran uno a uno con `rm -f` / `[IO.File]::Delete`; las carpetas solo si quedaron
    vacías (`rmdir`), nunca de forma recursiva.
  * El espacio liberado se MIDE: tamaño de «Temporales» antes y después del borrado.
"""

from __future__ import annotations

import time

from komodo.adapters.base import EntryKind
from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_relative_parts, validate_student_id
from komodo.services import activity_log
from komodo.services.file_explorer_service import remote_root
from komodo.services.file_models import CleanupResult, TempAnalysis, TempFailure, TempItem
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    fail,
    translate_sftp_error,
)
from komodo.services.remote_tree import Tree, walk_tree

ACTION_ANALYZE = 27
ACTION_CLEAN = 28
TEMP_FOLDER = "Temporales"
MAX_NODES = 500
MAX_DIRS = 80
MAX_SELECTED = 500

REASONS = {
    "not-found": "ya no existe",
    "link": "es un enlace: no se toca",
    "not-file": "ya no es un archivo",
    "not-dir": "ya no es una carpeta",
    "not-empty": "la carpeta no está vacía (quedaron elementos sin seleccionar o sin borrar)",
    "denied": "el sistema negó el permiso",
    "error": "el sistema no pudo borrarlo",
}


def _items_of(tree: Tree) -> list[TempItem]:
    return [TempItem(path=n.path, kind=n.kind, size_b=n.size_b if n.kind == EntryKind.FILE else 0,
                     modified=n.modified, deletable=not n.problem and n.kind in (EntryKind.FILE, EntryKind.FOLDER),
                     reason=n.problem) for n in tree.nodes]


def _check(student_id: str) -> str | None:
    ok, msg = validate_student_id(student_id)
    return None if ok else msg


class TempService:
    # ------------------------------------------------------------------ Acción 27

    @classmethod
    def analyze(cls, device: Device, student_id: str, base_dir: str, session_id: str = "",
                cancel_token: CancelToken | None = None) -> OperationResult:
        timer = OpTimer(ACTION_ANALYZE, device.name)
        payload = TempAnalysis(device=device.name)
        problem = _check(student_id)
        if problem:
            return timer.invalid(problem, "Identifícate de nuevo.", payload)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        try:
            tree = walk_tree(rf, root, [TEMP_FOLDER], MAX_DIRS, MAX_NODES, cancel_token)
            payload.real_path = tree.base_real
            payload.items = _items_of(tree)
            payload.truncated = tree.truncated
            payload.collected_at = time.strftime("%H:%M:%S")
            notes = ["Análisis de solo lectura: no se modificó ningún elemento."]
            if tree.truncated:
                notes.append(f"Se muestran los primeros {MAX_NODES} elementos; hay más en «Temporales».")
            skipped = [i for i in payload.items if not i.deletable]
            if skipped:
                notes.append(f"{len(skipped)} elemento(s) no se pueden borrar desde KOMODO (enlaces o nombres no permitidos).")
            payload.notes = notes
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name,
                                         "Analizar temporales", TEMP_FOLDER, "", "ok", "",
                                         f"{len(payload.files)} archivos, {payload.total_bytes} bytes; sin cambios")
            if not activity_log.append_remote(rf, root, row):
                notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            return timer.done(payload, executed=True, verified=True, notes=notes)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        except Exception as raw:  # noqa: BLE001
            return timer.failed(translate_sftp_error(raw, device.name), payload)
        finally:
            rf.close()

    # ------------------------------------------------------------------ Acción 28

    @classmethod
    def cleanup(cls, device: Device, student_id: str, base_dir: str, selected: list[TempItem],
                session_id: str = "", cancel_token: CancelToken | None = None) -> OperationResult:
        timer = OpTimer(ACTION_CLEAN, device.name)
        payload = CleanupResult(device=device.name, requested=len(selected))
        problem = _check(student_id)
        if not problem and not selected:
            problem = "No hay ningún elemento seleccionado."
        if not problem and len(selected) > MAX_SELECTED:
            problem = f"Se pueden limpiar hasta {MAX_SELECTED} elementos por vez."
        if not problem:
            for item in selected:
                ok, msg = validate_relative_parts(item.path.split("/"))
                if not ok:
                    problem = f"Ruta no válida «{item.path}»: {msg}"
                    break
        if problem:
            return timer.invalid(problem, "Analiza «Temporales» y marca los elementos que quieras borrar.", payload)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        try:
            # --- 1. revalidar contra un recorrido NUEVO
            before = walk_tree(rf, root, [TEMP_FOLDER], MAX_DIRS, MAX_NODES, cancel_token)
            by_path = {n.path: n for n in before.nodes}
            payload.bytes_before = sum(n.size_b for n in before.nodes if n.kind == EntryKind.FILE)
            payload.files_before = sum(1 for n in before.nodes if n.kind == EntryKind.FILE)
            valid: list[tuple[TempItem, str]] = []
            for item in selected:
                node = by_path.get(item.path)
                if node is None:
                    payload.skipped.append(TempFailure(item.path, "ya no existe: no se borró"))
                elif node.problem or node.kind not in (EntryKind.FILE, EntryKind.FOLDER):
                    payload.skipped.append(TempFailure(item.path, node.problem or "tipo no permitido"))
                elif node.kind != item.kind:
                    payload.skipped.append(TempFailure(item.path, "cambió de tipo desde el análisis"))
                elif node.kind == EntryKind.FILE and node.size_b != item.size_b:
                    payload.skipped.append(TempFailure(item.path, "cambió de tamaño desde el análisis"))
                else:
                    valid.append((item, node.real))
            # archivos primero; carpetas de la más profunda a la más superficial
            valid.sort(key=lambda p: (p[0].kind != EntryKind.FILE, -p[0].path.count("/")))
            requests = [("f" if i.kind == EntryKind.FILE else "d", real) for i, real in valid]
            path_of = {real: item for item, real in valid}
            payload.command = "rm -f / rmdir (Linux) · [IO.File]::Delete / [IO.Directory]::Delete (Windows)"
            # --- 2. borrar por lotes
            outcomes: dict[str, tuple[bool, str | None]] = {}
            for start in range(0, len(requests), 20):
                if cancel_token is not None and cancel_token.is_cancelled():
                    raise InterruptedError("Limpieza cancelada por el usuario.")
                chunk = requests[start:start + 20]
                res = rf.run(lambda a, c=chunk: a.delete_paths(c))
                for path, result in res.items():
                    outcomes[path] = (result.ok, result.error)
            # --- 3. medir otra vez y confirmar de verdad
            after = walk_tree(rf, root, [TEMP_FOLDER], MAX_DIRS, MAX_NODES)
            still = {n.path for n in after.nodes}
            payload.bytes_after = sum(n.size_b for n in after.nodes if n.kind == EntryKind.FILE)
            payload.files_after = sum(1 for n in after.nodes if n.kind == EntryKind.FILE)
            payload.collected_at = time.strftime("%H:%M:%S")
            for real, item in path_of.items():
                ok, why = outcomes.get(real, (False, "error"))
                if ok and item.path not in still:
                    payload.deleted.append(item.path)
                    if item.kind == EntryKind.FILE:
                        payload.reported_deleted_bytes += item.size_b
                elif ok:
                    payload.failed.append(TempFailure(item.path, "el equipo dijo que lo borró, pero sigue presente"))
                else:
                    payload.failed.append(TempFailure(item.path, REASONS.get(why or "error", why or "error")))
            notes = [f"Espacio liberado medido en «Temporales»: {payload.freed_bytes} bytes "
                     f"({payload.bytes_before} → {payload.bytes_after})."]
            if payload.skipped:
                notes.append(f"{len(payload.skipped)} elemento(s) no se tocaron porque ya no coincidían con el análisis.")
            if payload.failed:
                notes.append(f"{len(payload.failed)} elemento(s) no se pudieron borrar.")
            result_txt = "ok" if payload.all_ok else "parcial"
            row = activity_log.build_row(
                session_id, timer.operation_id, student_id, device.name, "Limpiar temporales", TEMP_FOLDER, "",
                result_txt, "" if payload.all_ok else f"{len(payload.failed) + len(payload.skipped)} sin borrar",
                f"{len(payload.deleted)} borrados, {payload.freed_bytes} bytes liberados")
            if not activity_log.append_remote(rf, root, row):
                notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            if not payload.deleted:
                raise fail(ErrorCode.COMMAND_FAILED, "No se borró ningún elemento.",
                           "Revisa los motivos de cada elemento y vuelve a analizar.")
            status = Status.OK if payload.all_ok else Status.WARNING
            return timer.done(payload, status=status, executed=True, verified=payload.all_ok, notes=notes)
        except Exception as raw:  # noqa: BLE001
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            return timer.failed(exc, payload, notes=[])
        finally:
            rf.close()
