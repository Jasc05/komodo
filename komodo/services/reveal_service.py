"""Acción 31: recuperar un archivo desde una ruta revelada por el docente (solo BOSGAME, solo lectura).

Excepción acotada a la regla «solo el espacio del estudiante»: la carpeta de origen NO está fija en el
código; el docente la entrega el día de la evaluación y el estudiante la escribe o pega. Por eso:
  * Solo funciona con el equipo autorizado (`REVEAL_DEVICE_ID`, BOSGAME/Windows) y solo LEE: nunca se
    crea, modifica ni borra nada en la ruta revelada (la anotación de evidencia va a la carpeta del
    estudiante de ese mismo equipo).
  * La ruta se valida (unidad con letra, sin red, sin comodines ni «..») y se interpreta EN el equipo.
  * No se sigue ningún enlace/punto de reanálisis: se lista pero no se descarga.
  * El archivo se descarga con los mismos indicadores y la misma verificación SHA-256 que la acción 23, y se
    vuelve a calcular la suma del original para demostrar que se conservó intacto.
"""

from __future__ import annotations

import os
from pathlib import Path

from komodo.adapters.base import EntryKind, FolderListing
from komodo.config.constants import (
    REVEAL_DEVICE_ID,
    REVEAL_DEVICE_NAMES,
    SMB_SHARE_EVAL,
    SMB_SHARE_LAB,
)
from komodo.core.models import Device, OSKind
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import (
    is_unc_or_share_path,
    validate_path_segment,
    validate_reveal_path,
    validate_student_id,
)
from komodo.services import activity_log
from komodo.services.file_explorer_service import remote_root
from komodo.services.file_models import Collision, FileOutcome, TransferResult
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    fail,
    translate_sftp_error,
    unique_name,
)
from komodo.services.session_manager import SessionManager
from komodo.services.transfer_metrics import TransferMonitor, TransferState
from komodo.services.transfer_service import (
    LOCAL_FOLDER_NAME,
    _check,
    _finish_metrics,
    _local_entry,
    stream_to_file,
)

ACTION_REVEAL = 31


def is_reveal_device(device: Device) -> bool:
    if device.os_kind != OSKind.WINDOWS:
        return False
    names = {n.casefold() for n in REVEAL_DEVICE_NAMES}
    return device.id.casefold() in names or device.name.casefold() in names


