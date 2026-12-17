"""Controlador de aplicación: orquesta servicios, estado y tareas en segundo plano.

Vive en el hilo de interfaz. Las páginas piden acciones aquí; los servicios se ejecutan en
hilos de trabajo y sus resultados regresan por `TaskRunner` al hilo de interfaz, donde se
actualiza el `AppState` y se emiten señales para mostrar avisos o diálogos.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from komodo.config.settings import AppSettings, SettingsStore
from komodo.core.models import (
    Credentials,
    Device,
    NetState,
    OSKind,
    SessionState,
    StudentIdentity,
)
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.core.tasks import CancelToken, TaskRunner
from komodo.services.backup_service import BackupService
from komodo.services.diagnostics_service import ConnectivityService, PortCheckService
from komodo.services.evidence_details import details_of
from komodo.services.evidence_log import EvidenceLog
from komodo.services.file_explorer_service import LOCAL_NAME, FileExplorerService
from komodo.services.file_models import Collision, FileOutcome, TempItem
from komodo.services.file_ops_service import FileOpsService
from komodo.services.folder_service import FolderService
from komodo.services.history_service import HistoryService
from komodo.services.host_keys import HostKeyManager
from komodo.services.identity_service import IdentityService
from komodo.services.inventory_store import InventoryStore
from komodo.services.monitor_service import MonitorService, clamp_cpu_window
from komodo.services.network_probe import NetworkProbe
from komodo.services.resource_service import ResourceService
from komodo.services.restore_service import RestoreService
from komodo.services.reveal_service import RevealService
from komodo.services.service_admin_service import ACTION_IDS, ACTION_TEXT, ServiceAdminService
from komodo.services.service_policy import parse_authorized
from komodo.services.session_manager import SessionManager
from komodo.services.ssh_backend import SSHCommandRunner
from komodo.services.system_info_service import SystemInfoService
from komodo.services.temp_service import TempService
from komodo.services.transfer_metrics import TransferMonitor
from komodo.services.transfer_service import TransferService
from komodo.ui.theme import animations

_log = logging.getLogger(__name__)

FILE_OK_TITLES = {
    21: "Carpeta lista", 22: "Archivo enviado y verificado", 23: "Archivo descargado y verificado",
    24: "Copia creada y verificada", 25: "Respaldo creado y verificado",
    26: "Respaldo restaurado y comparado", 27: "Temporales analizados", 28: "Limpieza de temporales terminada",
    31: "Archivo recuperado y verificado",
}
FILE_ERROR_TITLES = {
    21: "No se pudo crear la carpeta", 22: "No se pudo enviar el archivo", 23: "No se pudo descargar el archivo",
    24: "No se pudo copiar el archivo", 25: "No se pudo crear el respaldo",
    26: "No se pudo restaurar el respaldo", 27: "No se pudo analizar Temporales",
    28: "No se pudo limpiar Temporales", 31: "No se pudo recuperar el archivo",
}


class AppController(QObject):
    """Coordinador central de las acciones 1 a 15."""

    # nivel ("success"|"info"|"warning"|"error"), título, mensaje, detalle técnico
    notify = Signal(str, str, str, str)
    # device_id, resultado con la huella a confirmar
    hostKeyRequested = Signal(str, object)
    # device_id, mensaje: credenciales rechazadas (la UI reabre el diálogo)
    credentialsRejected = Signal(str, str)
    # device_id, mensaje: el equipo que respondió no coincide con el inventario
    destinationMismatch = Signal(str, str)
    # device_id, texto de progreso
    connectProgress = Signal(str, int, str)
    # clave ("local" o device_id), resultado de la preparación de carpeta
    folderPrepResult = Signal(str, object)
    folderPrepFinished = Signal()
    # el usuario debe identificarse antes de operar
    identityRequired = Signal()
    secondTick = Signal()
    busyChanged = Signal(str, bool)
    # acción (9–15), equipo ("local" para 14 y 15), ocupado: consulta en curso
    metricBusyChanged = Signal(int, str, bool)
    activityLogged = Signal()
    settingsChanged = Signal()
    # Acciones 21 a 25: acción, equipo, resultado (OperationResult) al terminar
    fileOpFinished = Signal(int, str, object)
    # Acciones 22 y 23: equipo y TransferMonitor (la interfaz lo consulta con un temporizador)
    transferStarted = Signal(str, object)
    # Acciones 25 y 26: acción, equipo, porcentaje, mensaje
    fileOpProgress = Signal(int, str, int, str)
    # Acción 31: equipo y resultado del listado de la carpeta revelada
    revealListed = Signal(str, object)
    # Acción 29: equipo y resultado de una sincronización del historial con el equipo
    historySynced = Signal(str, object)

    _instance: AppController | None = None

    @classmethod
    def instance(cls) -> AppController:
        if cls._instance is None:
            cls._instance = AppController()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        self.state = AppState.instance()
        self.settings: AppSettings = AppSettings()
        self._probing: set[str] = set()
        self._collecting: set[str] = set()
        self._busy: set[str] = set()
        self._metric_busy: set[tuple[int, str]] = set()
        self._file_tokens: dict[str, CancelToken] = {}  # cancelación de la operación de archivos de cada equipo
        self._history_running: set[str] = set()
        self._history_again: set[str] = set()
        self._tokens: dict[str, CancelToken] = {}
        # Credenciales solo durante el flujo de confianza de clave de host (se borran al terminar)
        self._pending_creds: dict[str, Credentials] = {}
        self._pending_keys: dict[str, Any] = {}
        self._cancelled_connects: set[str] = set()
        self._folder_pending = 0
        self._started = False

        self._net_timer = QTimer(self)
        self._net_timer.timeout.connect(self._on_net_tick)
        self._res_timer = QTimer(self)
        self._res_timer.timeout.connect(self._on_resource_tick)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self.secondTick.emit)

    # ------------------------------------------------------------------ ciclo de vida

    def start(self) -> None:
        """Carga ajustes e inventario y arranca los temporizadores."""
        if self._started:
            return
        self._started = True
        self.settings = SettingsStore.load()
        animations.set_reduce_motion(self.settings.reduce_animations)
        devices = InventoryStore.load()
        self.state.set_devices(devices)
        self._restart_timers()
        self._clock.start()
        self.refresh_network(manual=True)

    def shutdown(self) -> None:
        """Cierre ordenado: detiene temporizadores, cancela tareas y cierra sesiones."""
        self._net_timer.stop()
        self._res_timer.stop()
        self._clock.stop()
        for token in list(self._tokens.values()):
            token.cancel()
        for creds in self._pending_creds.values():
            creds.wipe()
        self._pending_creds.clear()
        try:
            SessionManager.instance().disconnect_all()
        except Exception:
            _log.exception("Error al cerrar sesiones durante el apagado")
        TaskRunner.wait_for_done(3000)
        self._started = False

    def apply_settings(self, settings: AppSettings) -> None:
        self.settings = settings
        SettingsStore.save(settings)
        animations.set_reduce_motion(settings.reduce_animations)
        self._restart_timers()
        self.settingsChanged.emit()

    def _restart_timers(self) -> None:
        SSHCommandRunner.default_timeout_s = float(self.settings.command_timeout_s)
        net_s = int(self.settings.net_probe_interval_s)
        if net_s > 0:
            self._net_timer.start(net_s * 1000)
        else:
            self._net_timer.stop()
        res_s = max(5, int(self.settings.resource_interval_s))
        self._res_timer.start(res_s * 1000)

    # ------------------------------------------------------------------ utilidades

    def has_identity(self) -> bool:
        return self.state.identity is not None

    def _require_identity(self) -> bool:
        if self.has_identity():
            return True
        self.identityRequired.emit()
        self.notify.emit(
            "warning",
            "Identificación requerida",
            "Identifícate antes de operar sobre los equipos.",
            "",
        )
        return False

    def is_busy(self, device_id: str) -> bool:
        return device_id in self._busy

    def _set_busy(self, device_id: str, busy: bool) -> None:
        changed = (device_id in self._busy) != busy
        if busy:
            self._busy.add(device_id)
        else:
            self._busy.discard(device_id)
        if changed:
            self.busyChanged.emit(device_id, busy)

    def _log_operation(self, res: OperationResult, destination: str = "") -> None:
        ident = self.state.identity
        device_id = self._device_id_for(res.target)
        try:
            EvidenceLog.record_operation(
                res,
                session_id=ident.session_id if ident else "",
                student_id=ident.student_id if ident else "",
                destination=destination,
                device_id=device_id,
                details=details_of(res.result),
            )
            # Acción 29: la operación queda pendiente de anotarse en el equipo y se sincroniza en segundo plano
            if ident is not None and HistoryService.queue(
                {"action_id": res.action_id, "operation_id": res.operation_id}, device_id
            ):
                self.sync_history(device_id)
        except Exception:
            _log.exception("No se pudo registrar la operación %s", res.operation_id)
        self.activityLogged.emit()

    def _notify_error(self, title: str, err: ErrorInfo) -> None:
        self.notify.emit(
            "error",
            title,
            f"{err.user_message} {err.next_step}".strip(),
            err.technical_detail,
        )

    # ------------------------------------------------------------------ Acción 1: red

    def refresh_network(self, device_id: str | None = None, manual: bool = False) -> None:
        """Comprueba en paralelo el puerto TCP de los equipos (sin solapar por equipo)."""
        timeout = float(self.settings.connect_timeout_s)
        for dev in self.state.devices:
            if device_id and dev.id != device_id:
                continue
            if dev.id in self._probing:
                continue
            if not dev.ip.strip():
                self.state.set_net_state(dev.id, NetState.UNRESOLVED, 0)
                continue
            self._probing.add(dev.id)
            if manual or self.state.get_net_state(dev.id)[0] == NetState.UNVERIFIED:
                self.state.set_net_state(dev.id, NetState.PROBING, 0)
            TaskRunner.run_async(
                self._probe_task,
                dev.ip,
                dev.port,
                timeout,
                action_id=1,
                target=dev.name,
                on_finished=lambda res, d=dev.id: self._on_probe_done(d, res),
                owner_widget=self,
            )

    @staticmethod
    def _probe_task(
        host: str, port: int, timeout: float, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        state, latency = NetworkProbe.probe(host, port, timeout=timeout)
        return OperationResult(
            operation_id="",
            action_id=1,
            target=host,
            status=Status.OK,
            result=(state, latency),
            executed=True,
            verified=True,
        )

    def _on_probe_done(self, device_id: str, res: OperationResult) -> None:
        self._probing.discard(device_id)
        if res.status == Status.OK and res.result:
            state, latency = res.result
            self.state.set_net_state(device_id, state, latency)
        else:
            self.state.set_net_state(device_id, NetState.UNVERIFIED, 0)

    def _on_net_tick(self) -> None:
        self._check_lost_sessions()
        self.refresh_network()

    def _check_lost_sessions(self) -> None:
        """Si una sesión marcada como activa ya no responde, pasa a «Sesión perdida»."""
        mgr = SessionManager.instance()
        for dev in self.state.devices:
            if self.state.is_authenticated(dev.id) and not mgr.is_connected(dev.id):
                mgr.disconnect(dev.id)
                self.state.set_session_state(dev.id, SessionState.SESSION_LOST)
                self.state.set_resources(dev.id, None)
                self.notify.emit(
                    "warning",
                    "Sesión perdida",
                    f"Se interrumpió la conexión con {dev.name}. Vuelve a conectar el equipo.",
                    "",
                )

    # ------------------------------------------------------------------ Acción 4: conectar

    def connect_device(self, device: Device, username: str, password: str) -> None:
        """Inicia la conexión autenticada. La contraseña no se conserva tras el intento."""
        if not self._require_identity():
            return
        if device.id in self._busy:
            return
        creds = Credentials(username.strip(), password)
        self._start_connect(device, creds)

    def connect_all(self, username: str, password: str, device_ids: list[str] | None = None) -> None:
        """Conecta en paralelo los equipos sin sesión usando las mismas credenciales.

        `device_ids` limita la acción a los equipos que comparten cuenta (en el laboratorio, las tres raspberry:
        BOSGAME usa otra cuenta y otra contraseña).
        """
        if not self._require_identity():
            return
        for dev in self.state.devices:
            if self.state.is_authenticated(dev.id) or dev.id in self._busy:
                continue
            if device_ids is not None and dev.id not in device_ids:
                continue
            self._start_connect(dev, Credentials(username.strip(), password))
        # La contraseña original solo vivió en este método y en los objetos Credentials

    def _start_connect(self, device: Device, creds: Credentials) -> None:
        self._set_busy(device.id, True)
        self.state.set_session_state(device.id, SessionState.CONNECTING)
        token = CancelToken()
        self._tokens[device.id] = token
        TaskRunner.run_async(
            SessionManager.instance().connect,
            device,
            creds,
            float(self.settings.connect_timeout_s),
            action_id=4,
            target=device.name,
            cancel_token=token,
            on_progress=lambda pct, msg, d=device.id: self.connectProgress.emit(d, pct, msg),
            on_finished=lambda res, d=device, c=creds: self._on_connect_done(d, c, res),
            owner_widget=self,
        )

    def _on_connect_done(self, device: Device, creds: Credentials, res: OperationResult) -> None:
        self._tokens.pop(device.id, None)
        keep_creds = False
        try:
            # El usuario pidió desconectar mientras se conectaba: se cierra lo que se haya abierto
            if device.id in self._cancelled_connects:
                self._cancelled_connects.discard(device.id)
                SessionManager.instance().disconnect(device.id)
                self.state.set_session_state(device.id, SessionState.NOT_AUTHENTICATED)
                self._set_busy(device.id, False)
                return

            err = res.error
            if err is not None and err.code == ErrorCode.HOST_KEY_UNKNOWN:
                # Se conservan las credenciales en memoria solo hasta que el usuario decida
                self._pending_creds[device.id] = creds
                self._pending_keys[device.id] = res.result.get("key") if res.result else None
                keep_creds = True
                self.state.set_session_state(device.id, SessionState.NOT_AUTHENTICATED)
                self.hostKeyRequested.emit(device.id, res)
                return

            self._log_operation(res, destination=f"{device.ip}:{device.port}")
            self._set_busy(device.id, False)

            if res.status == Status.OK:
                self.notify.emit(
                    "success",
                    f"Conectado a {device.name}",
                    f"Sesión autenticada como {creds.username} · destino verificado.",
                    "",
                )
                self.refresh_resources(device.id)
                self.sync_history(device.id)       # anota lo que quedó pendiente mientras no había sesión
            elif res.status == Status.WARNING:
                msg = " ".join(res.notes) or "El destino no coincide con el inventario."
                self.destinationMismatch.emit(device.id, msg)
                self.refresh_resources(device.id)
            elif res.status == Status.CANCELLED:
                self.state.set_session_state(device.id, SessionState.NOT_AUTHENTICATED)
            elif err is not None:
                if err.code == ErrorCode.AUTH_FAILED:
                    self.credentialsRejected.emit(device.id, err.user_message)
                self._notify_error(f"No se pudo conectar a {device.name}", err)
        finally:
            if not keep_creds:
                creds.wipe()

    def resolve_host_key(self, device_id: str, accepted: bool) -> None:
        """Respuesta del usuario al diálogo de huella: guarda la clave y reintenta, o cancela."""
        creds = self._pending_creds.pop(device_id, None)
        key = self._pending_keys.pop(device_id, None)
        device = self.state.get_device(device_id)
        self._set_busy(device_id, False)
        if creds is None or device is None:
            if creds is not None:
                creds.wipe()
            return
        if not accepted or key is None:
            creds.wipe()
            self.state.set_session_state(device_id, SessionState.NOT_AUTHENTICATED)
            self.notify.emit(
                "info",
                "Conexión cancelada",
                f"No se confió en la clave de {device.name}; no se conectó.",
                "",
            )
            return
        try:
            HostKeyManager.save_host_key(device.ip, key, device.port)
        except Exception as exc:
            creds.wipe()
            _log.exception("No se pudo guardar la clave de host")
            self.notify.emit("error", "No se pudo guardar la clave", str(exc), "")
            return
        self._start_connect(device, creds)

    # ------------------------------------------------------------------ Acción 5: desconectar

    def disconnect_device(self, device_id: str) -> None:
        """Cierra la sesión (idempotente): cancela tareas, cierra SSH y limpia el estado."""
        token = self._tokens.pop(device_id, None)
        if token:
            token.cancel()
        if device_id in self._busy and self.state.get_session_state(device_id) == SessionState.CONNECTING:
            self._cancelled_connects.add(device_id)
        creds = self._pending_creds.pop(device_id, None)
        if creds:
            creds.wipe()
        self._pending_keys.pop(device_id, None)
        dev = self.state.get_device(device_id)
        name = dev.name if dev else device_id
        self.state.set_session_state(device_id, SessionState.NOT_AUTHENTICATED)
        self.state.set_resources(device_id, None)
        TaskRunner.run_async(
            self._disconnect_task,
            device_id,
            action_id=5,
            target=name,
            on_finished=lambda res, n=name: self._on_disconnect_done(n, res),
            owner_widget=self,
        )

    @staticmethod
    def _disconnect_task(device_id: str, cancel_token: CancelToken | None = None) -> OperationResult:
        return SessionManager.instance().disconnect(device_id)

    def _on_disconnect_done(self, name: str, res: OperationResult) -> None:
        self._log_operation(res, destination=name)
        self.notify.emit("info", "Sesión cerrada", f"{name} quedó desconectado.", "")

    def disconnect_all(self) -> None:
        for dev in self.state.devices:
            if self.state.get_session_state(dev.id) in (
                SessionState.AUTHENTICATED,
                SessionState.CONNECTING,
                SessionState.SESSION_LOST,
            ):
                self.disconnect_device(dev.id)

    # ------------------------------------------------------------------ Acción 2: recursos

    def refresh_resources(self, device_id: str | None = None) -> None:
        """Consulta CPU/RAM/disco de los equipos con sesión (sin solapar por equipo)."""
        for dev in self.state.devices:
            if device_id and dev.id != device_id:
                continue
            if not self.state.is_authenticated(dev.id) or dev.id in self._collecting:
                continue
            self._collecting.add(dev.id)
            TaskRunner.run_async(
                self._resources_task,
                dev,
                action_id=2,
                target=dev.name,
                on_finished=lambda res, d=dev.id: self._on_resources_done(d, res),
                owner_widget=self,
            )

    @staticmethod
    def _resources_task(device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        return ResourceService.collect_device_resources(device)

    def _on_resources_done(self, device_id: str, res: OperationResult) -> None:
        self._collecting.discard(device_id)
        if res.status == Status.OK:
            self.state.set_resources(device_id, res.result)
        elif res.error is not None:
            if res.error.code != ErrorCode.NO_SESSION:
                self.state.set_resource_error(device_id, res.error.user_message)
            elif self.state.is_authenticated(device_id):
                self._check_lost_sessions()

    def _on_resource_tick(self) -> None:
        self.refresh_resources()

    # ------------------------------------------------------------------ Acción 8: información

    def query_system_info(self, device_id: str, on_done=None) -> None:
        if not self._require_identity():
            return
        dev = self.state.get_device(device_id)
        if dev is None or device_id in self._busy:
            return
        if not self.state.is_authenticated(device_id):
            self.notify.emit(
                "warning", "Sin sesión", f"Conecta {dev.name} para consultar su información.", ""
            )
            return
        self._set_busy(device_id, True)
        TaskRunner.run_async(
            self._info_task,
            dev,
            action_id=8,
            target=dev.name,
            on_finished=lambda res, d=dev: self._on_info_done(d, res, on_done),
            owner_widget=self,
        )

    @staticmethod
    def _info_task(device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        return SystemInfoService.query_system_info(device)

    def _on_info_done(self, device: Device, res: OperationResult, on_done) -> None:
        self._set_busy(device.id, False)
        self._log_operation(res, destination=device.name)
        if res.status != Status.OK and res.error is not None:
            self._notify_error(f"No se pudo consultar {device.name}", res.error)
        if on_done:
            on_done(res)

    def query_all_system_info(self) -> None:
        for dev in self.state.devices:
            if self.state.is_authenticated(dev.id):
                self.query_system_info(dev.id)

    # ------------------------------------------------------------------ Acciones 9 a 13: monitoreo y red

    def is_metric_busy(self, action_id: int, device_id: str) -> bool:
        return (action_id, device_id) in self._metric_busy

    def _set_metric_busy(self, action_id: int, device_id: str, busy: bool) -> None:
        key = (action_id, device_id)
        changed = (key in self._metric_busy) != busy
        if busy:
            self._metric_busy.add(key)
        else:
            self._metric_busy.discard(key)
        if changed:
            self.metricBusyChanged.emit(action_id, device_id, busy)

    def query_cpu(self, device_id: str, window_s: int | None = None, silent: bool = False) -> bool:
        """Acción 9: mide la CPU durante `window_s` segundos (por defecto, el valor de Ajustes)."""
        window = clamp_cpu_window(window_s if window_s is not None else self.settings.cpu_window_s)
        return self._query_metric(9, device_id, silent, window_s=window)

    def query_memory(self, device_id: str, silent: bool = False) -> bool:
        """Acción 10: memoria total, usada y disponible."""
        return self._query_metric(10, device_id, silent)

    def query_storage(self, device_id: str, silent: bool = False) -> bool:
        """Acción 11: capacidad, usado y libre de las unidades."""
        return self._query_metric(11, device_id, silent)

    def query_processes(self, device_id: str, silent: bool = False) -> bool:
        """Acción 12: lista de procesos."""
        return self._query_metric(12, device_id, silent)

    def query_network_config(self, device_id: str, silent: bool = False) -> bool:
        """Acción 13: interfaces, IP, MAC, prefijo, puerta de enlace y DNS."""
        return self._query_metric(13, device_id, silent)

    _METRIC_FUNCTIONS = {
        9: MonitorService.query_cpu,
        10: MonitorService.query_memory,
        11: MonitorService.query_storage,
        12: MonitorService.query_processes,
        13: MonitorService.query_network_config,
        16: ServiceAdminService.list_services,
    }

    def _query_metric(self, action_id: int, device_id: str, silent: bool, **params: Any) -> bool:
        """Lanza una consulta de solo lectura en segundo plano. Devuelve False si no se inició.

        `silent=True` (actualización automática): no muestra avisos ni escribe en el historial.
        """
        dev = self.state.get_device(device_id)
        if dev is None or (action_id, device_id) in self._metric_busy:
            return False
        if silent:
            if not self.has_identity() or not self.state.is_authenticated(device_id):
                return False
        else:
            if not self._require_identity():
                return False
            if not self.state.is_authenticated(device_id):
                self.notify.emit("warning", "Sin sesión", f"Conecta {dev.name} para consultarlo.", "")
                return False
        self._set_metric_busy(action_id, device_id, True)
        TaskRunner.run_async(
            self._metric_task,
            self._METRIC_FUNCTIONS[action_id],
            dev,
            params,
            action_id=action_id,
            target=dev.name,
            on_finished=lambda res, a=action_id, d=dev, q=silent: self._on_metric_done(a, d, q, res),
            owner_widget=self,
        )
        return True

    @staticmethod
    def _metric_task(
        fn: Any, device: Device, params: dict[str, Any], cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return fn(device, cancel_token=cancel_token, **params)

    def _on_metric_done(self, action_id: int, device: Device, silent: bool, res: OperationResult) -> None:
        self._set_metric_busy(action_id, device.id, False)
        # Si mientras tanto se cerró la sesión, el resultado ya no aplica (no revivir datos viejos)
        if not self.state.is_authenticated(device.id):
            return
        if res.status == Status.OK:
            self.state.set_metric(action_id, device.id, res.result, res.elapsed_ms)
        elif res.error is not None:
            if res.error.code == ErrorCode.NO_SESSION:
                self._check_lost_sessions()
            else:
                self.state.set_metric_error(action_id, device.id, res.error.user_message)
        if not silent:
            self._log_operation(res, destination=device.name)
            if res.status != Status.OK and res.error is not None and res.error.code != ErrorCode.CANCELLED:
                self._notify_error(f"No se pudo consultar {device.name}", res.error)

    def query_all_connected(self, action_id: int) -> None:
        """Consulta la acción indicada en todos los equipos con sesión."""
        for dev in self.state.devices:
            if self.state.is_authenticated(dev.id):
                self._query_metric(action_id, dev.id, False, **(
                    {"window_s": clamp_cpu_window(self.settings.cpu_window_s)} if action_id == 9 else {}
                ))

    # ------------------------------------------------------------------ Acciones 16 a 19: servicios

    def authorized_services(self, device: Device) -> list[str]:
        """Servicios de práctica que Ajustes permite controlar en este sistema operativo."""
        text = (
            self.settings.practice_services_windows
            if device.os_kind.value == "windows" else self.settings.practice_services_linux
        )
        return parse_authorized(text, device.os_kind)

    def query_services(self, device_id: str, silent: bool = False) -> bool:
        """Acción 16: estado real de los servicios habituales y de los de práctica."""
        dev = self.state.get_device(device_id)
        if dev is None:
            return False
        return self._query_metric(16, device_id, silent, practice=self.authorized_services(dev))

    def is_service_busy(self, device_id: str) -> bool:
        """True mientras hay una orden de iniciar, detener o reiniciar en curso en ese equipo."""
        return any((a, device_id) in self._metric_busy for a in ACTION_IDS.values())

    def control_service(self, device_id: str, action: str, name: str, port: int | None = None) -> bool:
        """Acciones 17, 18 y 19. La confirmación del usuario la pide la interfaz antes de llamar."""
        dev = self.state.get_device(device_id)
        if dev is None or action not in ACTION_IDS or self.is_service_busy(device_id):
            return False
        if not self._require_identity():
            return False
        if not self.state.is_authenticated(device_id):
            self.notify.emit("warning", "Sin sesión", f"Conecta {dev.name} para controlar sus servicios.", "")
            return False
        action_id = ACTION_IDS[action]
        self._set_metric_busy(action_id, device_id, True)
        TaskRunner.run_async(
            self._service_task, dev, action, name, self.authorized_services(dev),
            self.settings.services_use_sudo, port,
            action_id=action_id, target=dev.name,
            on_finished=lambda res, d=dev, a=action: self._on_service_done(d, a, res),
            owner_widget=self,
        )
        return True

    @staticmethod
    def _service_task(
        device: Device, action: str, name: str, authorized: list[str], use_sudo: bool, port: int | None,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return ServiceAdminService.control(device, action, name, authorized, use_sudo, port, cancel_token)

    def _on_service_done(self, device: Device, action: str, res: OperationResult) -> None:
        self._set_metric_busy(ACTION_IDS[action], device.id, False)
        self._log_operation(res, destination=device.name)
        if res.result is not None:
            self.state.add_diagnostic(res)
        word = ACTION_TEXT[action].capitalize()
        if res.status == Status.OK and res.verified:
            self.notify.emit("success", f"{word}: verificado", res.notes[0] if res.notes else "", "")
        elif res.error is not None and res.error.code != ErrorCode.CANCELLED:
            self._notify_error(f"No se pudo {ACTION_TEXT[action]} el servicio", res.error)
        if self.state.is_authenticated(device.id):
            self.query_services(device.id, silent=True)  # la tabla refleja el estado real tras la acción

    def _device_id_for(self, target: str) -> str:
        """Id del equipo del inventario a partir del nombre que lleva el resultado («» si no es un equipo)."""
        for dev in self.state.devices:
            if dev.name == target or dev.id == target:
                return dev.id
        return ""

    # ------------------------------------------------------------------ Acción 29: sincronizar historial

    def sync_history(self, device_id: str) -> bool:
        """Anota en el equipo las operaciones pendientes (en segundo plano, sin duplicar). False si no aplica."""
        dev = self.state.get_device(device_id)
        ident = self.state.identity
        if dev is None or ident is None or not self.state.is_authenticated(device_id):
            return False
        if device_id in self._history_running:
            self._history_again.add(device_id)     # llegó algo nuevo mientras sincronizaba: una pasada más
            return True
        self._history_running.add(device_id)
        TaskRunner.run_async(
            self._history_task, dev, ident.student_id, self._remote_base(dev),
            action_id=29, target=dev.name,
            on_finished=lambda res, d=dev: self._on_history_done(d, res),
            owner_widget=self,
        )
        return True

    @staticmethod
    def _history_task(dev: Device, student_id: str, base: str,
                      cancel_token: CancelToken | None = None) -> OperationResult:
        return HistoryService.sync_device(dev, student_id, base)

    def _on_history_done(self, dev: Device, res: OperationResult) -> None:
        self._history_running.discard(dev.id)
        self.historySynced.emit(dev.id, res)
        if dev.id in self._history_again:
            self._history_again.discard(dev.id)
            self.sync_history(dev.id)

    # ------------------------------------------------------------------ Acción 20: explorar carpeta

    def list_folder(self, target: str, relative: list[str] | None = None) -> bool:
        """Lista una carpeta del espacio del estudiante en un equipo (`target` = id) o en local."""
        relative = list(relative or [])
        if not self._require_identity() or (20, target) in self._metric_busy:
            return False
        ident = self.state.identity
        assert ident is not None
        dev = None if target == "local" else self.state.get_device(target)
        if target != "local":
            if dev is None:
                return False
            if not self.state.is_authenticated(target):
                self.notify.emit("warning", "Sin sesión", f"Conecta {dev.name} para explorar su carpeta.", "")
                return False
        self._set_metric_busy(20, target, True)
        if dev is None:
            TaskRunner.run_async(
                self._local_list_task, self.settings.local_base_folder, ident.student_id, relative,
                action_id=20, target=LOCAL_NAME,
                on_finished=lambda res, t=target: self._on_listing_done(t, res),
                owner_widget=self,
            )
        else:
            base = (
                self.settings.remote_base_windows if dev.os_kind.value == "windows"
                else self.settings.remote_base_linux
            )
            TaskRunner.run_async(
                self._remote_list_task, dev, ident.student_id, base, relative,
                action_id=20, target=dev.name,
                on_finished=lambda res, t=target: self._on_listing_done(t, res),
                owner_widget=self,
            )
        return True

    @staticmethod
    def _local_list_task(
        base: str, student_id: str, relative: list[str], cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return FileExplorerService.list_local(base, student_id, relative)

    @staticmethod
    def _remote_list_task(
        device: Device, student_id: str, base: str, relative: list[str],
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return FileExplorerService.list_remote(device, student_id, base, relative, cancel_token)

    def _on_listing_done(self, target: str, res: OperationResult) -> None:
        self._set_metric_busy(20, target, False)
        if target != "local" and not self.state.is_authenticated(target):
            return  # la sesión terminó mientras tanto: el resultado ya no aplica
        if res.status == Status.OK:
            self.state.set_metric(20, target, res.result, res.elapsed_ms)
        elif res.error is not None:
            if res.error.code == ErrorCode.NO_SESSION:
                self._check_lost_sessions()
            else:
                self.state.set_metric_error(20, target, res.error.user_message)
        self._log_operation(res, destination=res.target)
        if res.status != Status.OK and res.error is not None and res.error.code != ErrorCode.CANCELLED:
            self._notify_error("No se pudo explorar la carpeta", res.error)

    # ------------------------------------------------------------------ Acciones 21 a 25: archivos

    FILE_ACTIONS = (21, 22, 23, 24, 25, 26, 27, 28, 31)

    def is_files_busy(self, device_id: str) -> bool:
        """Hay una operación de archivos (21 a 25) en curso en ese equipo."""
        return any((a, device_id) in self._metric_busy for a in self.FILE_ACTIONS)

    def _remote_base(self, dev: Device) -> str:
        return self.settings.remote_base_windows if dev.os_kind.value == "windows" else self.settings.remote_base_linux

    def _file_start(self, device_id: str, action_id: int) -> tuple[Device, Any] | None:
        """Comprobaciones comunes: identidad, sesión y que no haya otra operación de archivos en el equipo."""
        dev = self.state.get_device(device_id)
        if dev is None or self.is_files_busy(device_id) or not self._require_identity():
            return None
        if not self.state.is_authenticated(device_id):
            self.notify.emit("warning", "Sin sesión", f"Conecta {dev.name} para operar con sus archivos.", "")
            return None
        ident = self.state.identity
        assert ident is not None
        return dev, ident

    def _file_launch(self, action_id: int, dev: Device, fn: Any, *args: Any, **kwargs: Any) -> None:
        self._set_metric_busy(action_id, dev.id, True)
        _worker, token = TaskRunner.run_async(
            fn, *args, action_id=action_id, target=dev.name,
            on_finished=lambda res, a=action_id, d=dev: self._on_file_done(a, d, res),
            owner_widget=self, **kwargs,
        )
        self._file_tokens[dev.id] = token

    def cancel_files(self, device_id: str) -> bool:
        """Pide cancelar la operación de archivos en curso (las transferencias limpian sus temporales)."""
        token = self._file_tokens.get(device_id)
        if token is None or not self.is_files_busy(device_id):
            return False
        token.cancel()
        return True

    def create_folder(self, device_id: str, relative: list[str], name: str) -> bool:
        """Acción 21: crea una subcarpeta en el espacio del estudiante del equipo."""
        started = self._file_start(device_id, 21)
        if started is None:
            return False
        dev, ident = started
        self._file_launch(21, dev, self._create_folder_task, dev, ident.student_id, self._remote_base(dev),
                          list(relative), name, ident.session_id)
        return True

    @staticmethod
    def _create_folder_task(
        dev: Device, student_id: str, base: str, relative: list[str], name: str, session_id: str,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return FileOpsService.create_folder(dev, student_id, base, relative, name, session_id, cancel_token)

    def send_file(self, device_id: str, relative: list[str], local_path: str,
                  collision: Collision = Collision.ASK) -> bool:
        """Acción 22: envía un archivo local a la carpeta `relative` del estudiante en el equipo."""
        started = self._file_start(device_id, 22)
        if started is None:
            return False
        dev, ident = started
        monitor = TransferMonitor()
        self.transferStarted.emit(device_id, monitor)
        self._file_launch(22, dev, self._send_task, dev, ident.student_id, self._remote_base(dev), list(relative),
                          local_path, collision, monitor, ident.session_id)
        return True

    @staticmethod
    def _send_task(
        dev: Device, student_id: str, base: str, relative: list[str], local_path: str, collision: Collision,
        monitor: TransferMonitor, session_id: str, cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return TransferService.send_file(dev, student_id, base, relative, local_path, collision, monitor,
                                         session_id, cancel_token)

    def receive_file(self, device_id: str, relative: list[str], name: str,
                     collision: Collision = Collision.ASK) -> bool:
        """Acción 23: descarga un archivo del equipo a «Recuperados» de esta computadora."""
        started = self._file_start(device_id, 23)
        if started is None:
            return False
        dev, ident = started
        monitor = TransferMonitor()
        self.transferStarted.emit(device_id, monitor)
        self._file_launch(23, dev, self._receive_task, dev, ident.student_id, self._remote_base(dev), list(relative),
                          name, self.settings.local_base_folder, collision, monitor, ident.session_id)
        return True

    @staticmethod
    def _receive_task(
        dev: Device, student_id: str, base: str, relative: list[str], name: str, local_base: str,
        collision: Collision, monitor: TransferMonitor, session_id: str, cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return TransferService.receive_file(dev, student_id, base, relative, name, local_base, collision, monitor,
                                            session_id, cancel_token)

    def copy_file(self, device_id: str, source_relative: list[str], source_name: str,
                  dest_relative: list[str] | None = None, dest_name: str | None = None,
                  collision: Collision = Collision.ASK) -> bool:
        """Acción 24: copia un archivo dentro del espacio del estudiante en el equipo."""
        started = self._file_start(device_id, 24)
        if started is None:
            return False
        dev, ident = started
        self._file_launch(24, dev, self._copy_task, dev, ident.student_id, self._remote_base(dev),
                          list(source_relative), source_name, dest_relative, dest_name, collision, ident.session_id)
        return True

    @staticmethod
    def _copy_task(
        dev: Device, student_id: str, base: str, source_relative: list[str], source_name: str,
        dest_relative: list[str] | None, dest_name: str | None, collision: Collision, session_id: str,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return FileOpsService.copy_file(dev, student_id, base, source_relative, source_name, dest_relative,
                                        dest_name, collision, session_id, cancel_token)

    def create_backup(self, device_id: str, source_relative: list[str]) -> bool:
        """Acción 25: respalda una carpeta del estudiante en «Respaldos» del mismo equipo."""
        started = self._file_start(device_id, 25)
        if started is None:
            return False
        dev, ident = started
        self._set_metric_busy(25, dev.id, True)
        _worker, token = TaskRunner.run_async(
            self._backup_task, dev, ident.student_id, self._remote_base(dev), list(source_relative), ident.session_id,
            action_id=25, target=dev.name,
            on_finished=lambda res, d=dev: self._on_file_done(25, d, res),
            on_progress=lambda pct, msg, d=dev: self.fileOpProgress.emit(25, d.id, pct, msg),
            owner_widget=self,
        )
        self._file_tokens[dev.id] = token
        return True

    @staticmethod
    def _backup_task(
        dev: Device, student_id: str, base: str, source_relative: list[str], session_id: str,
        cancel_token: CancelToken | None = None, progress_cb: Any = None,
    ) -> OperationResult:
        return BackupService.create_backup(dev, student_id, base, source_relative, session_id, cancel_token,
                                           progress_cb)

    def restore_backup(self, device_id: str, backup_name: str) -> bool:
        """Acción 26: restaura un respaldo en una carpeta de restauración separada y lo compara."""
        started = self._file_start(device_id, 26)
        if started is None:
            return False
        dev, ident = started
        self._set_metric_busy(26, dev.id, True)
        _worker, token = TaskRunner.run_async(
            self._restore_task, dev, ident.student_id, self._remote_base(dev), backup_name, ident.session_id,
            action_id=26, target=dev.name,
            on_finished=lambda res, d=dev: self._on_file_done(26, d, res),
            on_progress=lambda pct, msg, d=dev: self.fileOpProgress.emit(26, d.id, pct, msg),
            owner_widget=self,
        )
        self._file_tokens[dev.id] = token
        return True

    @staticmethod
    def _restore_task(
        dev: Device, student_id: str, base: str, backup_name: str, session_id: str,
        cancel_token: CancelToken | None = None, progress_cb: Any = None,
    ) -> OperationResult:
        return RestoreService.restore(dev, student_id, base, backup_name, session_id, cancel_token, progress_cb)

    def analyze_temp(self, device_id: str) -> bool:
        """Acción 27: lista (solo lectura) lo que hay en Temporales."""
        started = self._file_start(device_id, 27)
        if started is None:
            return False
        dev, ident = started
        self._file_launch(27, dev, self._analyze_task, dev, ident.student_id, self._remote_base(dev), ident.session_id)
        return True

    @staticmethod
    def _analyze_task(dev: Device, student_id: str, base: str, session_id: str,
                      cancel_token: CancelToken | None = None) -> OperationResult:
        return TempService.analyze(dev, student_id, base, session_id, cancel_token)

    def cleanup_temp(self, device_id: str, items: list[TempItem]) -> bool:
        """Acción 28: borra solo los elementos de Temporales que el estudiante seleccionó y confirmó."""
        started = self._file_start(device_id, 28)
        if started is None:
            return False
        dev, ident = started
        self._file_launch(28, dev, self._cleanup_task, dev, ident.student_id, self._remote_base(dev), list(items),
                          ident.session_id)
        return True

    @staticmethod
    def _cleanup_task(dev: Device, student_id: str, base: str, items: list[TempItem], session_id: str,
                      cancel_token: CancelToken | None = None) -> OperationResult:
        return TempService.cleanup(dev, student_id, base, items, session_id, cancel_token)

    def list_reveal(self, device_id: str, folder: str) -> bool:
        """Acción 31: lista (solo lectura) la carpeta que reveló el docente en BOSGAME."""
        started = self._file_start(device_id, 31)
        if started is None:
            return False
        dev, _ident = started
        self._set_metric_busy(31, dev.id, True)
        _worker, token = TaskRunner.run_async(
            self._reveal_list_task, dev, folder, action_id=31, target=dev.name,
            on_finished=lambda res, d=dev: self._on_reveal_listed(d, res), owner_widget=self,
        )
        self._file_tokens[dev.id] = token
        return True

    @staticmethod
    def _reveal_list_task(dev: Device, folder: str, cancel_token: CancelToken | None = None) -> OperationResult:
        return RevealService.list_folder(dev, folder, cancel_token)

    def _on_reveal_listed(self, dev: Device, res: OperationResult) -> None:
        self._file_tokens.pop(dev.id, None)
        self._set_metric_busy(31, dev.id, False)
        self._log_operation(res, destination=dev.name)
        if res.error is not None and res.error.code != ErrorCode.CANCELLED:
            self._notify_error("No se pudo listar la carpeta", res.error)
        self.revealListed.emit(dev.id, res)

    def recover_revealed(self, device_id: str, folder: str, name: str, collision: Collision = Collision.ASK) -> bool:
        """Acción 31: descarga (copia, el original se conserva) un archivo de la carpeta revelada."""
        started = self._file_start(device_id, 31)
        if started is None:
            return False
        dev, ident = started
        monitor = TransferMonitor()
        self._file_launch(31, dev, self._reveal_download_task, dev, ident.student_id, self._remote_base(dev), folder,
                          name, self.settings.local_base_folder, collision, monitor, ident.session_id)
        self.transferStarted.emit(device_id, monitor)       # ya figura como acción 31 en curso
        return True

    @staticmethod
    def _reveal_download_task(
        dev: Device, student_id: str, base: str, folder: str, name: str, local_base: str, collision: Collision,
        monitor: TransferMonitor, session_id: str, cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        return RevealService.download(dev, student_id, base, folder, name, local_base, collision, monitor,
                                      session_id, cancel_token)

    def _on_file_done(self, action_id: int, dev: Device, res: OperationResult) -> None:
        self._file_tokens.pop(dev.id, None)
        self._set_metric_busy(action_id, dev.id, False)
        self._log_operation(res, destination=dev.name)
        outcome = getattr(res.result, "outcome", None)
        if res.result is not None and outcome != FileOutcome.NEEDS_DECISION:
            self.state.add_diagnostic(res)
        if outcome == FileOutcome.NEEDS_DECISION:
            pass  # la interfaz pregunta qué hacer; no es un error
        elif res.status == Status.CANCELLED:
            self.notify.emit("warning", "Operación cancelada", "No se dejó ningún archivo incompleto.", "")
        elif res.error is not None:
            self._notify_error(FILE_ERROR_TITLES[action_id], res.error)
        elif res.status == Status.WARNING:
            self.notify.emit("warning", FILE_OK_TITLES[action_id], res.notes[0] if res.notes else "", "")
        elif res.verified:
            self.notify.emit("success", FILE_OK_TITLES[action_id], "Comprobado en el equipo (SHA-256 / listado).", "")
        self.fileOpFinished.emit(action_id, dev.id, res)

    # ------------------------------------------------------------------ Acciones 14 y 15: diagnóstico local

    def test_connectivity(self, host: str, method: str = "ICMP", port: int | None = None) -> bool:
        """Acción 14: prueba la respuesta de `host` por ICMP o TCP desde esta computadora."""
        if not self._require_identity() or (14, "local") in self._metric_busy:
            return False
        self._set_metric_busy(14, "local", True)
        TaskRunner.run_async(
            self._connectivity_task, host, method, port,
            action_id=14, target=host,
            on_finished=lambda res: self._on_diagnostic_done(14, res),
            owner_widget=self,
        )
        return True

    @staticmethod
    def _connectivity_task(
        host: str, method: str, port: int | None, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return ConnectivityService.test(host, method, port, cancel_token)

    def check_port(self, host: str, port: int, timeout_s: float | None = None) -> bool:
        """Acción 15: comprueba un único puerto TCP desde esta computadora."""
        if not self._require_identity() or (15, "local") in self._metric_busy:
            return False
        timeout = float(timeout_s if timeout_s is not None else self.settings.port_check_timeout_s)
        self._set_metric_busy(15, "local", True)
        TaskRunner.run_async(
            self._port_task, host, port, timeout,
            action_id=15, target=f"{host}:{port}",
            on_finished=lambda res: self._on_diagnostic_done(15, res),
            owner_widget=self,
        )
        return True

    @staticmethod
    def _port_task(
        host: str, port: int, timeout_s: float, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return PortCheckService.check(host, port, timeout_s, cancel_token)

    def _on_diagnostic_done(self, action_id: int, res: OperationResult) -> None:
        self._set_metric_busy(action_id, "local", False)
        self._log_operation(res, destination=res.target)
        if res.result is not None:
            self.state.add_diagnostic(res)
        if res.status != Status.OK and res.error is not None:
            self._notify_error("No se pudo completar la prueba", res.error)

    # ------------------------------------------------------------------ Acción 7: carpeta

    def prepare_folders(self, device_ids: list[str], include_local: bool = True) -> None:
        """Crea la estructura del estudiante en los equipos indicados y en esta computadora."""
        if not self._require_identity():
            return
        identity = self.state.identity
        assert identity is not None
        jobs: list[tuple[str, Device | None]] = []
        for did in device_ids:
            dev = self.state.get_device(did)
            if dev is not None:
                jobs.append((dev.id, dev))
        if include_local:
            jobs.append(("local", None))
        if not jobs:
            return
        self._folder_pending = len(jobs)
        for key, dev in jobs:
            if dev is None:
                TaskRunner.run_async(
                    self._local_folder_task,
                    identity,
                    self.settings.local_base_folder,
                    action_id=7,
                    target="local",
                    on_finished=lambda res, k=key: self._on_folder_done(k, "Esta computadora", res),
                    owner_widget=self,
                )
            else:
                base = (
                    self.settings.remote_base_windows
                    if dev.os_kind == OSKind.WINDOWS
                    else self.settings.remote_base_linux
                )
                TaskRunner.run_async(
                    self._remote_folder_task,
                    dev,
                    identity,
                    base,
                    action_id=7,
                    target=dev.name,
                    on_finished=lambda res, k=key, d=dev: self._on_folder_done(k, d.name, res),
                    owner_widget=self,
                )

    @staticmethod
    def _local_folder_task(
        identity: StudentIdentity, base: str, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return FolderService.prepare_local_folder(identity, base)

    @staticmethod
    def _remote_folder_task(
        device: Device, identity: StudentIdentity, base_dir: str, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        return FolderService.prepare_remote_device(device, identity, base_dir)

    def _on_folder_done(self, key: str, name: str, res: OperationResult) -> None:
        self._log_operation(res, destination=name)
        self.folderPrepResult.emit(key, res)
        self._folder_pending -= 1
        if self._folder_pending <= 0:
            self.folderPrepFinished.emit()

    # ------------------------------------------------------------------ Acción 3: inventario

    def save_device(self, device: Device, is_new: bool) -> tuple[bool, str]:
        """Valida unicidad y persiste el equipo. Devuelve (ok, mensaje)."""
        devices = self.state.devices
        ok, msg = InventoryStore.validate_unique(
            devices, device.name, device.ip, device.port, exclude_id=None if is_new else device.id
        )
        if not ok:
            return False, msg
        if is_new:
            devices.append(device)
        else:
            devices = [device if d.id == device.id else d for d in devices]
        try:
            InventoryStore.save(devices)
        except Exception as exc:
            _log.exception("No se pudo guardar el inventario")
            return False, f"No se pudo guardar el inventario: {exc}"
        self.state.set_devices(devices)
        res = OperationResult(
            operation_id=f"OP-{uuid.uuid4().hex[:8]}",
            action_id=3,
            target=device.name,
            status=Status.OK,
            executed=True,
            verified=True,
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        )
        self._log_operation(res, destination=f"{device.ip}:{device.port}")
        self.refresh_network(device.id, manual=True)
        return True, ""

    def delete_device(self, device_id: str) -> bool:
        dev = self.state.get_device(device_id)
        if dev is None or dev.is_seed:
            return False
        if self.state.get_session_state(device_id) != SessionState.NOT_AUTHENTICATED:
            self.disconnect_device(device_id)
        devices = [d for d in self.state.devices if d.id != device_id]
        InventoryStore.save(devices)
        self.state.set_devices(devices)
        return True

    # ------------------------------------------------------------------ Acción 6: identidad

    def set_identity(
        self, full_name: str, group: str, student_id: str, validated: bool
    ) -> tuple[bool, str]:
        """Valida y fija la identidad del estudiante (nueva sesión)."""
        old = self.state.identity
        if old is not None and old.student_id != student_id:
            if any(self.state.is_authenticated(d.id) for d in self.state.devices):
                self.disconnect_all()
        identity, err = IdentityService.create_identity(full_name, group, student_id, validated)
        if identity is None:
            return False, err
        self.state.set_identity(identity)
        res = OperationResult(
            operation_id=f"OP-{uuid.uuid4().hex[:8]}",
            action_id=6,
            target="local",
            status=Status.OK,
            executed=True,
            verified=True,
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        )
        self._log_operation(res, destination="identidad")
        return True, ""
