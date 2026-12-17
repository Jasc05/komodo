"""Traducción de excepciones y códigos del sistema a ErrorInfo amigable."""

from __future__ import annotations

import socket
from typing import Any

from paramiko.ssh_exception import (
    AuthenticationException,
    BadHostKeyException,
    NoValidConnectionsError,
    SSHException,
)

from komodo.core.results import ErrorCode, ErrorInfo


class RemoteCommandError(Exception):
    """El comando remoto terminó con error y no devolvió datos utilizables."""

    def __init__(self, exit_code: int, stderr: str = "") -> None:
        super().__init__(f"código de salida {exit_code}: {stderr.strip()[:300]}")
        self.exit_code = exit_code
        self.stderr = stderr


class CommandTimeoutError(TimeoutError):
    """El comando remoto superó su plazo (distinto de «el equipo no responde a la red»)."""


def translate_exception(exc: Exception, context: dict[str, Any] | None = None) -> ErrorInfo:
    """Convierte una excepción técnica en un ErrorInfo con mensaje claro en español."""
    ctx = context or {}
    target = ctx.get("target", "el equipo remoto")
    port = ctx.get("port", 22)
    user = ctx.get("user", "el usuario")
    path = ctx.get("path", "la ruta")

    try:
        tech_detail = str(exc)
    except Exception:
        tech_detail = f"{type(exc).__name__}: {exc!r}"

    # 1. Fallas de resolución de nombres
    if isinstance(exc, socket.gaierror):
        return ErrorInfo(
            code=ErrorCode.HOST_UNRESOLVED,
            user_message=f"No se pudo resolver la dirección de {target}.",
            next_step="Verifica que la dirección IP o el nombre DNS sean correctos en Equipos y conexiones.",
            technical_detail=tech_detail,
        )

    # 1b. Windows (PSRP/WinRM y SMB): las excepciones de pypsrp, requests, pyspnego y smbprotocol
    remote = _translate_windows_stack(exc, ctx, target, port, user, tech_detail)
    if remote is not None:
        return remote

    # 2. Conexión rechazada (el equipo está vivo pero no hay servicio escuchando)
    if isinstance(exc, (ConnectionRefusedError, NoValidConnectionsError)):
        proto = ctx.get("protocol_label", "SSH")
        return ErrorInfo(
            code=ErrorCode.CONNECTION_REFUSED,
            user_message=f"{target} respondió en la red pero rechazó la conexión en el puerto {port}.",
            next_step=f"Comprueba que el servicio {proto} esté iniciado en el destino y que el puerto sea el {port}.",
            technical_detail=tech_detail,
        )

    # 2b. Comando que excede su plazo, cancelación del usuario y sesión caída
    if isinstance(exc, CommandTimeoutError):
        return ErrorInfo(
            code=ErrorCode.COMMAND_TIMEOUT,
            user_message=f"{target} no terminó la consulta a tiempo.",
            next_step="Reintenta; si se repite, aumenta el tiempo de espera de comandos en Ajustes.",
            technical_detail=tech_detail,
        )
    if isinstance(exc, InterruptedError):
        return ErrorInfo(
            code=ErrorCode.CANCELLED,
            user_message="La consulta fue cancelada.",
            next_step="Puedes volver a lanzarla cuando quieras.",
            technical_detail=tech_detail,
        )
    if isinstance(exc, (ConnectionResetError, EOFError)):
        return ErrorInfo(
            code=ErrorCode.SESSION_LOST,
            user_message=f"Se perdió la sesión con {target}.",
            next_step="Vuelve a conectar el equipo desde Equipos y conexiones.",
            technical_detail=tech_detail,
        )
    if isinstance(exc, RemoteCommandError):
        denied = any(
            t in exc.stderr.lower() for t in ("permission denied", "access is denied", "acceso denegado")
        )
        if denied:
            return ErrorInfo(
                code=ErrorCode.PERMISSION_DENIED,
                user_message=f"La cuenta no tiene permisos para esta consulta en {target}.",
                next_step="Prueba con una cuenta administrativa o pide al docente los permisos necesarios.",
                technical_detail=tech_detail,
            )
        return ErrorInfo(
            code=ErrorCode.COMMAND_FAILED,
            user_message=f"{target} no pudo ejecutar la consulta (código {exc.exit_code}).",
            next_step="Revisa que el sistema tenga los comandos necesarios; consulta el detalle técnico.",
            technical_detail=tech_detail,
        )

    # 3. Tiempos agotados (sin respuesta)
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ErrorInfo(
            code=ErrorCode.NO_RESPONSE,
            user_message=f"{target} no respondió a tiempo. Esto no significa necesariamente que esté apagado.",
            next_step="Verifica el cable de red, la IP asignada y posibles reglas de firewall en el destino.",
            technical_detail=tech_detail,
        )

    # 4. Fallas de autenticación
    if isinstance(exc, AuthenticationException):
        return ErrorInfo(
            code=ErrorCode.AUTH_FAILED,
            user_message=f"Credenciales no aceptadas para el usuario '{user}' en {target}.",
            next_step="Verifica el usuario y la contraseña. En Windows intenta también con .\\usuario.",
            technical_detail="Fallo de autenticación SSH (AuthenticationException).",
        )

    # 5. Clave de host cambiada (posible suplantación o reinstalación)
    if isinstance(exc, BadHostKeyException):
        return ErrorInfo(
            code=ErrorCode.HOST_KEY_CHANGED,
            user_message=f"La huella digital de {target} cambió respecto a la conexión anterior.",
            next_step="Por seguridad se rechazó el acceso. Consulta con el docente si el equipo fue reinstalado.",
            technical_detail=tech_detail,
        )

    # 6. Error de SSH o banner
    if isinstance(exc, SSHException):
        err_msg = tech_detail.lower()
        if "banner" in err_msg or "compatible" in err_msg:
            return ErrorInfo(
                code=ErrorCode.NOT_SSH,
                user_message=f"El puerto {port} de {target} responde pero no parece ser un servidor OpenSSH.",
                next_step="Confirma con el docente el puerto exacto asignado para el servicio SSH.",
                technical_detail=tech_detail,
            )
        return ErrorInfo(
            code=ErrorCode.COMMAND_FAILED,
            user_message=f"Error en la comunicación SSH con {target}.",
            next_step="Intenta reconectar el equipo desde Equipos y conexiones.",
            technical_detail=tech_detail,
        )

    # 7. Permisos denegados (locales o remotos)
    if isinstance(exc, PermissionError):
        return ErrorInfo(
            code=ErrorCode.PERMISSION_DENIED,
            user_message=f"Acceso denegado en {path}.",
            next_step="Solicita al docente permisos de escritura para la cuenta sobre esa carpeta.",
            technical_detail=tech_detail,
        )

    # 8. Error inesperado general
    return ErrorInfo(
        code=ErrorCode.UNEXPECTED,
        user_message=f"Ocurrió un error inesperado al operar sobre {target}.",
        next_step="Revisa el detalle técnico o consulta los registros en el menú de Historial.",
        technical_detail=tech_detail,
    )


