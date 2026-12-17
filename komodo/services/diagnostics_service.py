"""Diagnóstico de red desde esta computadora: conectividad y puertos (acciones 14 y 15).

Las pruebas parten de la computadora donde corre KOMODO (no de los equipos remotos), por lo que
no necesitan sesión SSH. Cada resultado dice qué método se usó, hacia qué destino y qué se
midió, y nunca afirma que un equipo esté «apagado»: solo describe lo que se observó.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from komodo.core.models import NetState
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_ip_or_host, validate_port
from komodo.services.network_probe import NetworkProbe

PING_COUNT = 4          # paquetes por prueba (igual que el ping clásico de Windows)
PING_TIMEOUT_S = 2      # espera máxima por respuesta
TCP_SERIES_TIMEOUT_S = 2


class Outcome(str, Enum):
    """Hallazgo de una prueba de conectividad."""

    RESPONDS = "responds"          # todas las pruebas obtuvieron respuesta
    PARTIAL = "partial"            # respondió solo una parte (pérdida)
    NO_RESPONSE = "no_response"    # ninguna respuesta en el plazo (NO significa «apagado»)
    REFUSED = "refused"            # TCP: el equipo respondió y rechazó el puerto
    UNRESOLVED = "unresolved"      # el nombre no se pudo resolver
    ERROR = "error"                # la prueba no pudo ejecutarse


@dataclass
class ConnectivityResult:
    """Resultado de «Probar conectividad» (acción 14)."""

    method: str                    # «ICMP» o «TCP»
    host: str                      # destino tal como lo escribió el usuario
    port: int | None = None        # solo TCP
    resolved_ip: str | None = None
    sent: int = 0
    received: int = 0
    times_ms: list[float] = field(default_factory=list)
    outcome: Outcome = Outcome.ERROR
    summary: str = ""              # frase lista para mostrar
    command: str = ""              # comando o llamada realizada (transparencia)
    technical: str = ""
    collected_at: str = ""
    sub_ms_replies: bool = False   # Windows informa «<1 ms» cuando la respuesta fue inmediata

    @property
    def loss_percent(self) -> float | None:
        return round((self.sent - self.received) / self.sent * 100, 1) if self.sent else None

    @property
    def min_ms(self) -> float | None:
        return min(self.times_ms) if self.times_ms else None

    @property
    def max_ms(self) -> float | None:
        return max(self.times_ms) if self.times_ms else None

    @property
    def avg_ms(self) -> float | None:
        return round(sum(self.times_ms) / len(self.times_ms), 2) if self.times_ms else None


@dataclass
class PortCheckResult:
    """Resultado de «Comprobar un puerto» (acción 15)."""

    host: str
    port: int
    resolved_ip: str | None = None
    state: NetState = NetState.UNVERIFIED  # REACHABLE=abierto · PORT_CLOSED=rechazado · resto=indeterminado
    latency_ms: float | None = None
    timeout_s: float = 3.0
    label: str = ""                # «Abierto», «Cerrado» o «Indeterminado»
    summary: str = ""
    technical: str = ""
    collected_at: str = ""


# ---------------------------------------------------------------------------------------
# Funciones puras (se prueban con textos de ejemplo)
# ---------------------------------------------------------------------------------------

_REPLY_RE = re.compile(r"(?i)\bttl\s*[=:]\s*\d+")
# «time=0.045 ms», «time<1ms» (Windows en inglés), «tiempo<1m» (Windows en español)
_TIME_RE = re.compile(r"([=<])\s*(\d+(?:[.,]\d+)?)\s*ms?\b", re.IGNORECASE)


def build_ping_command(host: str, count: int, timeout_s: int, platform: str | None = None) -> list[str]:
    """Arma el comando `ping` del sistema como lista (sin shell, el destino no se interpreta)."""
    plat = platform or sys.platform
    if plat.startswith("win"):
        return ["ping", "-n", str(count), "-w", str(timeout_s * 1000), host]
    if plat == "darwin":
        return ["ping", "-c", str(count), "-W", str(timeout_s * 1000), host]
    return ["ping", "-c", str(count), "-W", str(timeout_s), host]


def parse_ping_output(text: str) -> tuple[int, list[float], bool]:
    """Cuenta respuestas reales y sus tiempos en ms.

    Una respuesta es una línea con TTL: así «Destination host unreachable» o «Request timed out»
    (que Windows imprime sin TTL) no se cuentan como éxito. Devuelve (respuestas, tiempos, hubo «<1 ms»).
    """
    received = 0
    times: list[float] = []
    sub_ms = False
    for line in text.splitlines():
        if not _REPLY_RE.search(line):
            continue
        received += 1
        match = _TIME_RE.search(line)
        if match:
            times.append(float(match.group(2).replace(",", ".")))
            sub_ms = sub_ms or match.group(1) == "<"
    return received, times, sub_ms


def classify_series(sent: int, received: int) -> Outcome:
    """Todas respondieron, algunas, o ninguna."""
    if sent > 0 and received == sent:
        return Outcome.RESPONDS
    if received > 0:
        return Outcome.PARTIAL
    return Outcome.NO_RESPONSE


def classify_port_state(state: NetState) -> tuple[str, str]:
    """(etiqueta corta, explicación) de lo observado al conectar a un puerto TCP."""
    if state == NetState.REACHABLE:
        return "Abierto", "La conexión fue aceptada: hay un servicio escuchando en ese puerto."
    if state == NetState.PORT_CLOSED:
        return (
            "Cerrado",
            "La conexión fue rechazada: el equipo respondió, pero ningún servicio escucha en ese puerto.",
        )
    if state == NetState.NO_RESPONSE:
        return (
            "Indeterminado",
            "Sin respuesta dentro del plazo. No se puede saber si el puerto está abierto o cerrado: "
            "puede haber un cortafuegos que descarta el tráfico, un problema de ruta o un equipo lento.",
        )
    if state == NetState.UNRESOLVED:
        return "Indeterminado", "No se pudo resolver el nombre: no se llegó a probar el puerto."
    return "Indeterminado", "La conexión falló por una causa distinta; revisa el detalle técnico."


def _default_runner(args: list[str], timeout_s: float) -> tuple[str, int]:
    """Ejecuta un programa sin shell y devuelve (salida, código). Lanza FileNotFoundError si no existe."""
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    proc = subprocess.run(  # noqa: S603 - lista de argumentos validada, sin shell
        args, capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"}, **extra,
    )
    return (proc.stdout + proc.stderr).decode("utf-8", errors="replace"), proc.returncode


def _new_result(action_id: int, target: str, status: Status, started: str, start: float, **kw) -> OperationResult:
    return OperationResult(
        operation_id=f"OP-{uuid.uuid4().hex[:8]}", action_id=action_id, target=target, status=status,
        started_at=started, elapsed_ms=int((time.perf_counter() - start) * 1000), **kw,
    )


def _invalid(action_id: int, target: str, message: str, started: str, start: float) -> OperationResult:
    return _new_result(
        action_id, target, Status.ERROR, started, start,
        error=ErrorInfo(ErrorCode.INVALID_INPUT, message, "Corrige el dato e inténtalo de nuevo."),
    )


# ---------------------------------------------------------------------------------------
# Servicios
# ---------------------------------------------------------------------------------------


class ConnectivityService:
    """Acción 14: comprobar respuesta y medir el tiempo hacia un destino."""

    @classmethod
    def test(
        cls,
        host: str,
        method: str = "ICMP",
        port: int | None = None,
        cancel_token: CancelToken | None = None,
        runner: Callable[[list[str], float], tuple[str, int]] | None = None,
    ) -> OperationResult:
        """Prueba `host` por ICMP (ping del sistema) o TCP (conexión a `port`)."""
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        start = time.perf_counter()
        host = host.strip()
        ok, msg = validate_ip_or_host(host)
        if not ok:
            return _invalid(14, host or "—", msg, started, start)
        if method == "TCP":
            ok, msg = validate_port(port if port is not None else "")
            if not ok:
                return _invalid(14, host, msg, started, start)
            result = cls._tcp_series(host, int(port), cancel_token)
        else:
            result = cls._icmp(host, runner or _default_runner)

        notes = [result.summary]
        status = Status.ERROR if result.outcome == Outcome.ERROR else Status.OK
        error = None
        if result.outcome == Outcome.ERROR:
            error = ErrorInfo(
                ErrorCode.COMMAND_FAILED, result.summary,
                "Prueba el método TCP o revisa que el programa ping esté instalado.", result.technical,
            )
        return _new_result(
            14, host, status, started, start, result=result, error=error, executed=True,
            verified=result.outcome != Outcome.ERROR, notes=notes,
        )

    @staticmethod
    def _icmp(host: str, runner: Callable[[list[str], float], tuple[str, int]]) -> ConnectivityResult:
        args = build_ping_command(host, PING_COUNT, PING_TIMEOUT_S)
        result = ConnectivityResult(
            method="ICMP", host=host, sent=PING_COUNT, command=" ".join(args),
            collected_at=time.strftime("%H:%M:%S"),
        )
        try:
            result.resolved_ip = socket.getaddrinfo(host, None)[0][4][0]
        except socket.gaierror as exc:
            result.sent, result.outcome = 0, Outcome.UNRESOLVED
            result.summary = f"No se pudo resolver «{host}»: no se envió ningún paquete."
            result.technical = f"gaierror: {exc}"
            return result
        try:
            text, code = runner(args, PING_COUNT * PING_TIMEOUT_S + 5)
        except FileNotFoundError:
            result.sent, result.outcome = 0, Outcome.ERROR
            result.summary = "El programa «ping» no está disponible en esta computadora."
            result.technical = "FileNotFoundError: ping"
            return result
        except subprocess.TimeoutExpired:
            result.sent, result.outcome = 0, Outcome.ERROR
            result.summary = "La prueba de ping no terminó a tiempo."
            result.technical = "TimeoutExpired"
            return result

        result.received, result.times_ms, result.sub_ms_replies = parse_ping_output(text)
        result.technical = f"código de salida {code}"
        result.outcome = classify_series(PING_COUNT, result.received)
        if result.outcome == Outcome.RESPONDS:
            result.summary = f"Responde por ICMP: {result.received} de {result.sent} paquetes."
        elif result.outcome == Outcome.PARTIAL:
            result.summary = (
                f"Respuesta parcial por ICMP: {result.received} de {result.sent} paquetes "
                f"({result.loss_percent:g} % de pérdida)."
            )
        else:
            result.summary = (
                "Sin respuesta por ICMP en el plazo. Eso no significa que el equipo esté apagado: "
                "muchos equipos y cortafuegos bloquean el ping. Prueba el método TCP."
            )
        return result

    @staticmethod
    def _tcp_series(host: str, port: int, cancel_token: CancelToken | None) -> ConnectivityResult:
        result = ConnectivityResult(
            method="TCP", host=host, port=port, sent=0, command=f"connect({host}, {port}) × {PING_COUNT}",
            collected_at=time.strftime("%H:%M:%S"),
        )
        states: list[NetState] = []
        for _ in range(PING_COUNT):
            if cancel_token is not None and cancel_token.is_cancelled():
                break
            attempt = NetworkProbe.attempt(host, port, TCP_SERIES_TIMEOUT_S)
            result.sent += 1
            states.append(attempt.state)
            result.resolved_ip = result.resolved_ip or attempt.resolved_ip
            result.technical = attempt.detail or result.technical
            if attempt.state == NetState.REACHABLE and attempt.latency_ms is not None:
                result.received += 1
                result.times_ms.append(attempt.latency_ms)
            elif attempt.state == NetState.UNRESOLVED:
                break
            time.sleep(0.2)

        if NetState.UNRESOLVED in states:
            result.outcome = Outcome.UNRESOLVED
            result.summary = f"No se pudo resolver «{host}»: no se intentó ninguna conexión."
        elif result.received:
            result.outcome = classify_series(result.sent, result.received)
            word = "Responde" if result.outcome == Outcome.RESPONDS else "Respuesta parcial"
            result.summary = f"{word} por TCP al puerto {port}: {result.received} de {result.sent} conexiones aceptadas."
        elif states and all(s == NetState.PORT_CLOSED for s in states):
            result.outcome = Outcome.REFUSED
            result.summary = (
                f"El equipo respondió, pero rechazó el puerto {port}: está alcanzable y no hay servicio en ese puerto."
            )
        elif NetState.NO_RESPONSE in states:
            result.outcome = Outcome.NO_RESPONSE
            result.summary = (
                f"Sin respuesta al puerto {port} en {TCP_SERIES_TIMEOUT_S} s. Eso no significa que el equipo "
                "esté apagado: puede haber un cortafuegos o un problema de ruta."
            )
        else:
            result.outcome = Outcome.ERROR
            result.summary = "La conexión falló por una causa no clasificada; revisa el detalle técnico."
        return result


class PortCheckService:
    """Acción 15: comprobar UN puerto TCP y distinguir abierto, rechazado e indeterminado."""

    @classmethod
    def check(
        cls,
        host: str,
        port: int | str,
        timeout_s: float = 3.0,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        start = time.perf_counter()
        host = host.strip()
        ok, msg = validate_ip_or_host(host)
        if not ok:
            return _invalid(15, host or "—", msg, started, start)
        ok, msg = validate_port(port)
        if not ok:
            return _invalid(15, host, msg, started, start)
        port_n = int(port)

        attempt = NetworkProbe.attempt(host, port_n, float(timeout_s))
        label, explanation = classify_port_state(attempt.state)
        result = PortCheckResult(
            host=host, port=port_n, resolved_ip=attempt.resolved_ip, state=attempt.state,
            latency_ms=attempt.latency_ms, timeout_s=float(timeout_s), label=label, summary=explanation,
            technical=attempt.detail, collected_at=time.strftime("%H:%M:%S"),
        )
        finding = f"{host}:{port_n} → {label}"
        if attempt.state == NetState.REACHABLE and attempt.latency_ms is not None:
            finding += f" ({attempt.latency_ms:g} ms)"
        return _new_result(
            15, f"{host}:{port_n}", Status.OK, started, start, result=result, executed=True, verified=True,
            notes=[finding],
        )
