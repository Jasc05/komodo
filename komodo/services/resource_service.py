"""Servicio colector de recursos del sistema (CPU, RAM, disco) (Acción 2)."""

from __future__ import annotations

import time
import uuid

from komodo.adapters.factory import adapter_for
from komodo.core.errors import translate_exception
from komodo.core.models import Device, SessionState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.services.session_manager import SessionManager


class ResourceService:
    """Colector reutilizable de consumo de recursos en equipos con sesión activa."""

    @classmethod
    def collect_device_resources(cls, device: Device) -> OperationResult:
        """Acción 2: Recopila métricas reales de CPU, RAM y almacenamiento."""
        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        start_time = time.perf_counter()
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        app_state = AppState.instance()

        session = SessionManager.instance().get_session(device.id)
        if not session or not SessionManager.instance().is_connected(device.id):
            return OperationResult(
                operation_id=op_id,
                action_id=2,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.NO_SESSION,
                    user_message=f"No hay una sesión activa con {device.name}.",
                    next_step="Conecta el equipo desde Equipos y conexiones antes de consultar recursos.",
                ),
                started_at=started_iso,
            )

        with session.lock:
            try:
                adapter = adapter_for(device.os_kind, session.runner)
                snapshot = adapter.resource_snapshot()
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)

                app_state.set_resources(device.id, snapshot)

                return OperationResult(
                    operation_id=op_id,
                    action_id=2,
                    target=device.name,
                    status=Status.OK,
                    result=snapshot,
                    executed=True,
                    verified=True,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
            except Exception as e:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                # Si falló la comunicación por caída de sesión
                if not SessionManager.instance().is_connected(device.id):
                    app_state.set_session_state(device.id, SessionState.SESSION_LOST)

                err_info = translate_exception(e, {"target": device.name})
                return OperationResult(
                    operation_id=op_id,
                    action_id=2,
                    target=device.name,
                    status=Status.ERROR,
                    error=err_info,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
