"""Gestor de sesiones autenticadas para múltiples equipos (Acciones 4 y 5).

Linux se administra por SSH (TCP 22) y Windows por PSRP sobre WinRM (TCP 5985) con SMB (TCP 445) para archivos,
según el manual del semestral."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import paramiko
from paramiko.ssh_exception import (
    AuthenticationException,
    BadHostKeyException,
)

from komodo.adapters.factory import adapter_for
from komodo.core.errors import translate_exception
from komodo.core.models import Credentials, Device, NetState, OSKind, SessionState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.core.tasks import CancelToken
from komodo.services.host_keys import (
    HostKeyManager,
    TofuHostKeyPolicy,
    UnknownHostKeyError,
)
from komodo.services.network_probe import NetworkProbe
from komodo.services.psrp_backend import PsrpCommandRunner, PsrpConnection, PsrpOptions
from komodo.services.ssh_backend import SSHCommandRunner
from komodo.services.win_files_channel import (
    SHARES_SCRIPT,
    ShareMap,
    SmbChannel,
    WindowsFileChannel,
)


@dataclass
class _Opened:
    """Resultado de abrir el transporte, antes de las comprobaciones comunes."""

    client: Any
    runner: Any
    protocol: str
    files: WindowsFileChannel | None = None
    smb: SmbChannel | None = None
    files_note: str = ""


@dataclass
class DeviceSession:
    """Sesión activa (SSH o PSRP) con un equipo remoto administrado."""

    device_id: str
    client: Any                      # paramiko.SSHClient (Linux) o PsrpConnection (Windows)
    runner: Any                      # SSHCommandRunner o PsrpCommandRunner
    user: str
    connected_at: str
    destination_verified: bool = False
    privilege: str = "No disponible"
    lock: threading.RLock = field(default_factory=threading.RLock)
    cancel_token: CancelToken = field(default_factory=CancelToken)
    protocol: str = "ssh"
    files: WindowsFileChannel | None = None   # canal de archivos de Windows (SMB, con respaldo PSRP)
    smb: SmbChannel | None = None
    files_note: str = ""                       # por qué SMB no está disponible, si pasó

    def is_alive(self) -> bool:
        if self.protocol == "psrp":
            return bool(self.client.is_alive)
        transport = self.client.get_transport()
        return transport is not None and transport.is_active()

    def close(self) -> None:
        """Libera todo lo que la sesión tenga abierto (idempotente)."""
        if self.smb is not None:
            try:
                self.smb.close()
            except Exception:
                pass
        try:
            self.client.close()
        except Exception:
            pass


class SessionManager:
    """Controlador central de conexiones (SSH y PSRP)."""

    _instance: SessionManager | None = None
    _lock = threading.Lock()

    @classmethod
    def instance(cls) -> SessionManager:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = SessionManager()
        return cls._instance

    def __init__(self) -> None:
        self._sessions: dict[str, DeviceSession] = {}
        self._sessions_lock = threading.RLock()

    def is_connected(self, device_id: str) -> bool:
        with self._sessions_lock:
            s = self._sessions.get(device_id)
            if s is None:
                return False
            return s.is_alive()

    def get_session(self, device_id: str) -> DeviceSession | None:
        with self._sessions_lock:
            return self._sessions.get(device_id)

    def connect(
        self,
        device: Device,
        credentials: Credentials,
        timeout: float = 6.0,
        cancel_token: CancelToken | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> OperationResult:
        """Acción 4: Establece una conexión autenticada (SSH o PSRP) con comprobaciones estrictas."""

        def step(percent: int, message: str) -> None:
            if progress_cb is not None:
                progress_cb(percent, message)

        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        start_time = time.perf_counter()
        app_state = AppState.instance()

        app_state.set_session_state(device.id, SessionState.CONNECTING)

        # 1. Comprobación de red previa (sonda TCP)
        step(10, "Verificando red…")
        net_state, latency_ms = NetworkProbe.probe(device.ip, device.port, timeout=timeout)
        app_state.set_net_state(device.id, net_state, latency_ms)

        if net_state != NetState.REACHABLE:
            app_state.set_session_state(device.id, SessionState.AUTH_ERROR)
            msg = (
                f"{device.name} no acepta conexiones en el puerto {device.port}."
                if net_state == NetState.PORT_CLOSED
                else f"No se pudo establecer conexión TCP con {device.name}."
            )
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.CONNECTION_REFUSED if net_state == NetState.PORT_CLOSED else ErrorCode.NO_RESPONSE,
                    user_message=msg,
                    next_step=f"Verifica la IP, el puerto y que el servicio {device.protocol_label} esté iniciado.",
                ),
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )

        if device.uses_psrp:
            opened = self._open_psrp(device, credentials, timeout, step, op_id, started_iso, start_time)
        else:
            opened = self._open_ssh(device, credentials, timeout, step, op_id, started_iso, start_time)
        if isinstance(opened, OperationResult):
            return opened
        return self._finish_connect(device, credentials, opened, step, op_id, started_iso, start_time)

    # ------------------------------------------------------------------ SSH (Linux)

    def _open_ssh(self, device, credentials, timeout, step, op_id, started_iso, start_time):  # noqa: ANN001
        app_state = AppState.instance()
        # 2. Configurar cliente SSH y política TOFU
        client = paramiko.SSHClient()
        kh_file = HostKeyManager.ensure_known_hosts_file()
        try:
            client.load_host_keys(str(kh_file))
        except Exception:
            pass

        client.set_missing_host_key_policy(TofuHostKeyPolicy())

        # 3. Intentar autenticación
        step(35, "Negociando SSH y autenticando…")
        try:
            client.connect(
                hostname=device.ip,
                port=device.port,
                username=credentials.username,
                password=credentials.password,
                timeout=timeout,
                banner_timeout=timeout,
                auth_timeout=timeout,
                allow_agent=False,
                look_for_keys=False,
            )
        except UnknownHostKeyError as e:
            app_state.set_session_state(device.id, SessionState.NOT_AUTHENTICATED)
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.WARNING,
                result={"key": e.key, "fingerprint": e.fingerprint, "host": e.hostname},
                error=ErrorInfo(
                    code=ErrorCode.HOST_KEY_UNKNOWN,
                    user_message=f"Primera conexión con {device.name}. Huella digital: {e.fingerprint}",
                    next_step="Confirma si deseas confiar en esta clave para guardar el equipo en known_hosts.",
                    technical_detail=f"Key: {e.key.get_name()} {e.fingerprint}",
                ),
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )
        except BadHostKeyException:
            app_state.set_session_state(device.id, SessionState.AUTH_ERROR)
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.HOST_KEY_CHANGED,
                    user_message=f"¡ALERTA DE SEGURIDAD! La clave de host de {device.name} ha cambiado.",
                    next_step="Verifica con el docente si el equipo fue reinstalado antes de proceder.",
                ),
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )
        except AuthenticationException:
            app_state.set_session_state(device.id, SessionState.AUTH_ERROR)
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.AUTH_FAILED,
                    user_message=f"Credenciales no aceptadas para '{credentials.username}' en {device.name}.",
                    next_step="Revisa el usuario y contraseña. En Windows intenta también con .\\usuario.",
                ),
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )
        except Exception as e:
            app_state.set_session_state(device.id, SessionState.AUTH_ERROR)
            err_info = translate_exception(e, {"target": device.name, "port": device.port, "user": credentials.username})
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.ERROR,
                error=err_info,
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )

        # Mantener vivo el canal SSH
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(15)
        return _Opened(client=client, runner=SSHCommandRunner(client), protocol="ssh")

    # ------------------------------------------------------------------ PSRP (Windows)

    def _open_psrp(self, device, credentials, timeout, step, op_id, started_iso, start_time):  # noqa: ANN001
        app_state = AppState.instance()
        step(35, "Negociando WinRM (NTLM) y autenticando…")
        conn = PsrpConnection(
            PsrpOptions(
                host=device.ip,
                port=device.port,
                username=credentials.username,
                password=credentials.password,
                connect_timeout_s=timeout,
            )
        )
        try:
            conn.open()
        except Exception as e:
            app_state.set_session_state(device.id, SessionState.AUTH_ERROR)
            cause = e.__cause__ if e.__cause__ is not None else e
            err_info = translate_exception(
                cause,
                {
                    "target": device.name,
                    "port": device.port,
                    "user": credentials.username,
                    "protocol_label": device.protocol_label,
                },
            )
            return OperationResult(
                operation_id=op_id,
                action_id=4,
                target=device.name,
                status=Status.ERROR,
                error=err_info,
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
                started_at=started_iso,
            )
        return _Opened(client=conn, runner=PsrpCommandRunner(conn), protocol="psrp")

    def _open_files_channel(self, device: Device, credentials: Credentials, opened: "_Opened", timeout: float) -> None:
        """Canal de archivos de Windows: descubre los recursos compartidos y abre SMB. Nunca es fatal."""
        from komodo.adapters.windows import ps_command
        from komodo.config.constants import REMOTE_BASE_WINDOWS

        shares = ShareMap.with_defaults(device.ip, REMOTE_BASE_WINDOWS)
        try:
            res = opened.runner.run(ps_command(SHARES_SCRIPT), timeout=15)
            if res.exit_code == 0:
                shares = ShareMap.from_output(device.ip, res.stdout, REMOTE_BASE_WINDOWS)
        except Exception:
            pass                       # se usan los valores por defecto (Laboratorio = carpeta base)
        smb = SmbChannel(device.ip, device.smb_port, shares, connect_timeout_s=timeout)
        note = ""
        try:
            smb.connect(credentials.username, credentials.password)
        except Exception as e:  # noqa: BLE001
            info = translate_exception(
                e, {"target": device.name, "port": device.smb_port, "user": credentials.username, "protocol_label": "SMB"}
            )
            note = f"SMB no disponible ({info.user_message}); los archivos usarán PSRP."
            try:
                smb.close()
            except Exception:
                pass
            smb = None
        opened.smb = smb
        opened.files = WindowsFileChannel(opened.runner, shares, smb, smb_error=note)
        opened.files_note = note

    # ------------------------------------------------------------------ Verificación común

    def _finish_connect(self, device, credentials, opened, step, op_id, started_iso, start_time) -> OperationResult:  # noqa: ANN001
        app_state = AppState.instance()
        client, runner = opened.client, opened.runner
        adapter = adapter_for(device.os_kind, runner)


        # 5. Verificación física del destino correcto
        step(75, "Verificando destino…")
        detected_host = adapter.detect_hostname()
        detected_os = adapter.detect_os()
        destination_verified = True
        notes: list[str] = []

        # Comparar nombre (sin mayúsculas ni sufijos de dominio)
        expected_name = device.name.strip().lower()
        actual_name = detected_host.split(".")[0].strip().lower()
        if actual_name and actual_name != expected_name:
            destination_verified = False
            notes.append(f"Discrepancia de nombre: se esperaba '{device.name}', respondió '{detected_host}'.")

        # Comparar sistema operativo
        expected_os = "windows" if device.os_kind == OSKind.WINDOWS else "linux"
        if detected_os != "desconocido" and detected_os != expected_os:
            destination_verified = False
            notes.append(f"Discrepancia de SO: se esperaba '{expected_os}', respondió '{detected_os}'.")

        # 6. Detección de privilegios
        privilege = "No disponible"
        try:
            privilege = adapter.privilege_level()
        except Exception:
            pass

        # 6b. Canal de archivos de Windows (SMB con respaldo PSRP); no bloquea la conexión si falla
        if opened.protocol == "psrp":
            step(88, "Preparando canal de archivos (SMB)…")
            self._open_files_channel(device, credentials, opened, 6.0)
            if opened.files_note:
                notes.append(opened.files_note)

        # 7. Registrar sesión activa
        session = DeviceSession(
            device_id=device.id,
            client=client,
            runner=runner,
            user=credentials.username,
            connected_at=started_iso,
            destination_verified=destination_verified,
            privilege=privilege,
            protocol=opened.protocol,
            files=opened.files,
            smb=opened.smb,
            files_note=opened.files_note,
        )

        with self._sessions_lock:
            # Si ya existía una sesión previa sobre el mismo id, cerrarla limpiamente
            old = self._sessions.get(device.id)
            if old:
                old.close()
            self._sessions[device.id] = session

        app_state.set_session_state(
            device.id,
            SessionState.AUTHENTICATED,
            info={
                "user": credentials.username,
                "connected_at": started_iso,
                "privilege": privilege,
                "destination_verified": destination_verified,
                "hostname": detected_host,
                "os": detected_os,
                "protocol": opened.protocol,
                "notes": list(notes),
            },
        )
        step(100, "Conectado")

        return OperationResult(
            operation_id=op_id,
            action_id=4,
            target=device.name,
            status=Status.OK if destination_verified else Status.WARNING,
            result={
                "device_id": device.id,
                "user": credentials.username,
                "hostname": detected_host,
                "os": detected_os,
                "privilege": privilege,
                "protocol": opened.protocol,
                "destination_verified": destination_verified,
            },
            notes=notes,
            executed=True,
            verified=destination_verified,
            elapsed_ms=int((time.perf_counter() - start_time) * 1000),
            started_at=started_iso,
        )

    def disconnect(self, device_id: str) -> OperationResult:
        """Acción 5: Cierra ordenadamente la sesión (SSH o PSRP/SMB) y libera todos los recursos (idempotente)."""
        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        app_state = AppState.instance()

        with self._sessions_lock:
            session = self._sessions.pop(device_id, None)

        if session:
            session.cancel_token.cancel()
            session.close()

        app_state.set_session_state(device_id, SessionState.NOT_AUTHENTICATED)
        app_state.set_resources(device_id, None)

        return OperationResult(
            operation_id=op_id,
            action_id=5,
            target=device_id,
            status=Status.OK,
            result={"device_id": device_id, "disconnected": True},
            executed=True,
            verified=True,
            started_at=started_iso,
        )

    def disconnect_all(self) -> list[OperationResult]:
        """Cierra todas las sesiones abiertas."""
        with self._sessions_lock:
            device_ids = list(self._sessions.keys())
        return [self.disconnect(did) for did in device_ids]
