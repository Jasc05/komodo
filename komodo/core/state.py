"""Estado centralizado de la aplicación en el hilo de interfaz de usuario."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot

from komodo.core.models import (
    Device,
    NetState,
    SessionState,
    StudentIdentity,
)

# Umbrales de uso de recursos (porcentaje)
THRESHOLD_HIGH = 80.0
THRESHOLD_CRITICAL = 90.0

# Cuántos datos se conservan en memoria
CPU_HISTORY_MAX = 60
DIAGNOSTICS_MAX = 30


def _gui_thread_only(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Garantiza que los cambios de estado se apliquen en el hilo de interfaz.

    Si el método se invoca desde un hilo de trabajo (p. ej. un servicio SSH), la llamada
    se reenvía por una señal en cola al hilo donde vive el AppState.
    """

    @functools.wraps(fn)
    def wrapper(self: AppState, *args: Any, **kwargs: Any) -> Any:
        if QThread.currentThread() == self.thread():
            return fn(self, *args, **kwargs)
        self._marshal.emit(functools.partial(fn, self, *args, **kwargs))
        return None

    return wrapper


class AppState(QObject):
    """Única fuente de verdad de la interfaz gráfica.

    Mantiene en memoria el estado reactivo del inventario, la red, las sesiones,
    la identidad del estudiante y los recursos consultados.
    """

    # Señales para notificar cambios a los componentes y páginas
    devicesChanged = Signal()
    deviceStateChanged = Signal(str)      # device_id
    activeDeviceChanged = Signal(str)     # device_id
    identityChanged = Signal()
    sessionChanged = Signal(str)          # device_id
    alertsChanged = Signal()
    resourcesChanged = Signal(str)        # device_id
    systemInfoChanged = Signal(str)       # device_id
    metricChanged = Signal(int, str)      # acción (9–13), device_id
    diagnosticsChanged = Signal()         # nueva prueba de conectividad o de puerto (14 y 15)
    _marshal = Signal(object)             # uso interno: reenvío de llamadas entre hilos

    _instance: AppState | None = None

    @classmethod
    def instance(cls) -> AppState:
        """Patrón Singleton para acceso global seguro en el hilo de UI."""
        if cls._instance is None:
            cls._instance = AppState()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        self._devices: list[Device] = []
        self._active_device_id: str | None = None
        self._identity: StudentIdentity | None = None

        # Estados dinámicos indexados por id de equipo
        self._net_states: dict[str, tuple[NetState, int]] = {}  # (estado, ms)
        self._net_checked_at: dict[str, float] = {}
        self._session_states: dict[str, SessionState] = {}
        self._session_info: dict[str, dict[str, Any]] = {}
        self._resources: dict[str, Any] = {}
        self._resource_at: dict[str, float] = {}
        self._resource_error: dict[str, str] = {}
        self._system_info: dict[str, Any] = {}
        self._system_info_at: dict[str, tuple[float, int]] = {}
        # Consultas de las acciones 9–13, indexadas por (acción, equipo)
        self._metrics: dict[tuple[int, str], Any] = {}
        self._metric_at: dict[tuple[int, str], tuple[float, int]] = {}
        self._metric_error: dict[tuple[int, str], str] = {}
        self._cpu_history: dict[str, list[float]] = {}
        self._diagnostics: list[tuple[float, Any]] = []  # resultados de 14 y 15 (los más nuevos al final)
        self._alerts: list[dict[str, str]] = []
        self._marshal.connect(self._run_marshalled)

    @Slot(object)
    def _run_marshalled(self, call: Callable[[], Any]) -> None:
        call()

    # --- Gestión de Inventario ---

    @property
    def devices(self) -> list[Device]:
        return list(self._devices)

    @_gui_thread_only
    def set_devices(self, devices: list[Device]) -> None:
        self._devices = list(devices)
        if self._devices and (
            not self._active_device_id or self.get_device(self._active_device_id) is None
        ):
            self._active_device_id = self._devices[0].id
            self.activeDeviceChanged.emit(self._active_device_id)
        self.devicesChanged.emit()
        self._recalculate_alerts()

    def get_device(self, device_id: str) -> Device | None:
        for d in self._devices:
            if d.id == device_id or d.name == device_id:
                return d
        return None

    @property
    def active_device_id(self) -> str | None:
        return self._active_device_id

    @property
    def active_device(self) -> Device | None:
        return self.get_device(self._active_device_id) if self._active_device_id else None

    @_gui_thread_only
    def set_active_device(self, device_id: str) -> None:
        if self._active_device_id != device_id:
            self._active_device_id = device_id
            self.activeDeviceChanged.emit(device_id)

    # --- Identidad del Estudiante ---

    @property
    def identity(self) -> StudentIdentity | None:
        return self._identity

    @_gui_thread_only
    def set_identity(self, identity: StudentIdentity | None) -> None:
        self._identity = identity
        self.identityChanged.emit()

    # --- Estados de Red y Sesión ---

    @_gui_thread_only
    def set_net_state(self, device_id: str, state: NetState, latency_ms: int = 0) -> None:
        self._net_states[device_id] = (state, latency_ms)
        if state != NetState.PROBING:
            self._net_checked_at[device_id] = time.time()
        self.deviceStateChanged.emit(device_id)
        self._recalculate_alerts()

    def get_net_state(self, device_id: str) -> tuple[NetState, int]:
        return self._net_states.get(device_id, (NetState.UNVERIFIED, 0))

    def get_net_checked_at(self, device_id: str) -> float | None:
        return self._net_checked_at.get(device_id)

    @_gui_thread_only
    def set_session_state(
        self,
        device_id: str,
        state: SessionState,
        info: dict[str, Any] | None = None,
    ) -> None:
        self._session_states[device_id] = state
        if info is not None:
            self._session_info[device_id] = info
        elif state != SessionState.AUTHENTICATED:
            self._session_info.pop(device_id, None)
        if state != SessionState.AUTHENTICATED:
            self._clear_metrics(device_id)
        self.sessionChanged.emit(device_id)
        self.deviceStateChanged.emit(device_id)
        self._recalculate_alerts()

    def get_session_state(self, device_id: str) -> SessionState:
        return self._session_states.get(device_id, SessionState.NOT_AUTHENTICATED)

    def get_session_info(self, device_id: str) -> dict[str, Any]:
        """Datos de la sesión activa (usuario, hora, privilegios, destino verificado)."""
        return dict(self._session_info.get(device_id, {}))

    def is_authenticated(self, device_id: str) -> bool:
        return self.get_session_state(device_id) == SessionState.AUTHENTICATED

    @property
    def authenticated_count(self) -> int:
        return sum(1 for d in self._devices if self.is_authenticated(d.id))

    # --- Recursos e Información del Sistema ---

    @_gui_thread_only
    def set_resources(self, device_id: str, resources: Any) -> None:
        if resources is None:
            self._resources.pop(device_id, None)
            self._resource_at.pop(device_id, None)
            self._resource_error.pop(device_id, None)
        else:
            self._resources[device_id] = resources
            self._resource_at[device_id] = time.time()
            self._resource_error.pop(device_id, None)
        self.resourcesChanged.emit(device_id)
        self._recalculate_alerts()

    @_gui_thread_only
    def set_resource_error(self, device_id: str, message: str) -> None:
        """Conserva el último valor válido pero lo marca como desactualizado."""
        self._resource_error[device_id] = message
        self.resourcesChanged.emit(device_id)

    def get_resources(self, device_id: str) -> Any:
        return self._resources.get(device_id)

    def get_resources_at(self, device_id: str) -> float | None:
        return self._resource_at.get(device_id)

    def get_resource_error(self, device_id: str) -> str:
        return self._resource_error.get(device_id, "")

    @_gui_thread_only
    def set_system_info(self, device_id: str, info: Any, elapsed_ms: int = 0) -> None:
        if info is None:
            self._system_info.pop(device_id, None)
            self._system_info_at.pop(device_id, None)
        else:
            self._system_info[device_id] = info
            self._system_info_at[device_id] = (time.time(), elapsed_ms)
        self.systemInfoChanged.emit(device_id)

    def get_system_info(self, device_id: str) -> Any:
        return self._system_info.get(device_id)

    def get_system_info_meta(self, device_id: str) -> tuple[float, int] | None:
        """Devuelve (marca de tiempo, milisegundos) de la última consulta de información."""
        return self._system_info_at.get(device_id)

    # --- Consultas de monitoreo y red (acciones 9 a 13) ---

    @_gui_thread_only
    def set_metric(self, action_id: int, device_id: str, data: Any, elapsed_ms: int = 0) -> None:
        """Guarda la última consulta válida de una acción para un equipo."""
        key = (action_id, device_id)
        self._metrics[key] = data
        self._metric_at[key] = (time.time(), elapsed_ms)
        self._metric_error.pop(key, None)
        if action_id == 9 and getattr(data, "percent", None) is not None:
            history = self._cpu_history.setdefault(device_id, [])
            history.append(float(data.percent))
            del history[:-CPU_HISTORY_MAX]
        self.metricChanged.emit(action_id, device_id)

    @_gui_thread_only
    def set_metric_error(self, action_id: int, device_id: str, message: str) -> None:
        """Conserva el último valor válido, pero lo marca como desactualizado con el motivo."""
        self._metric_error[(action_id, device_id)] = message
        self.metricChanged.emit(action_id, device_id)

    def get_metric(self, action_id: int, device_id: str) -> Any:
        return self._metrics.get((action_id, device_id))

    def get_metric_meta(self, action_id: int, device_id: str) -> tuple[float, int] | None:
        """(marca de tiempo, milisegundos) de la última consulta válida."""
        return self._metric_at.get((action_id, device_id))

    def get_metric_error(self, action_id: int, device_id: str) -> str:
        return self._metric_error.get((action_id, device_id), "")

    def cpu_history(self, device_id: str) -> list[float]:
        """Últimas mediciones de CPU del equipo (para la gráfica de variación)."""
        return list(self._cpu_history.get(device_id, []))

    def _clear_metrics(self, device_id: str) -> None:
        """Sin sesión no debe quedar ningún dato que aparente estar vigente."""
        cleared = [k for k in self._metrics if k[1] == device_id] + [k for k in self._metric_error if k[1] == device_id]
        for key in set(cleared):
            self._metrics.pop(key, None)
            self._metric_at.pop(key, None)
            self._metric_error.pop(key, None)
        self._cpu_history.pop(device_id, None)
        for action_id in sorted({k[0] for k in cleared}):
            self.metricChanged.emit(action_id, device_id)

    # --- Pruebas locales de conectividad y puertos (acciones 14 y 15) ---

    @_gui_thread_only
    def add_diagnostic(self, result: Any) -> None:
        self._diagnostics.append((time.time(), result))
        del self._diagnostics[:-DIAGNOSTICS_MAX]
        self.diagnosticsChanged.emit()

    def diagnostics(self, action_id: int | None = None) -> list[tuple[float, Any]]:
        """Pruebas realizadas en esta ejecución, la más reciente primero."""
        items = [d for d in self._diagnostics if action_id is None or d[1].action_id == action_id]
        return list(reversed(items))

    @_gui_thread_only
    def clear_diagnostics(self) -> None:
        self._diagnostics.clear()
        self.diagnosticsChanged.emit()

    # --- Alertas Derivadas ---

    @property
    def alerts(self) -> list[dict[str, str]]:
        return list(self._alerts)

    def _recalculate_alerts(self) -> None:
        """Deriva alertas exclusivamente a partir de estados reales."""
        alerts: list[dict[str, str]] = []

        for d in self._devices:
            net_state, _ = self.get_net_state(d.id)
            if net_state == NetState.NO_RESPONSE:
                alerts.append({
                    "title": f"Sin respuesta: {d.name}",
                    "level": "warning",
                    "detail": "Tiempo de espera agotado. No implica que esté apagado.",
                })
            elif net_state == NetState.PORT_CLOSED:
                alerts.append({
                    "title": f"Puerto cerrado: {d.name}",
                    "level": "warning",
                    "detail": f"El equipo respondió, pero el puerto {d.port} rechazó la conexión.",
                })
            elif net_state == NetState.UNRESOLVED:
                alerts.append({
                    "title": f"Dirección no resuelta: {d.name}",
                    "level": "warning",
                    "detail": "Revisa la IP o el nombre registrado en el inventario.",
                })

            session_state = self.get_session_state(d.id)
            if session_state == SessionState.SESSION_LOST:
                alerts.append({
                    "title": f"Sesión perdida: {d.name}",
                    "level": "error",
                    "detail": "Se interrumpió la conexión de administración (SSH/WinRM). Vuelve a conectar el equipo.",
                })
            elif session_state == SessionState.AUTHENTICATED:
                info = self._session_info.get(d.id, {})
                if info.get("destination_verified") is False:
                    alerts.append({
                        "title": f"Destino sin confirmar: {d.name}",
                        "level": "warning",
                        "detail": "El nombre o sistema que respondió no coincide con el inventario.",
                    })

            res = self.get_resources(d.id)
            if res is not None:
                for label, value in (
                    ("CPU", getattr(res, "cpu_percent", None)),
                    ("RAM", getattr(res, "ram_percent", None)),
                ):
                    if value is not None and value >= THRESHOLD_CRITICAL:
                        alerts.append({
                            "title": f"{label} crítica en {d.name}",
                            "level": "error",
                            "detail": f"Uso de {label} al {value:.0f} %.",
                        })
                for disk in getattr(res, "disks", []) or []:
                    if disk.percent_used >= THRESHOLD_CRITICAL:
                        alerts.append({
                            "title": f"Disco casi lleno en {d.name}",
                            "level": "error",
                            "detail": f"{disk.mount_point} al {disk.percent_used:.0f} %.",
                        })

        self._alerts = alerts
        self.alertsChanged.emit()
