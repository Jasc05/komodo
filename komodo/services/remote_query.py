"""Ejecución común de consultas de solo lectura sobre un equipo con sesión (acciones 9 a 13).

Cada servicio de consulta repetía los mismos pasos: comprobar la sesión, tomar el candado del
equipo, llamar al adaptador, medir el tiempo y traducir los errores. Aquí se hacen una sola vez.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from komodo.adapters.base import OSAdapter
from komodo.adapters.factory import adapter_for
from komodo.core.errors import translate_exception
from komodo.core.models import Device, SessionState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.state import AppState
from komodo.core.tasks import CancelToken
from komodo.services.session_manager import SessionManager


def run_remote_query(
    device: Device,
    action_id: int,
    query: Callable[[OSAdapter], Any],
    is_usable: Callable[[Any], bool] | None = None,
    unusable_hint: str = "",
    cancel_token: CancelToken | None = None,
) -> OperationResult:
    """Ejecuta `query(adaptador)` en el equipo y devuelve un OperationResult.

    - Sin sesión → error NO_SESSION (nunca se inventan datos).
    - Si el equipo respondió pero `is_usable(dato)` es falso → error PARSE_ERROR: se avisa que
      no se pudo interpretar la respuesta en lugar de mostrar valores vacíos como si fueran reales.
    - `verified=True` solo cuando se obtuvo y se interpretó el estado real del equipo.
    """
    op_id = f"OP-{uuid.uuid4().hex[:8]}"
    started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    start = time.perf_counter()
    manager = SessionManager.instance()

    def elapsed() -> int:
        return int((time.perf_counter() - start) * 1000)

    def failure(error: ErrorInfo, status: Status = Status.ERROR, executed: bool = True) -> OperationResult:
        # `executed=False` cuando no se llegó a enviar ningún comando al equipo
        return OperationResult(
            operation_id=op_id, action_id=action_id, target=device.name, status=status,
            error=error, executed=executed and status != Status.CANCELLED, elapsed_ms=elapsed(),
            started_at=started_iso,
        )

    session = manager.get_session(device.id)
    if session is None or not manager.is_connected(device.id):
        return failure(
            ErrorInfo(
                code=ErrorCode.NO_SESSION,
                user_message=f"No hay una sesión activa con {device.name}.",
                next_step="Conecta el equipo desde Equipos y conexiones antes de consultarlo.",
            ),
            executed=False,
        )
    if cancel_token is not None and cancel_token.is_cancelled():
        return failure(translate_exception(InterruptedError("cancelada antes de iniciar")), Status.CANCELLED)

    with session.lock:
        try:
            data = query(adapter_for(device.os_kind, session.runner))
        except Exception as exc:  # cualquier fallo remoto se traduce a un mensaje claro
            if not manager.is_connected(device.id):
                AppState.instance().set_session_state(device.id, SessionState.SESSION_LOST)
            status = Status.CANCELLED if isinstance(exc, InterruptedError) else Status.ERROR
            return failure(translate_exception(exc, {"target": device.name}), status)

    if is_usable is not None and not is_usable(data):
        return failure(
            ErrorInfo(
                code=ErrorCode.PARSE_ERROR,
                user_message=f"{device.name} respondió, pero no se pudo interpretar la información.",
                next_step=unusable_hint or "Comprueba que el equipo tenga los comandos del sistema necesarios.",
                technical_detail=f"Respuesta sin datos utilizables (acción {action_id}).",
            )
        )

    return OperationResult(
        operation_id=op_id, action_id=action_id, target=device.name, status=Status.OK, result=data,
        executed=True, verified=True, elapsed_ms=elapsed(), started_at=started_iso,
    )