def _share_context(device: Device) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(equipos autorizados, recursos compartidos conocidos) para validar rutas UNC o relativas a un recurso."""
    session = SessionManager.instance().get_session(device.id)
    files = getattr(session, "files", None)
    shares = tuple(files.shares.shares) if files is not None else (SMB_SHARE_EVAL, SMB_SHARE_LAB)
    return (device.ip, device.name), shares


def resolve_origin(device: Device, folder: str) -> tuple[bool, str, str, str]:
    """Carpeta que escribió el estudiante → (ok, mensaje, ruta mostrada, ruta local en BOSGAME).

    La ruta se interpreta en BOSGAME: una letra de unidad se usa tal cual; `\\\\equipo\\Recurso\\x` o `Recurso\\x`
    se convierten a la carpeta local que ese recurso SMB publica.
    """
    hosts, shares = _share_context(device)
    ok, msg, shown = validate_reveal_path(folder, hosts, shares)
    if not ok:
        return False, msg, "", ""
    if not is_unc_or_share_path(shown):
        return True, "", shown, shown
    session = SessionManager.instance().get_session(device.id)
    files = getattr(session, "files", None)
    local = files.shares.to_local(shown) if files is not None else None
    if not local:
        return False, (
            "No se pudo traducir esa ruta de red a una carpeta de BOSGAME: el recurso compartido no se reconoció."
        ), "", ""
    return True, "", shown, local


def _join_win(folder: str, name: str) -> str:
    return folder.rstrip("\\") + "\\" + name


def _unusable(device: Device, timer: OpTimer, payload: object) -> OperationResult | None:
    if not is_reveal_device(device):
        return timer.invalid(
            f"Esta acción solo se permite en el equipo autorizado ({REVEAL_DEVICE_ID.upper()}); «{device.name}» no lo es.",
            "Activa BOSGAME en Equipos y conexiones.", payload)
    return None


class RevealService:
    # ------------------------------------------------------------------ listar (solo lectura)

    @classmethod
    def list_folder(cls, device: Device, folder: str, cancel_token: CancelToken | None = None) -> OperationResult:
        timer = OpTimer(ACTION_REVEAL, device.name)
        payload = FolderListing(path=folder)
        refused = _unusable(device, timer, payload)
        if refused is not None:
            return refused
        ok, msg, shown, path = resolve_origin(device, folder)
        if not ok:
            return timer.invalid(msg, "Copia la ruta exactamente como la entregó el docente.", payload)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        try:
            listing = rf.run(lambda a: a.list_reveal(path))
            payload = listing
            if listing.blocked:
                code = ErrorCode.PERMISSION_DENIED if listing.blocked_code == "denied" else ErrorCode.INVALID_INPUT
                raise fail(code, listing.blocked, "Revisa la ruta con el docente; no se modificó nada.", f"ruta: {path}")
            notes = ["Listado de solo lectura de la ruta revelada: no se modificó nada en el equipo."]
            if path != shown:
                notes.append(f"La ruta «{shown}» se interpretó en {device.name} como «{path}».")
            if listing.truncated:
                notes.append("La carpeta tiene más elementos de los que se muestran.")
            return timer.done(listing, executed=True, verified=True, notes=notes)
        except FileOpError as exc:
            return timer.failed(exc, payload)
        except Exception as raw:  # noqa: BLE001
            return timer.failed(translate_sftp_error(raw, device.name), payload)
        finally:
            rf.close()

    # ------------------------------------------------------------------ descargar

    @classmethod
    def download(
        cls, device: Device, student_id: str, base_dir: str, folder: str, name: str, local_base: str,
        collision: Collision = Collision.ASK, monitor: TransferMonitor | None = None,
        session_id: str = "", cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_REVEAL, device.name)
        monitor = monitor or TransferMonitor()
        payload = TransferResult(direction="reveal", device=device.name, file_name=name, source="", destination="",
                                 outcome=FileOutcome.FAILED)

        def invalid(message: str, step: str) -> OperationResult:
            monitor.set_state(TransferState.ERROR, message)
            return timer.invalid(message, step, payload)

        refused = _unusable(device, timer, payload)
        if refused is not None:
            monitor.set_state(TransferState.ERROR, refused.error.user_message if refused.error else "")
            return refused
        ok, msg = validate_student_id(student_id)
        if ok:
            ok, msg = validate_path_segment(name)
        path = shown = ""
        if ok:
            ok, msg, shown, path = resolve_origin(device, folder)
        if not ok:
            return invalid(msg, "Revisa la ruta y elige un archivo de la lista.")
        payload.origin_folder = shown
        student_dir = Path(local_base).expanduser() / student_id
        if not student_dir.is_dir():
            return invalid("La carpeta local del estudiante no existe.",
                           "Prepara la carpeta en esta computadora (Equipos y conexiones → Preparar carpeta).")
        local_dir = student_dir / LOCAL_FOLDER_NAME
        if local_dir.is_symlink():
            return invalid("«Recuperados» es un enlace: no se descarga a través de enlaces.",
                           "Reemplaza «Recuperados» por una carpeta normal.")
        root = remote_root(base_dir, student_id, device.os_kind)
        monitor.describe(name, f"{device.name}:{_join_win(path, name)}", str(local_dir / name), None)
        monitor.set_state(TransferState.CONNECTING, "Comprobando el origen")
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            monitor.set_state(TransferState.ERROR, exc.info.user_message)
            return timer.failed(exc, payload)
        temp: Path | None = None
        try:
            _check(cancel_token)
            listing = rf.run(lambda a: a.list_reveal(path))
            if listing.blocked:
                code = ErrorCode.PERMISSION_DENIED if listing.blocked_code == "denied" else ErrorCode.INVALID_INPUT
                raise fail(code, listing.blocked, "Revisa la ruta con el docente; no se descargó nada.", f"ruta: {path}",
                           executed=False)
            entry = next((e for e in listing.entries if e.name.casefold() == name.casefold()), None)
            if entry is None:
                raise fail(ErrorCode.INVALID_INPUT, f"«{name}» no está en esa carpeta.", "Actualiza el listado.", executed=False)
            if entry.kind != EntryKind.FILE:
                kind = "un enlace (no se sigue)" if entry.kind == EntryKind.SYMLINK else "una carpeta"
                raise fail(ErrorCode.INVALID_INPUT, f"«{entry.name}» es {kind}; solo se descargan archivos.",
                           "Elige un archivo regular.", executed=False)
            remote_path = _join_win(listing.path or path, entry.name)
            payload.source = remote_path
            local_dir.mkdir(exist_ok=True)
            final_name, overwrite = entry.name, False
            final_path = local_dir / final_name
            if final_path.exists() or final_path.is_symlink():
                if not final_path.is_file() or final_path.is_symlink():
                    raise fail(ErrorCode.INVALID_INPUT, f"En «Recuperados» ya hay un elemento «{final_name}» que no es un archivo.",
                               "Renómbralo; no se descargó nada.", executed=False)
                payload.existing = _local_entry(final_path)
                payload.suggested_name = unique_name(final_name, set(os.listdir(local_dir)), os.name == "nt")
                if collision == Collision.ASK:
                    payload.outcome = FileOutcome.NEEDS_DECISION
                    monitor.set_state(TransferState.CANCELLED, "Falta decidir qué hacer con el nombre repetido.")
                    return timer.done(payload, executed=False, notes=["No se descargó nada: el nombre ya existe en Recuperados."])
                if collision == Collision.RENAME:
                    final_name, payload.renamed = payload.suggested_name, True
                    final_path = local_dir / final_name
                else:
                    overwrite, payload.overwritten = True, True
            payload.final_name, payload.destination = final_name, str(final_path)
            expected = rf.hash_of(remote_path)
            payload.sha_source, payload.size_b = expected.sha256, expected.size_b
            monitor.describe(final_name, f"{device.name}:{remote_path}", str(final_path), expected.size_b)
            temp = local_dir / f".komodo-{timer.operation_id}.part"
            sha_received = stream_to_file(rf, remote_path, expected.size_b, temp, monitor, cancel_token)
            monitor.set_state(TransferState.VERIFYING, "Comparando sumas SHA-256")
            received = monitor.snapshot().done_bytes
            payload.sha_destination = sha_received
            if received != expected.size_b:
                raise fail(ErrorCode.COMMAND_FAILED, f"Se recibieron {received} de {expected.size_b} bytes: el archivo quedó incompleto.",
                           "Se descartó lo recibido. Vuelve a descargarlo.")
            if payload.sha_destination != expected.sha256:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                raise fail(ErrorCode.COMMAND_FAILED, "La suma SHA-256 del archivo recibido no coincide con la del equipo.",
                           "Se descartó lo recibido. Vuelve a descargarlo.",
                           f"equipo {expected.sha256} local {payload.sha_destination}")
            if overwrite:
                os.replace(temp, final_path)
            else:
                if final_path.exists():
                    raise fail(ErrorCode.INVALID_INPUT, f"«{final_name}» apareció mientras se descargaba.", "Vuelve a intentarlo.")
                os.rename(temp, final_path)
            temp = None
            payload.verified = True
            payload.outcome = FileOutcome.COMPLETED
            # el original debe seguir igual: se calcula la suma otra vez
            try:
                again = rf.hash_of(remote_path)
                payload.original_kept = again.sha256 == expected.sha256 and again.size_b == expected.size_b
            except FileOpError:
                payload.original_kept = None
                payload.notes.append("No se pudo volver a comprobar el original después de la descarga.")
            if payload.original_kept is False:
                payload.notes.append("El original cambió mientras se descargaba (otra persona lo modificó); la copia es la del instante inicial.")
            monitor.set_state(TransferState.COMPLETED, "Descarga completada y verificada")
            _finish_metrics(payload, monitor)
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name,
                                         "Recuperar desde ruta revelada", remote_path, str(final_path), "ok", "",
                                         f"sha256 {expected.sha256}; {expected.size_b} bytes; {payload.transfer_s:.2f} s")
            payload.remote_logged = activity_log.append_remote(rf, root, row)
            if not payload.remote_logged:
                payload.notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            return timer.done(payload, executed=True, verified=True, notes=payload.notes)
        except Exception as raw:  # noqa: BLE001
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                    payload.notes.append("El archivo incompleto se descartó: no se dejó en Recuperados.")
                except OSError:
                    payload.partial_left = str(temp)
                    payload.notes.append(f"No se pudo borrar el archivo incompleto: {temp}")
            if payload.outcome != FileOutcome.INTEGRITY_FAILED:
                payload.outcome = FileOutcome.CANCELLED if exc.cancelled else FileOutcome.FAILED
            monitor.set_state(TransferState.CANCELLED if exc.cancelled else TransferState.ERROR, exc.info.user_message)
            _finish_metrics(payload, monitor)
            res = timer.failed(exc, payload, notes=payload.notes)
            if res.status == Status.ERROR and exc.cancelled:
                res.status = Status.CANCELLED
            return res
        finally:
            rf.close()

