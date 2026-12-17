"""Controlador de las acciones 29 (visor del historial) y 30 (informe de evaluación).

Vive en el hilo de interfaz y usa `AppController` para el estado, los ajustes, el registro de operaciones y los
avisos. Cada tarea se ejecuta en un hilo de trabajo y la interfaz nunca se congela.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.core.tasks import CancelToken, TaskRunner
from komodo.services.history_service import HistoryFilter, HistoryService, PendingStore
from komodo.services.remote_files import OpTimer
from komodo.services.report_service import SCOPE_SESSION, DeviceTarget, ReportService

LOCAL_KEY = "local"


class LabController(QObject):
    """Informe de evaluación e historial."""

    # Acción 30: resultado de generar o reenviar el informe
    reportFinished = Signal(object)
    # Acción 29: origen ("local" o id de equipo) y resultado con la lista de HistoryRecord
    historyRead = Signal(str, object)

    _instance: LabController | None = None

    @classmethod
    def instance(cls) -> LabController:
        if cls._instance is None:
            cls._instance = LabController()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        from komodo.core.controller import AppController

        self.app = AppController.instance()
        self.last_report: Any = None

    # ------------------------------------------------------------------ Acción 30: informe

    def _targets(self) -> list[DeviceTarget]:
        return [DeviceTarget(d, self.app._remote_base(d), self.app.state.is_authenticated(d.id))
                for d in self.app.state.devices]

    def is_report_busy(self) -> bool:
        return (30, LOCAL_KEY) in self.app._metric_busy

    def generate_report(self, scope: str = SCOPE_SESSION) -> bool:
        ident = self.app.state.identity
        if ident is None or self.is_report_busy() or not self.app._require_identity():
            return False
        self.app._set_metric_busy(30, LOCAL_KEY, True)
        TaskRunner.run_async(
            self._report_task, ident, self._targets(), scope, action_id=30, target="Informe",
            on_finished=self._on_report_done, owner_widget=self,
        )
        return True

    @staticmethod
    def _report_task(ident: Any, targets: list[DeviceTarget], scope: str,
                     cancel_token: CancelToken | None = None) -> OperationResult:
        return ReportService.generate(ident, targets, scope, cancel_token)

    def resend_report(self, local_path: str) -> bool:
        """Reenvía el informe ya generado a los equipos con sesión (los que quedaron pendientes)."""
        ident = self.app.state.identity
        if ident is None or self.is_report_busy() or not self.app._require_identity():
            return False
        targets = [t for t in self._targets() if t.connected]
        if not targets:
            self.app.notify.emit("warning", "Sin sesión", "Conecta al menos un equipo para copiar el informe.", "")
            return False
        self.app._set_metric_busy(30, LOCAL_KEY, True)
        TaskRunner.run_async(
            self._resend_task, ident, targets, local_path, action_id=30, target="Informe",
            on_finished=self._on_report_done, owner_widget=self,
        )
        return True

    @staticmethod
    def _resend_task(ident: Any, targets: list[DeviceTarget], local_path: str,
                     cancel_token: CancelToken | None = None) -> OperationResult:
        return ReportService.resend(ident, targets, local_path)

    def _on_report_done(self, res: OperationResult) -> None:
        self.app._set_metric_busy(30, LOCAL_KEY, False)
        self.app._log_operation(res, destination="Informes")
        if res.result is not None:
            self.last_report = res.result
        if res.error is not None and res.error.code != ErrorCode.CANCELLED:
            self.app._notify_error("No se pudo generar el informe", res.error)
        elif res.status == Status.WARNING:
            self.app.notify.emit("warning", "Informe generado con copias pendientes", res.notes[-1] if res.notes else "", "")
        elif res.status == Status.OK:
            self.app.notify.emit("success", "Informe generado y verificado", "Copia local y copias en los equipos comprobadas (SHA-256).", "")
        self.reportFinished.emit(res)

    # ------------------------------------------------------------------ Acción 29: visor de historial

    def read_history(self, source: str, flt: HistoryFilter) -> bool:
        """Lee el historial de esta computadora (`source`="local") o el `actividad.csv` de un equipo con sesión."""
        if (29, source) in self.app._metric_busy:
            return False
        ident = self.app.state.identity
        if source == LOCAL_KEY:
            self.app._set_metric_busy(29, source, True)
            TaskRunner.run_async(self._local_history_task, flt, action_id=29, target="local",
                                 on_finished=lambda res, s=source: self._on_history_read(s, res), owner_widget=self)
            return True
        dev = self.app.state.get_device(source)
        if dev is None or ident is None or not self.app.state.is_authenticated(source):
            return False
        self.app._set_metric_busy(29, source, True)
        TaskRunner.run_async(self._remote_history_task, dev, ident.student_id, self.app._remote_base(dev), flt,
                             action_id=29, target=dev.name,
                             on_finished=lambda res, s=source: self._on_history_read(s, res), owner_widget=self)
        return True

    @staticmethod
    def _local_history_task(flt: HistoryFilter, cancel_token: CancelToken | None = None) -> OperationResult:
        records = HistoryService.query_local(flt)
        return OpTimer(29, "local").done(records, status=Status.OK, executed=True, verified=True)

    @staticmethod
    def _remote_history_task(dev: Device, student_id: str, base: str, flt: HistoryFilter,
                             cancel_token: CancelToken | None = None) -> OperationResult:
        return HistoryService.read_remote(dev, student_id, base, flt)

    def _on_history_read(self, source: str, res: OperationResult) -> None:
        self.app._set_metric_busy(29, source, False)      # consultar el historial no es una operación: no se registra
        self.historyRead.emit(source, res)

    def pending_history(self) -> int:
        return PendingStore.count()

    def sync_pending(self) -> int:
        """Pide sincronizar todos los equipos con sesión que tengan operaciones pendientes; devuelve cuántos."""
        count = 0
        for dev in self.app.state.devices:
            if PendingStore.count(dev.id) and self.app.sync_history(dev.id):
                count += 1
        return count
