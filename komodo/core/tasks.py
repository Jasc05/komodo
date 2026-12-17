"""Ejecución concurrente y segura de tareas en segundo plano."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, Signal, Slot

from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status


class CancelToken:
    """Token de cancelación cooperativo para operaciones largas."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        """Solicita la cancelación de la tarea."""
        self._event.set()

    def is_cancelled(self) -> bool:
        """Consulta si se ha solicitado cancelar la tarea."""
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """Espera a que se solicite la cancelación."""
        return self._event.wait(timeout)


_log = logging.getLogger(__name__)


class _Dispatcher(QObject):
    """Entrega al hilo de interfaz los resultados calculados en hilos de trabajo.

    Vive siempre en el hilo principal. Los hilos de trabajo solo emiten sus señales;
    como el receptor es este QObject (y no una función suelta), Qt usa conexión en cola
    y el callback del usuario se ejecuta de forma segura en el hilo de interfaz.
    """

    done = Signal(str, object)           # task_id, OperationResult
    progress = Signal(str, int, str)     # task_id, porcentaje, mensaje

    def __init__(self) -> None:
        super().__init__()
        # task_id -> (on_success, on_error, on_finished, owner_widget, on_progress)
        self._callbacks: dict[str, tuple] = {}
        self._active: dict[str, Worker] = {}
        self.done.connect(self._on_done)
        self.progress.connect(self._on_progress)

    def register(self, task_id: str, worker: Worker, callbacks: tuple) -> None:
        self._callbacks[task_id] = callbacks
        self._active[task_id] = worker  # Mantiene vivo el Worker hasta que termine

    @Slot(str, object)
    def _on_done(self, task_id: str, res: OperationResult) -> None:
        callbacks = self._callbacks.pop(task_id, None)
        self._active.pop(task_id, None)
        if callbacks is None:
            return
        on_success, on_error, on_finished, owner, _on_progress = callbacks
        # Si el widget dueño ya fue destruido, se descarta el resultado
        if owner is not None and not shiboken6.isValid(owner):
            return
        try:
            if res.status in (Status.OK, Status.WARNING) and on_success:
                on_success(res)
            elif res.status in (Status.ERROR, Status.CANCELLED) and on_error and res.error:
                on_error(res.error)
            if on_finished:
                on_finished(res)
        except Exception:  # Un fallo en un callback nunca debe tumbar la aplicación
            _log.exception("Error en el callback de la tarea %s", task_id)

    @Slot(str, int, str)
    def _on_progress(self, task_id: str, percent: int, message: str) -> None:
        callbacks = self._callbacks.get(task_id)
        if callbacks is None:
            return
        owner, on_progress = callbacks[3], callbacks[4]
        if on_progress is None or (owner is not None and not shiboken6.isValid(owner)):
            return
        try:
            on_progress(percent, message)
        except Exception:
            _log.exception("Error en el callback de progreso de %s", task_id)


_dispatcher: _Dispatcher | None = None
_dispatcher_lock = threading.Lock()


def _get_dispatcher() -> _Dispatcher:
    """Crea (una sola vez) el despachador en el hilo de la aplicación Qt."""
    global _dispatcher
    with _dispatcher_lock:
        if _dispatcher is None:
            disp = _Dispatcher()
            app = QCoreApplication.instance()
            if app is not None:
                disp.moveToThread(app.thread())
            _dispatcher = disp
        return _dispatcher


class Worker(QRunnable):
    """Ejecutor de una función en segundo plano dentro del pool de hilos de Qt."""

    def __init__(
        self,
        fn: Callable[..., OperationResult | Any],
        *args: Any,
        action_id: int = 0,
        target: str = "local",
        cancel_token: CancelToken | None = None,
        dispatcher: _Dispatcher | None = None,
        wants_progress: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.action_id = action_id
        self.target = target
        self.cancel_token = cancel_token or CancelToken()
        self.operation_id = f"OP-{uuid.uuid4().hex[:8]}"
        self.dispatcher = dispatcher or _get_dispatcher()
        self.wants_progress = wants_progress
        # El ciclo de vida lo controla el despachador: evita destrucciones prematuras
        self.setAutoDelete(False)

    def _report(self, percent: int, message: str) -> None:
        self.dispatcher.progress.emit(self.operation_id, int(percent), str(message))

    def _finish(self, res: OperationResult) -> None:
        self.dispatcher.done.emit(self.operation_id, res)

    @Slot()
    def run(self) -> None:
        """Punto de entrada ejecutado en el hilo de trabajo. Nunca lanza excepciones."""
        start_time = time.perf_counter()
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        try:
            if self.cancel_token.is_cancelled():
                self._finish(OperationResult(
                    operation_id=self.operation_id,
                    action_id=self.action_id,
                    target=self.target,
                    status=Status.CANCELLED,
                    error=ErrorInfo(
                        code=ErrorCode.CANCELLED,
                        user_message="La operación fue cancelada antes de iniciar.",
                        next_step="Puedes reintentar la acción cuando lo desees.",
                    ),
                    started_at=started_iso,
                ))
                return

            extra = {"progress_cb": self._report} if self.wants_progress else {}
            ret = self.fn(*self.args, cancel_token=self.cancel_token, **extra, **self.kwargs)
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)

            if isinstance(ret, OperationResult):
                ret.elapsed_ms = ret.elapsed_ms or elapsed_ms
                ret.started_at = ret.started_at or started_iso
                ret.operation_id = ret.operation_id or self.operation_id
                self._finish(ret)
            else:
                self._finish(OperationResult(
                    operation_id=self.operation_id,
                    action_id=self.action_id,
                    target=self.target,
                    status=Status.OK,
                    result=ret,
                    started_at=started_iso,
                    elapsed_ms=elapsed_ms,
                    executed=True,
                ))
        except BaseException as exc:  # noqa: BLE001 - ninguna excepción escapa del hilo
            from komodo.core.errors import translate_exception
            try:
                err_info = translate_exception(exc, {"target": self.target})
            except Exception:
                err_info = ErrorInfo(
                    code=ErrorCode.UNEXPECTED,
                    user_message="Ocurrió un error inesperado.",
                    next_step="Revisa el registro de la aplicación.",
                    technical_detail=type(exc).__name__,
                )
            self._finish(OperationResult(
                operation_id=self.operation_id,
                action_id=self.action_id,
                target=self.target,
                status=Status.ERROR,
                error=err_info,
                started_at=started_iso,
                elapsed_ms=int((time.perf_counter() - start_time) * 1000),
            ))


class TaskRunner:
    """Coordinador para despachar tareas al QThreadPool global (llamar desde el hilo de UI)."""

    @staticmethod
    def run_async(
        fn: Callable[..., Any],
        *args: Any,
        action_id: int = 0,
        target: str = "local",
        on_success: Callable[[OperationResult], None] | None = None,
        on_error: Callable[[ErrorInfo], None] | None = None,
        on_finished: Callable[[OperationResult], None] | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        cancel_token: CancelToken | None = None,
        owner_widget: QObject | None = None,
        **kwargs: Any,
    ) -> tuple[Worker, CancelToken]:
        """Lanza una tarea asíncrona. Los callbacks se ejecutan SIEMPRE en el hilo de UI.

        Si `on_progress` se indica, `fn` debe aceptar el argumento `progress_cb(percent, msg)`.
        """
        token = cancel_token or CancelToken()
        dispatcher = _get_dispatcher()
        worker = Worker(
            fn,
            *args,
            action_id=action_id,
            target=target,
            cancel_token=token,
            dispatcher=dispatcher,
            wants_progress=on_progress is not None,
            **kwargs,
        )
        dispatcher.register(
            worker.operation_id,
            worker,
            (on_success, on_error, on_finished, owner_widget, on_progress),
        )
        QThreadPool.globalInstance().start(worker)
        return worker, token

    @staticmethod
    def wait_for_done(timeout_ms: int = 3000) -> bool:
        """Espera a que terminen las tareas en curso (útil al cerrar la aplicación)."""
        return QThreadPool.globalInstance().waitForDone(timeout_ms)
