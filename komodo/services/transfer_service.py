"""Acciones 22 (enviar) y 23 (descargar): transferencias SFTP medidas y con integridad comprobada.

Método elegido: SFTP sobre la misma sesión SSH (Linux) o SMB con respaldo PSRP (Windows); en ambos casos ya autenticada. OpenSSH lo trae
en Linux y en Windows; no hay que abrir otro puerto ni instalar nada. La suma SHA-256 del lado remoto se
calcula EN el equipo con una orden (no leyendo el archivo de vuelta), así que compara dos cálculos
independientes.

Un archivo nunca aparece con su nombre final hasta estar completo y verificado: se escribe en un temporal
(`.komodo-<op>.part`) y solo entonces se renombra. Un temporal es, por definición, un archivo incompleto.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from komodo.adapters.base import EntryKind, FileEntry
from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import (
    validate_path_segment,
    validate_relative_parts,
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
from komodo.services.transfer_metrics import TransferMonitor, TransferState

ACTION_SEND = 22
ACTION_RECEIVE = 23
CHUNK = 256 * 1024
LOCAL_FOLDER_NAME = "Recuperados"


def _check(cancel: CancelToken | None) -> None:
    if cancel is not None and cancel.is_cancelled():
        raise InterruptedError("Transferencia cancelada por el usuario.")


def _finish_metrics(payload: TransferResult, monitor: TransferMonitor) -> None:
    snap = monitor.snapshot()
    payload.transfer_s, payload.verify_s, payload.connect_s = snap.elapsed_s, snap.verify_s, snap.connect_s
    payload.speed_avg_bps = snap.speed_avg_bps
    payload.bytes_done = snap.done_bytes


def stream_to_file(rf: RemoteFiles, remote_path: str, size: int | None, temp: Path, monitor: TransferMonitor,
                   cancel_token: CancelToken | None) -> str:
    """Descarga `remote_path` por SFTP a `temp` midiendo bytes y calculando el SHA-256 de lo recibido."""
    digest = hashlib.sha256()
    monitor.start_transfer(size)
    with rf.sftp().open(rf.sftp_path(remote_path), "rb") as src, open(temp, "wb") as dst:
        if size:
            src.prefetch(size)
        while True:
            _check(cancel_token)
            chunk = src.read(CHUNK)
            if not chunk:
                break
            dst.write(chunk)
            digest.update(chunk)
            monitor.add_bytes(len(chunk))
        dst.flush()
        os.fsync(dst.fileno())
    return digest.hexdigest()


def _local_entry(path: Path) -> FileEntry:
    return FileEntry(name=path.name, kind=EntryKind.FILE, size_b=path.stat().st_size, modified=None)


class TransferService:
    # ------------------------------------------------------------------ Acción 22: enviar

    @classmethod
    def send_file(
        cls, device: Device, student_id: str, base_dir: str, relative: list[str], local_path: str,
        collision: Collision = Collision.ASK, monitor: TransferMonitor | None = None,
        session_id: str = "", cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_SEND, device.name)
        monitor = monitor or TransferMonitor()
        path = Path(local_path).expanduser()
        payload = TransferResult(direction="send", device=device.name, file_name=path.name,
                                 source=str(path), destination="", outcome=FileOutcome.FAILED)

        def invalid(message: str, step: str) -> OperationResult:
            monitor.set_state(TransferState.ERROR, message)
            return timer.invalid(message, step, payload)

        ok, msg = validate_student_id(student_id)
        if not ok:
            return invalid(msg, "Identifícate de nuevo.")
        ok, msg = validate_relative_parts(relative)
        if not ok:
            return invalid(msg, "Elige una carpeta de destino dentro de tu espacio.")
        if not path.is_file():
            return invalid("El archivo elegido no existe o no es un archivo regular.", "Elige otro archivo.")
        try:
            size = path.stat().st_size
            with open(path, "rb"):
                pass
        except OSError as exc:
            return invalid(f"No se puede leer el archivo elegido ({exc.strerror or 'sin permiso'}).",
                           "Comprueba los permisos del archivo local.")
        ok, msg = validate_path_segment(path.name)
        if not ok:
            return invalid(f"El nombre del archivo no sirve como nombre remoto: {msg}",
                           "Renombra el archivo antes de enviarlo.")
        payload.size_b = size
        root = remote_root(base_dir, student_id, device.os_kind)
        monitor.describe(path.name, str(path), f"{device.name}:{'/'.join([student_id, *relative])}", size)
        monitor.set_state(TransferState.CONNECTING, "Comprobando el destino")
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            monitor.set_state(TransferState.ERROR, exc.info.user_message)
            return timer.failed(exc, payload)
        temp = ""
        try:
            _check(cancel_token)
            target_dir = rf.resolve_dir(root, relative)
            final_name, overwrite = path.name, False
            clash = target_dir.find(path.name)
            if clash is not None:
                if clash.kind != EntryKind.FILE:
                    raise fail(ErrorCode.INVALID_INPUT,
                               f"En el destino ya hay un elemento «{clash.name}» que no es un archivo.",
                               "Renombra el archivo local o elige otra carpeta; no se envió nada.")
                payload.existing = clash
                payload.suggested_name = unique_name(path.name, target_dir.names(), rf.is_windows)
                if collision == Collision.ASK:
                    payload.outcome = FileOutcome.NEEDS_DECISION
                    monitor.set_state(TransferState.CANCELLED, "Falta decidir qué hacer con el nombre repetido.")
                    return timer.done(payload, executed=False,
                                      notes=["No se envió nada: el nombre ya existe en el destino."])
                if collision == Collision.RENAME:
                    final_name, payload.renamed = payload.suggested_name, True
                else:
                    overwrite, payload.overwritten = True, True
            payload.final_name = final_name
            final_path = rf.join(target_dir.real, final_name)
            payload.destination = final_path
            temp = rf.join(target_dir.real, f".komodo-{timer.operation_id}.part")
            digest = hashlib.sha256()
            sftp = rf.sftp()
            monitor.start_transfer(size)
            with open(path, "rb") as src, sftp.open(rf.sftp_path(temp), "wb") as dst:
                dst.set_pipelined(True)
                while True:
                    _check(cancel_token)
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
                    digest.update(chunk)
                    monitor.add_bytes(len(chunk))
            payload.sha_source = digest.hexdigest()
            monitor.set_state(TransferState.VERIFYING, "Comparando sumas SHA-256")
            remote_size = sftp.stat(rf.sftp_path(temp)).st_size
            sent = monitor.snapshot().done_bytes
            if remote_size != sent:
                raise fail(ErrorCode.COMMAND_FAILED,
                           f"El equipo recibió {remote_size} de {sent} bytes: la transferencia quedó incompleta.",
                           "Vuelve a enviar el archivo.")
            remote = rf.hash_of(temp)
            payload.sha_destination = remote.sha256
            if remote.sha256 != payload.sha_source:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                raise fail(ErrorCode.COMMAND_FAILED,
                           "La suma SHA-256 del equipo no coincide con la del archivo local.",
                           "El archivo no se dejó en el destino. Vuelve a enviarlo.",
                           f"local {payload.sha_source} remoto {remote.sha256}")
            moved = rf.run(lambda a: a.move_file(temp, final_path, overwrite=overwrite))
            if not moved.ok:
                raise fail(ErrorCode.COMMAND_FAILED,
                           f"El archivo llegó completo pero no se pudo dejar con su nombre final: {moved.message}",
                           "Se intentará borrar el temporal; vuelve a enviarlo.")
            temp = ""
            placed = rf.resolve_dir(root, relative).find(final_name)
            if placed is None or placed.size_b != sent:
                raise fail(ErrorCode.COMMAND_FAILED, "El archivo no aparece completo en el listado del destino.",
                           "Actualiza el listado y comprueba el equipo.")
            payload.verified = True
            payload.outcome = FileOutcome.COMPLETED
            monitor.set_state(TransferState.COMPLETED, "Transferencia completada y verificada")
            _finish_metrics(payload, monitor)
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name, "Enviar archivo",
                                         str(path), final_path, "ok", "", f"sha256 {payload.sha_source}")
            payload.remote_logged = activity_log.append_remote(rf, root, row)
            if not payload.remote_logged:
                payload.notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            return timer.done(payload, executed=True, verified=True, notes=payload.notes)
        except Exception as raw:  # cualquier fallo se traduce y se limpian los temporales
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            if temp and not rf.remove_quietly(temp):
                payload.partial_left = temp
                payload.notes.append(f"Quedó un archivo incompleto sin borrar en el equipo: {temp}")
            elif temp:
                payload.notes.append("El archivo incompleto se descartó del destino.")
            if payload.outcome != FileOutcome.INTEGRITY_FAILED:
                payload.outcome = FileOutcome.CANCELLED if exc.cancelled else FileOutcome.FAILED
            monitor.set_state(TransferState.CANCELLED if exc.cancelled else TransferState.ERROR, exc.info.user_message)
            _finish_metrics(payload, monitor)
            return timer.failed(exc, payload, notes=payload.notes)
        finally:
            rf.close()

    # ------------------------------------------------------------------ Acción 23: descargar

    @classmethod
    def receive_file(
        cls, device: Device, student_id: str, base_dir: str, relative: list[str], name: str, local_base: str,
        collision: Collision = Collision.ASK, monitor: TransferMonitor | None = None,
        session_id: str = "", cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_RECEIVE, device.name)
        monitor = monitor or TransferMonitor()
        payload = TransferResult(direction="receive", device=device.name, file_name=name,
                                 source="", destination="", outcome=FileOutcome.FAILED)

        def invalid(message: str, step: str) -> OperationResult:
            monitor.set_state(TransferState.ERROR, message)
            return timer.invalid(message, step, payload)

        ok, msg = validate_student_id(student_id)
        if not ok:
            return invalid(msg, "Identifícate de nuevo.")
        ok, msg = validate_relative_parts(relative)
        if ok:
            ok, msg = validate_path_segment(name)
        if not ok:
            return invalid(msg, "Elige un archivo de la lista de tu carpeta.")
        student_dir = Path(local_base).expanduser() / student_id
        if not student_dir.is_dir():
            return invalid("La carpeta local del estudiante no existe.",
                           "Prepara la carpeta en esta computadora (Equipos y conexiones → Preparar carpeta).")
        local_dir = student_dir / LOCAL_FOLDER_NAME
        if local_dir.is_symlink():
            return invalid("«Recuperados» es un enlace: no se descarga a través de enlaces.",
                           "Reemplaza «Recuperados» por una carpeta normal.")
        root = remote_root(base_dir, student_id, device.os_kind)
        monitor.describe(name, f"{device.name}:{'/'.join([*relative, name])}", str(local_dir / name), None)
        monitor.set_state(TransferState.CONNECTING, "Comprobando el origen")
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            monitor.set_state(TransferState.ERROR, exc.info.user_message)
            return timer.failed(exc, payload)
        temp: Path | None = None
        try:
            _check(cancel_token)
            src_dir = rf.resolve_dir(root, relative)
            entry = src_dir.find(name)
            if entry is None:
                raise fail(ErrorCode.INVALID_INPUT, f"«{name}» no existe en el equipo.", "Actualiza el listado.")
            if entry.kind != EntryKind.FILE:
                kind = "un enlace (no se sigue)" if entry.kind == EntryKind.SYMLINK else "una carpeta"
                raise fail(ErrorCode.INVALID_INPUT, f"«{name}» es {kind}; solo se descargan archivos.",
                           "Elige un archivo regular.")
            remote_path = rf.join(src_dir.real, entry.name)
            payload.source = remote_path
            local_dir.mkdir(exist_ok=True)
            final_name, overwrite = entry.name, False
            final_path = local_dir / final_name
            if final_path.exists() or final_path.is_symlink():
                if not final_path.is_file() or final_path.is_symlink():
                    raise fail(ErrorCode.INVALID_INPUT, f"En «Recuperados» ya hay un elemento «{final_name}» que no es un archivo.",
                               "Elige otra carpeta o renómbralo; no se descargó nada.", executed=False)
                payload.existing = _local_entry(final_path)
                payload.suggested_name = unique_name(final_name, set(os.listdir(local_dir)), os.name == "nt")
                if collision == Collision.ASK:
                    payload.outcome = FileOutcome.NEEDS_DECISION
                    monitor.set_state(TransferState.CANCELLED, "Falta decidir qué hacer con el nombre repetido.")
                    return timer.done(payload, executed=False,
                                      notes=["No se descargó nada: el nombre ya existe en Recuperados."])
                if collision == Collision.RENAME:
                    final_name, payload.renamed = payload.suggested_name, True
                    final_path = local_dir / final_name
                else:
                    overwrite, payload.overwritten = True, True
            payload.final_name, payload.destination = final_name, str(final_path)
            # Suma del origen: se calcula EN el equipo antes de transferir (queda registrada)
            expected = rf.hash_of(remote_path)
            payload.sha_source, payload.size_b = expected.sha256, expected.size_b
            monitor.describe(final_name, f"{device.name}:{remote_path}", str(final_path), expected.size_b)
            temp = local_dir / f".komodo-{timer.operation_id}.part"
            sha_received = stream_to_file(rf, remote_path, expected.size_b, temp, monitor, cancel_token)
            monitor.set_state(TransferState.VERIFYING, "Comparando sumas SHA-256")
            received = monitor.snapshot().done_bytes
            payload.sha_destination = sha_received
            if received != expected.size_b:
                raise fail(ErrorCode.COMMAND_FAILED,
                           f"Se recibieron {received} de {expected.size_b} bytes: el archivo quedó incompleto.",
                           "Se descartó lo recibido. Vuelve a descargarlo.")
            if payload.sha_destination != expected.sha256:
                payload.outcome = FileOutcome.INTEGRITY_FAILED
                raise fail(ErrorCode.COMMAND_FAILED,
                           "La suma SHA-256 del archivo recibido no coincide con la del equipo.",
                           "Se descartó lo recibido. Vuelve a descargarlo.",
                           f"equipo {expected.sha256} local {payload.sha_destination}")
            if overwrite:
                os.replace(temp, final_path)
            else:
                if final_path.exists():
                    raise fail(ErrorCode.INVALID_INPUT, f"«{final_name}» apareció mientras se descargaba.",
                               "Vuelve a intentarlo.")
                os.rename(temp, final_path)
            temp = None
            payload.verified = True
            payload.outcome = FileOutcome.COMPLETED
            monitor.set_state(TransferState.COMPLETED, "Descarga completada y verificada")
            _finish_metrics(payload, monitor)
            row = activity_log.build_row(session_id, timer.operation_id, student_id, device.name,
                                         "Descargar archivo", remote_path, str(final_path), "ok", "",
                                         f"sha256 {expected.sha256}")
            payload.remote_logged = activity_log.append_remote(rf, root, row)
            if not payload.remote_logged:
                payload.notes.append("No se pudo anotar la operación en actividad.csv del equipo.")
            return timer.done(payload, executed=True, verified=True, notes=payload.notes)
        except Exception as raw:  # cualquier fallo se traduce y se limpian los temporales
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
            status_note = payload.notes
            res = timer.failed(exc, payload, notes=status_note)
            if res.status == Status.ERROR and exc.cancelled:
                res.status = Status.CANCELLED
            return res
        finally:
            rf.close()
