"""Sonda de red TCP clasificada para verificar puertos de administración (Acción 1)."""

from __future__ import annotations

import errno
import socket
import time
from dataclasses import dataclass

from komodo.core.models import NetState


@dataclass
class TcpAttempt:
    """Resultado detallado de un único intento de conexión TCP (acciones 14 y 15)."""

    state: NetState                 # REACHABLE=aceptada · PORT_CLOSED=rechazada · NO_RESPONSE · UNRESOLVED · UNVERIFIED=indeterminado
    latency_ms: float | None = None  # tiempo de la conexión aceptada, en milisegundos
    resolved_ip: str | None = None
    error_number: int | None = None
    detail: str = ""                # texto técnico del sistema (para «Ver detalles»)


def classify_connect_error(exc: Exception) -> NetState:
    """Clasifica de forma pura y estricta el error devuelto por la conexión de red.

    Distingue claramente entre:
    - Puerto cerrado (conexión rechazada: el equipo respondió activamente).
    - Sin respuesta (tiempo agotado o ruta inalcanzable: NO significa «apagado»).
    - Falla de resolución de nombre.
    - Indeterminado.
    """
    if isinstance(exc, socket.gaierror):
        return NetState.UNRESOLVED

    if isinstance(exc, (ConnectionRefusedError,)):
        return NetState.PORT_CLOSED

    if isinstance(exc, (TimeoutError, socket.timeout)):
        return NetState.NO_RESPONSE

    if isinstance(exc, OSError):
        err_no = getattr(exc, "errno", None)
        # Códigos de conexión rechazada en Windows y Linux
        # 10061 = WSAECONNREFUSED, 111 = ECONNREFUSED
        if err_no in (errno.ECONNREFUSED, 10061):
            return NetState.PORT_CLOSED

        # Códigos de tiempo agotado o red inalcanzable (Windows y Linux)
        timeout_errnos = {
            110,    # ETIMEDOUT (Linux)
            113,    # EHOSTUNREACH (Linux)
            101,    # ENETUNREACH (Linux)
            10060,  # WSAETIMEDOUT (Windows)
            10065,  # WSAEHOSTUNREACH (Windows)
            10051,  # WSAENETUNREACH (Windows)
        }
        if err_no in timeout_errnos or err_no in (
            getattr(errno, "ETIMEDOUT", 110),
            getattr(errno, "EHOSTUNREACH", 113),
            getattr(errno, "ENETUNREACH", 101),
        ):
            return NetState.NO_RESPONSE

    return NetState.UNVERIFIED


class NetworkProbe:
    """Ejecutor de sondas TCP hacia los equipos registrados."""

    @staticmethod
    def probe(host: str, port: int, timeout: float = 3.0) -> tuple[NetState, int]:
        """Realiza una prueba TCP rápida.

        Devuelve una tupla (NetState, latencia_ms).
        Si no es alcanzable, latencia_ms es 0.
        """
        start = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                latency_ms = max(1, int((time.perf_counter() - start) * 1000))
                return NetState.REACHABLE, latency_ms
        except Exception as exc:
            state = classify_connect_error(exc)
            return state, 0

    @staticmethod
    def attempt(host: str, port: int, timeout: float = 3.0) -> TcpAttempt:
        """Un intento de conexión TCP con resolución explícita y clasificación estricta.

        Distingue conexión aceptada, rechazada, sin respuesta, nombre no resuelto e indeterminado.
        Nunca lanza excepciones.
        """
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            return TcpAttempt(NetState.UNRESOLVED, detail=f"gaierror {exc.errno}: {exc.strerror or exc}")
        except UnicodeError as exc:
            return TcpAttempt(NetState.UNRESOLVED, detail=f"Nombre no válido: {exc}")

        last = TcpAttempt(NetState.UNVERIFIED, detail="No se obtuvo ninguna dirección para conectar.")
        for family, socktype, proto, _canon, sockaddr in infos:
            resolved = str(sockaddr[0])
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(timeout)
            start = time.perf_counter()
            try:
                sock.connect(sockaddr)
                latency = (time.perf_counter() - start) * 1000.0
                return TcpAttempt(NetState.REACHABLE, round(latency, 2), resolved)
            except Exception as exc:  # se clasifica; nunca se propaga
                number = getattr(exc, "errno", None)
                last = TcpAttempt(
                    classify_connect_error(exc), None, resolved, number,
                    f"{type(exc).__name__}" + (f" (errno {number})" if number else "") + f": {exc}",
                )
            finally:
                sock.close()
        return last