def _module_of(exc: BaseException) -> str:
    return type(exc).__module__.split(".")[0]


def _translate_windows_stack(
    exc: Exception, ctx: dict[str, Any], target: str, port: Any, user: str, tech: str
) -> ErrorInfo | None:
    """Errores propios de PSRP/WinRM (pypsrp, requests, pyspnego) y SMB (smbprotocol); None si no son de esos."""
    mod = _module_of(exc)
    name = type(exc).__name__
    low = tech.lower()

    def info(code: ErrorCode, msg: str, step: str) -> ErrorInfo:
        return ErrorInfo(code=code, user_message=msg, next_step=step, technical_detail=f"{name}: {tech}"[:600])

    auth_step = (
        "Revisa el usuario y la contraseña. En BOSGAME-SRV el usuario es BOSGAME-SRV\\Semestral (también vale .\\Semestral); "
        "no repitas intentos al azar."
    )
    if mod == "pypsrp":
        if name == "AuthenticationError":
            return info(ErrorCode.AUTH_FAILED, f"WinRM rechazó las credenciales de '{user}' en {target}.", auth_step)
        if name == "WinRMTransportError":
            code = getattr(exc, "code", 0)
            if code == 401:
                return info(ErrorCode.AUTH_FAILED, f"WinRM rechazó la autenticación de '{user}' en {target}.", auth_step)
            return info(ErrorCode.COMMAND_FAILED, f"El servicio WinRM de {target} respondió con un error HTTP {code}.",
                        f"Comprueba que WinRM esté habilitado y que el puerto {port} sea el de PSRP/WinRM (5985).")
        if name == "WSManFaultError":
            if "access is denied" in low or "acceso denegado" in low or getattr(exc, "code", 0) in (5, 2147942405):
                return info(ErrorCode.PERMISSION_DENIED,
                            f"La cuenta '{user}' no está autorizada para PowerShell remoto en {target}.",
                            "Confirma con el docente que la cuenta pueda usar PSRP/WinRM (WinRS no está permitido).")
            return info(ErrorCode.COMMAND_FAILED, f"WinRM de {target} devolvió un error de WS-Management.",
                        "Reconecta el equipo; si se repite, consulta el detalle técnico.")
        if "State" in name or name in ("InvalidPSRPOperation",):
            return info(ErrorCode.SESSION_LOST, f"La sesión PSRP con {target} ya no está activa.",
                        "Vuelve a conectar el equipo desde Equipos y conexiones.")
        return info(ErrorCode.COMMAND_FAILED, f"Error de PowerShell remoto con {target}.",
                    "Reconecta el equipo; si se repite, consulta el detalle técnico.")
    if mod == "spnego":
        return info(ErrorCode.AUTH_FAILED, f"La autenticación NTLM con {target} no se completó.", auth_step)
    if mod == "requests" or mod == "urllib3":
        if "refused" in low or "rechaz" in low or "10061" in low or "errno 111" in low:
            return info(ErrorCode.CONNECTION_REFUSED,
                        f"{target} respondió en la red pero rechazó la conexión en el puerto {port}.",
                        f"Comprueba que WinRM esté iniciado en el destino y que el puerto sea el {port}.")
        if "timed out" in low or "timeout" in name.lower():
            return info(ErrorCode.NO_RESPONSE,
                        f"{target} no respondió a tiempo. Esto no significa necesariamente que esté apagado.",
                        "Verifica el cable de red, la IP asignada y posibles reglas de firewall en el destino.")
        return info(ErrorCode.SESSION_LOST, f"Se perdió la comunicación WinRM con {target}.",
                    "Vuelve a conectar el equipo desde Equipos y conexiones.")
    if mod == "smbprotocol":
        if name in ("SMBAuthenticationError", "LogonFailure", "AccountDisabled", "AccountLockedOut",
                    "PasswordExpired", "WrongPassword", "NoLogonServers"):
            return info(ErrorCode.AUTH_FAILED, f"SMB rechazó las credenciales de '{user}' en {target}.", auth_step)
        if name == "SMBConnectionClosed":
            return info(ErrorCode.SESSION_LOST, f"Se cerró la conexión SMB con {target}.",
                        "Vuelve a conectar el equipo; el archivo en curso se considera incompleto.")
        return info(ErrorCode.COMMAND_FAILED, f"Error del protocolo SMB con {target}.",
                    "Comprueba que el puerto 445 y el recurso compartido estén disponibles.")
    return None
