"""Base común de las acciones 21 a 25: sesión SSH + SFTP, ruta efectiva segura y resultados.

Reglas de seguridad que se aplican aquí y no en cada acción:
  * Toda ruta remota sale de `list_folder`, que resuelve la ruta REAL y rechaza lo que quede fuera de
    la carpeta del estudiante (enlaces, «..»). Los nombres que se añaden se validan por separado.
  * La sesión (`session.lock`) solo se retiene durante cada orden corta; una transferencia larga usa
    su propio canal SFTP y no bloquea las demás consultas del mismo equipo.
"""

from __future__ import annotations

import socket
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import paramiko

from komodo.adapters.base import EntryKind, FileEntry, FileHash, FolderListing, OSAdapter
from komodo.adapters.factory import adapter_for
from komodo.core.errors import translate_exception
from komodo.core.models import Device, OSKind, SessionState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.services.session_manager import DeviceSession, SessionManager

T = TypeVar("T")


class FileOpError(Exception):
    """Fallo de una operación de archivos, ya traducido a un mensaje para el estudiante."""

    def __init__(self, info: ErrorInfo, executed: bool = True, cancelled: bool = False) -> None:
        super().__init__(info.user_message)
        self.info = info
        self.executed = executed
        self.cancelled = cancelled


def fail(code: ErrorCode, message: str, step: str, detail: str = "", executed: bool = True) -> FileOpError:
    return FileOpError(ErrorInfo(code, message, step, detail), executed=executed)


def translate_sftp_error(exc: Exception, target: str) -> FileOpError:
    """Errores de SFTP/E-S → mensaje claro. Un permiso negado o un disco lleno no son «sesión perdida»."""
    if isinstance(exc, InterruptedError):
        return FileOpError(translate_exception(exc, {"target": target}), cancelled=True)
    text = str(exc)
    low = text.lower()
    errno = getattr(exc, "errno", None)
    if isinstance(exc, PermissionError) or errno == 13 or "permission denied" in low:
        return fail(ErrorCode.PERMISSION_DENIED, f"{target} negó el permiso sobre esa ruta.",
                    "Revisa los permisos de la carpeta del estudiante en el equipo.", text)
    if errno == 28 or "no space" in low or "disk full" in low or "quota" in low:
        return fail(ErrorCode.COMMAND_FAILED, f"{target} no tiene espacio suficiente para el archivo.",
                    "Libera espacio en el destino o elige otro equipo.", text)
    if isinstance(exc, FileNotFoundError) or errno == 2 or "no such file" in low:
        return fail(ErrorCode.INVALID_INPUT, "La ruta pedida ya no existe.",
                    "Actualiza el listado e inténtalo de nuevo.", text)
    if type(exc).__module__.startswith(("smbprotocol", "smbclient", "pypsrp", "requests", "urllib3")):
        translated = translate_exception(exc, {"target": target})
        if translated.code in (ErrorCode.SESSION_LOST, ErrorCode.AUTH_FAILED, ErrorCode.NO_RESPONSE,
                               ErrorCode.CONNECTION_REFUSED):
            return fail(ErrorCode.SESSION_LOST, f"Se perdió la conexión con {target} durante la operación.",
                        "Vuelve a conectar el equipo; el archivo se considera incompleto.", text)
    if isinstance(exc, (EOFError, ConnectionError, TimeoutError, socket.timeout, paramiko.SSHException)):
        return fail(ErrorCode.SESSION_LOST, f"Se perdió la conexión con {target} durante la operación.",
                    "Vuelve a conectar el equipo; el archivo se considera incompleto.", text)
    if text.strip().lower() == "failure":   # respuesta genérica de SFTP ante un error de escritura
        return fail(ErrorCode.COMMAND_FAILED, f"{target} rechazó la escritura del archivo (puede faltar espacio o permisos).",
                    "Libera espacio o revisa los permisos del destino; el archivo incompleto se descarta.", text)
    if isinstance(exc, OSError):
        return fail(ErrorCode.COMMAND_FAILED, f"El equipo rechazó la operación sobre el archivo ({text or 'error de E/S'}).",
                    "Comprueba permisos y espacio libre en el destino.", text)
    return FileOpError(translate_exception(exc, {"target": target}))


