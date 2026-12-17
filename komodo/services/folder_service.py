"""Servicio para preparar la carpeta física del estudiante en equipos y local (Acción 7)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from komodo.adapters.base import FolderPrepResult
from komodo.adapters.factory import adapter_for
from komodo.config.constants import (
    DEFAULT_LOCAL_BASE,
    REMOTE_BASE_LINUX,
    REMOTE_BASE_WINDOWS,
    STUDENT_SUBFOLDERS,
)
from komodo.core.errors import translate_exception
from komodo.core.models import Device, OSKind, StudentIdentity
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.validators import validate_student_id
from komodo.services.identity_service import IdentityService
from komodo.services.session_manager import SessionManager


class FolderService:
    """Prepara y comprueba físicamente la estructura de carpetas de evaluación."""

    @classmethod
    def prepare_local_folder(
        cls,
        identity: StudentIdentity,
        local_base: str = DEFAULT_LOCAL_BASE,
    ) -> OperationResult:
        """Crea la carpeta de evaluación local del estudiante: <local_base>/<ID>/Recuperados."""
        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        start_time = time.perf_counter()
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")

        ok, err = validate_student_id(identity.student_id)
        if not ok:
            return OperationResult(
                operation_id=op_id,
                action_id=7,
                target="local",
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.INVALID_INPUT,
                    user_message="Identificador de estudiante inválido.",
                    next_step="Corrige el identificador en la pantalla de identificación.",
                ),
                started_at=started_iso,
            )

        try:
            # Si local_base es relativa, colocarla en la carpeta home/Documentos del usuario
            base_p = Path.home() / local_base if not Path(local_base).is_absolute() else Path(local_base)
            student_p = base_p / identity.student_id
            recuperados_p = student_p / "Recuperados"

            recuperados_p.mkdir(parents=True, exist_ok=True)
            verified = recuperados_p.exists() and recuperados_p.is_dir()
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)

            return OperationResult(
                operation_id=op_id,
                action_id=7,
                target="local",
                status=Status.OK if verified else Status.ERROR,
                result={
                    "path": str(recuperados_p),
                    "verified": verified,
                },
                executed=True,
                verified=verified,
                elapsed_ms=elapsed_ms,
                started_at=started_iso,
            )
        except Exception as e:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            err_info = translate_exception(e, {"target": "Computadora local", "path": local_base})
            return OperationResult(
                operation_id=op_id,
                action_id=7,
                target="local",
                status=Status.ERROR,
                error=err_info,
                elapsed_ms=elapsed_ms,
                started_at=started_iso,
            )

    @classmethod
    def prepare_remote_device(
        cls,
        device: Device,
        identity: StudentIdentity,
        base_dir: str | None = None,
    ) -> OperationResult:
        """Acción 7: Crea y verifica la estructura física en un equipo remoto conectado.

        `base_dir` permite usar una raíz distinta a la propuesta (configurable en Ajustes).
        """
        op_id = f"OP-{uuid.uuid4().hex[:8]}"
        start_time = time.perf_counter()
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")

        # Comprobar sesión activa
        session = SessionManager.instance().get_session(device.id)
        if not session or not SessionManager.instance().is_connected(device.id):
            return OperationResult(
                operation_id=op_id,
                action_id=7,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(
                    code=ErrorCode.NO_SESSION,
                    user_message=f"No hay una sesión activa con {device.name}.",
                    next_step="Conecta el equipo desde Equipos y conexiones antes de preparar la carpeta.",
                ),
                started_at=started_iso,
            )

        # Defensa en profundidad: revalidar el identificador antes de armar la ruta
        ok, err = validate_student_id(identity.student_id)
        if not ok:
            return OperationResult(
                operation_id=op_id,
                action_id=7,
                target=device.name,
                status=Status.ERROR,
                error=ErrorInfo(code=ErrorCode.INVALID_INPUT, user_message=err, next_step="Revisa el identificador."),
                started_at=started_iso,
            )

        if base_dir is None:
            base_dir = REMOTE_BASE_WINDOWS if device.os_kind == OSKind.WINDOWS else REMOTE_BASE_LINUX
        id_txt_content = IdentityService.build_identificacion_txt(
            identity=identity,
            device_name=device.name,
            device_ip=device.ip,
        )

        with session.lock:
            try:
                adapter = adapter_for(device.os_kind, session.runner)
                prep_result: FolderPrepResult = adapter.prepare_student_folder(
                    base_dir=base_dir,
                    student_id=identity.student_id,
                    id_txt_content=id_txt_content,
                    subfolders=STUDENT_SUBFOLDERS,
                )
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)

                if prep_result.error:
                    return OperationResult(
                        operation_id=op_id,
                        action_id=7,
                        target=device.name,
                        status=Status.ERROR,
                        error=ErrorInfo(
                            code=ErrorCode.PERMISSION_DENIED,
                            user_message=prep_result.error,
                            next_step="Verifica que el usuario administrativo tenga permisos sobre la raíz del laboratorio.",
                        ),
                        result=prep_result,
                        executed=True,
                        verified=False,
                        elapsed_ms=elapsed_ms,
                        started_at=started_iso,
                    )

                return OperationResult(
                    operation_id=op_id,
                    action_id=7,
                    target=device.name,
                    status=Status.OK if prep_result.all_verified else Status.WARNING,
                    result=prep_result,
                    executed=True,
                    verified=prep_result.all_verified,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
            except Exception as e:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                err_info = translate_exception(e, {"target": device.name, "path": base_dir})
                return OperationResult(
                    operation_id=op_id,
                    action_id=7,
                    target=device.name,
                    status=Status.ERROR,
                    error=err_info,
                    elapsed_ms=elapsed_ms,
                    started_at=started_iso,
                )
