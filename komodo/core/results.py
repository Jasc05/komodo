"""Contrato formal de resultados de operación y tipificación de errores."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Status(str, Enum):
    """Estado general de finalización de una operación."""

    OK = "ok"
    WARNING = "warning"      # Se completó pero con salvedades o advertencias
    ERROR = "error"          # Falló
    CANCELLED = "cancelled"  # Interrumpida por el usuario o por desconexión
    PENDING = "pending"      # Completada localmente pero pendiente en destino


class ErrorCode(str, Enum):
    """Códigos formales de error de KOMODO."""

    HOST_UNRESOLVED = "host_unresolved"
    NO_RESPONSE = "no_response"              # Tiempo agotado (NO significa «apagado»)
    CONNECTION_REFUSED = "connection_refused"  # El equipo respondió pero el puerto rechazó
    NOT_SSH = "not_ssh"                      # El puerto responde pero no habla SSH
    AUTH_FAILED = "auth_failed"              # Usuario o contraseña inválidos
    HOST_KEY_UNKNOWN = "host_key_unknown"    # Clave de host no registrada previamente
    HOST_KEY_CHANGED = "host_key_changed"    # La clave de host difiere de known_hosts
    PERMISSION_DENIED = "permission_denied"  # Privilegios insuficientes en el destino
    COMMAND_FAILED = "command_failed"        # Código de salida del comando distinto de 0
    COMMAND_TIMEOUT = "command_timeout"      # El comando excedió el plazo máximo
    PARSE_ERROR = "parse_error"              # La salida remota no coincide con el formato esperado
    SESSION_LOST = "session_lost"            # Se interrumpió la conexión SSH activa
    NO_SESSION = "no_session"                # Se intentó operar sin sesión previa
    INVALID_INPUT = "invalid_input"          # Datos ingresados no cumplen con las reglas
    CANCELLED = "cancelled"                  # Operación cancelada
    UNEXPECTED = "unexpected"                # Error no controlado


@dataclass(frozen=True)
class ErrorInfo:
    """Información amigable de error con sugerencia de acción para el usuario."""

    code: ErrorCode
    user_message: str           # Explicación clara en español de lo sucedido
    next_step: str              # Qué acción concreta puede tomar el usuario
    technical_detail: str = ""  # Detalle para depuración (nunca contraseñas)


@dataclass
class OperationResult:
    """Resultado formal retornado por cualquier servicio u operación."""

    operation_id: str
    action_id: int                  # Número de acción del 1 al 31
    target: str                     # Nombre del equipo o 'local'
    status: Status
    result: Any = None              # Carga útil de datos de la operación
    error: ErrorInfo | None = None
    elapsed_ms: int = 0
    executed: bool = False          # Indica si el comando o acción realmente se envió
    verified: bool = False          # Indica si se verificó físicamente el cambio en destino
    started_at: str = ""            # Marca temporal ISO 8601 con zona horaria
    notes: list[str] = field(default_factory=list)