def unique_name(name: str, taken: set[str], casefold: bool) -> str:
    """«informe.txt» → «informe (1).txt», «informe (2).txt»… hasta hallar un nombre libre."""
    used = {n.casefold() for n in taken} if casefold else set(taken)
    if (name.casefold() if casefold else name) not in used:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    counter = 1
    while True:
        candidate = f"{stem} ({counter}){ext}"
        if (candidate.casefold() if casefold else candidate) not in used:
            return candidate
        counter += 1


def copy_name(name: str) -> str:
    """Nombre propuesto para una copia: «informe.txt» → «informe - copia.txt»."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        return f"{name} - copia"
    return f"{stem} - copia.{ext}"


@dataclass
class ResolvedDir:
    """Carpeta ya resuelta dentro del espacio del estudiante y su contenido en ese instante."""

    real: str
    root: str
    listing: FolderListing
    os_kind: OSKind

    def find(self, name: str) -> FileEntry | None:
        key = name.casefold() if self.os_kind == OSKind.WINDOWS else name
        for entry in self.listing.entries:
            if (entry.name.casefold() if self.os_kind == OSKind.WINDOWS else entry.name) == key:
                return entry
        return None

    def names(self) -> set[str]:
        return {e.name for e in self.listing.entries}


class RemoteFiles:
    """Sesión de trabajo con un equipo: órdenes cortas por SSH y canal SFTP bajo demanda."""

    def __init__(self, device: Device, session: DeviceSession) -> None:
        self.device = device
        self.session = session
        self._sftp: Any = None

    @classmethod
    def open(cls, device: Device) -> RemoteFiles:
        manager = SessionManager.instance()
        session = manager.get_session(device.id)
        if session is None or not manager.is_connected(device.id):
            raise fail(
                ErrorCode.NO_SESSION, f"No hay una sesión activa con {device.name}.",
                "Conecta el equipo desde Equipos y conexiones.", executed=False,
            )
        return cls(device, session)

    # ------------------------------------------------------------------ órdenes cortas

    def run(self, fn: Callable[[OSAdapter], T]) -> T:
        with self.session.lock:
            try:
                return fn(adapter_for(self.device.os_kind, self.session.runner))
            except FileOpError:
                raise
            except Exception as exc:
                if not SessionManager.instance().is_connected(self.device.id):
                    AppState.instance().set_session_state(self.device.id, SessionState.SESSION_LOST)
                raise translate_sftp_error(exc, self.device.name) from exc

    @property
    def is_windows(self) -> bool:
        return self.device.os_kind == OSKind.WINDOWS

    def join(self, directory: str, name: str) -> str:
        return directory.rstrip("\\/") + ("\\" if self.is_windows else "/") + name

    def sftp_path(self, real: str) -> str:
        """Ruta para el canal de archivos. Con PSRP/SMB se usa la ruta nativa de Windows; con SSH en Windows,
        `C:\\a\\b` se pide como `/C:/a/b` (convención de OpenSSH)."""
        if self.session.protocol == "psrp":
            return real
        return "/" + real.replace("\\", "/") if self.is_windows else real

    def resolve_dir(self, root: str, relative: list[str]) -> ResolvedDir:
        listing = self.run(lambda a: a.list_folder(root, relative))
        if listing.blocked:
            code = ErrorCode.INVALID_INPUT if listing.blocked_code in ("outside", "not-dir", "not-found") \
                else ErrorCode.COMMAND_FAILED
            raise fail(code, listing.blocked, "Quédate dentro de tu carpeta o prepara la carpeta del estudiante.",
                       f"ruta real: {listing.path}" if listing.path else "")
        if listing.truncated:
            raise fail(ErrorCode.COMMAND_FAILED,
                       "La carpeta tiene demasiados elementos para comprobarla por completo.",
                       "Usa una subcarpeta con menos archivos.")
        return ResolvedDir(real=listing.path or root, root=listing.root or root, listing=listing,
                           os_kind=self.device.os_kind)

    def hash_of(self, path: str) -> FileHash:
        h = self.run(lambda a: a.file_hashes([path])).get(path)
        if h is None or h.sha256 is None:
            code = h.error if h else "error"
            msg = {"not-found": "El archivo ya no existe en el equipo.",
                   "not-file": "La ruta no es un archivo.",
                   "denied": "El sistema negó leer el archivo para calcular su suma."}.get(
                code or "error", "No se pudo calcular la suma de comprobación en el equipo.")
            raise fail(ErrorCode.PERMISSION_DENIED if code == "denied" else ErrorCode.COMMAND_FAILED,
                       msg, "Comprueba el archivo y vuelve a intentarlo.")
        return h

    # ------------------------------------------------------------------ SFTP

    @property
    def file_route(self) -> str:
        """Etiqueta del canal usado en la última operación (evidencia): SFTP, SMB o PSRP."""
        files = self.session.files
        if self.session.protocol == "psrp" and files is not None:
            return files.last_route or "SMB/PSRP"
        return "SFTP"

    def sftp(self) -> Any:
        """Canal de archivos: SFTP en Linux; en Windows con PSRP, SMB (con respaldo PSRP)."""
        if self.session.protocol == "psrp":
            if self.session.files is None:
                raise fail(
                    ErrorCode.COMMAND_FAILED,
                    f"{self.device.name} no tiene canal de archivos disponible.",
                    "Vuelve a conectar el equipo.",
                )
            return self.session.files
        if self._sftp is None:
            try:
                self._sftp = self.session.client.open_sftp()
            except Exception as exc:
                raise fail(
                    ErrorCode.COMMAND_FAILED,
                    f"{self.device.name} no ofrece transferencia SFTP por SSH.",
                    "Comprueba que OpenSSH tenga habilitado el subsistema sftp.", str(exc),
                ) from exc
        return self._sftp

    def remove_quietly(self, real_path: str) -> bool:
        """Borra un temporal propio; devuelve False si no se pudo (se avisa, nunca se oculta)."""
        try:
            self.sftp().remove(self.sftp_path(real_path))
            return True
        except Exception:
            return False

    def close(self) -> None:
        # El canal SMB/PSRP pertenece a la sesión y se cierra con ella; aquí solo se libera el SFTP propio.
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None


# ---------------------------------------------------------------------------------------------
# Construcción uniforme de OperationResult
# ---------------------------------------------------------------------------------------------


class OpTimer:
    """Identificador, hora de inicio y tiempo transcurrido de una operación."""

    def __init__(self, action_id: int, target: str) -> None:
        self.action_id = action_id
        self.target = target
        self.operation_id = f"OP-{uuid.uuid4().hex[:8]}"
        self.started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self._t0 = time.perf_counter()

    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)

    def done(self, payload: Any, status: Status = Status.OK, executed: bool = True, verified: bool = False,
             notes: list[str] | None = None, error: ErrorInfo | None = None) -> OperationResult:
        return OperationResult(
            operation_id=self.operation_id, action_id=self.action_id, target=self.target, status=status,
            result=payload, error=error, elapsed_ms=self.elapsed_ms(), executed=executed, verified=verified,
            started_at=self.started, notes=list(notes or []),
        )

    def failed(self, exc: FileOpError, payload: Any = None, notes: list[str] | None = None) -> OperationResult:
        status = Status.CANCELLED if exc.cancelled else Status.ERROR
        return self.done(payload, status=status, executed=exc.executed and not (exc.cancelled and not exc.executed),
                         verified=False, notes=notes, error=exc.info)

    def invalid(self, message: str, step: str, payload: Any = None) -> OperationResult:
        return self.done(payload, status=Status.ERROR, executed=False,
                         error=ErrorInfo(ErrorCode.INVALID_INPUT, message, step))


def kind_is_file(entry: FileEntry) -> bool:
    return entry.kind == EntryKind.FILE
