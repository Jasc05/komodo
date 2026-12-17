"""Servicio de consulta de información técnica y especificaciones del equipo (Acción 8)."""

from __future__ import annotations

import time
import uuid

from komodo.adapters.factory import adapter_for
from komodo.core.errors import translate_exception
from komodo.core.models import Device, SessionState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.services.session_manager import SessionManager


class SystemInfoService:
    """Consulta remota de nombre, sistema operativo, arquitectura, CPU y RAM."""

    @classmethod
    def query_system_info(cls, device: Device) -> OperationResult:
        """Acción 8: Obtiene las especificaciones del sistema operativo y hardware."""
        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        start_time = time.perf_counter()
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        app_state = AppState.instance()

        session = SessionManager.instance().get_session(device.id)
        if not session or not SessionManager.instance().is_connected(device.id):
            return OperationResult(
                operation_id=op_id,
                action_id=8,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.NO_SESSION,
                    user_message=f"No hay una sesión activa con {device.name}.",
                    next_step="Conecta el equipo desde Equipos y conexiones para consultar sus especificaciones.",
                ),
                started_at=started_iso,
            )

        with session.lock:
            try:
                adapter = adapter_for(device.os_kind, session.runner)
                info = adapter.system_info()
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)

                app_state.set_system_info(device.id, info, elapsed_ms)

                return OperationResult(
                    operation_id=op_id,
                    action_id=8,
                    target=device.name,
                    status=Status.OK,
                    result=info,
                    executed=True,
                    verified=True,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
            except Exception as e:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                if not SessionManager.instance().is_connected(device.id):
                    app_state.set_session_state(device.id, SessionState.SESSION_LOST)

                err_info = translate_exception(e, {"target": device.name})
                return OperationResult(
                    operation_id=op_id,
                    action_id=8,
                    target=device.name,
                    status=Status.ERROR,
                    error=err_info,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
