"""Servicios del sistema: consultar (16), iniciar (17), detener (18) y reiniciar (19).

Regla central: un código de salida NO prueba el resultado. Tras cada orden se vuelve a consultar
el estado real y solo entonces se declara verificado, con la transición observada como evidencia.
"""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass, field
from enum import Enum

from komodo.adapters.base import OSAdapter, ServiceInfo, ServiceList, ServiceState
from komodo.config.constants import SERVICE_POLL_S, SERVICE_WAIT_S
from komodo.core.models import Device, NetState, OSKind
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.services.network_probe import NetworkProbe
from komodo.services.remote_query import run_remote_query
from komodo.services.service_policy import authorize, names_to_query

ACTION_IDS = {"start": 17, "stop": 18, "restart": 19}
ACTION_TEXT = {"start": "iniciar", "stop": "detener", "restart": "reiniciar"}


class ActionOutcome(str, Enum):
    VERIFIED = "verified"          # el estado final coincide con lo pedido
    UNCHANGED = "unchanged"        # ya estaba así: no se envió nada
    NOT_REACHED = "not_reached"    # se envió la orden pero el estado no es el esperado
    UNVERIFIABLE = "unverifiable"  # quedó activo, pero no se pudo probar que reinició
    DENIED = "denied"              # permisos insuficientes
    NOT_FOUND = "not_found"        # el servicio no existe en el equipo


@dataclass
class PortEvidence:
    """Comprobación TCP asociada, hecha desde esta computadora tras la acción."""

    host: str
    port: int
    label: str                     # Abierto / Cerrado / Indeterminado
    latency_ms: float | None
    expected_open: bool
    consistent: bool
    detail: str = ""


@dataclass
class ServiceActionResult:
    """Todo lo que demuestra una acción sobre un servicio (acciones 17 a 19)."""

    action: str
    name: str
    device: str
    command: str = ""
    sent: bool = False
    exit_code: int | None = None
    response: str = ""             # salida/errores de la orden, tal como respondió el equipo
    response_first_try: str = ""   # respuesta de la orden directa si hubo que reintentar con sudo -n
    before: ServiceInfo | None = None
    after: ServiceInfo | None = None
    transitions: list[tuple[float, str]] = field(default_factory=list)  # (segundos, estado)
    outcome: ActionOutcome = ActionOutcome.NOT_REACHED
    verdict: str = ""
    port: PortEvidence | None = None
    collected_at: str = ""


def _label(info: ServiceInfo | None) -> str:
    if info is None:
        return "desconocido"
    return info.state_raw or info.state.value


def _reached(action: str, before: ServiceInfo, after: ServiceInfo) -> bool:
    if action == "stop":
        return after.state == ServiceState.INACTIVE
    if after.state != ServiceState.ACTIVE:
        return False
    if action == "restart":
        return _restarted(before, after) is not False
    return True


def _restarted(before: ServiceInfo, after: ServiceInfo) -> bool | None:
    """True/False si se pudo comparar el proceso o la marca de inicio; None si no hay con qué."""
    if before.state != ServiceState.ACTIVE:
        return True  # estaba detenido: que ahora esté activo ya es un arranque nuevo
    if before.pid and after.pid:
        return before.pid != after.pid
    if before.since_token and after.since_token:
        return before.since_token != after.since_token
    return None


class ServiceAdminService:
    """Una función por acción; devuelven OperationResult y nunca lanzan excepciones."""

    @classmethod
    def list_services(
        cls, device: Device, practice: list[str] | None = None, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        """Acción 16: estado real de los servicios habituales y de los de práctica."""
        practice = list(practice or [])
        names = names_to_query(device.os_kind, practice)

        def query(adapter: OSAdapter) -> ServiceList:
            items = adapter.service_status(names)
            return ServiceList(
                items=items, practice=practice, collected_at=time.strftime("%H:%M:%S"),
                source=(
                    "Win32_Service (CIM)" if device.os_kind.value == "windows"
                    else "systemctl show (systemd)"
                ),
                notes=["El estado se pregunta al sistema por nombre; no se deduce a partir de puertos abiertos."],
            )

        return run_remote_query(
            device, 16, query,
            is_usable=lambda r: any(i.state != ServiceState.UNKNOWN for i in r.items),
            unusable_hint="Comprueba que el equipo use systemd (Linux) o que CIM responda (Windows).",
            cancel_token=cancel_token,
        )

    @classmethod
    def control(
        cls,
        device: Device,
        action: str,
        name: str,
        authorized: list[str],
        use_sudo: bool = False,
        port: int | None = None,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        """Acciones 17 a 19: inicia, detiene o reinicia un servicio de práctica y verifica."""
        action_id = ACTION_IDS[action]
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        ok, msg = authorize(name, device.os_kind, authorized)
        if not ok:
            return OperationResult(
                operation_id=f"OP-{int(time.time() * 1000) % 10**8:08d}", action_id=action_id,
                target=device.name, status=Status.ERROR, started_at=started, executed=False,
                error=ErrorInfo(ErrorCode.INVALID_INPUT, msg, "Elige un servicio de práctica autorizado."),
            )

        res = run_remote_query(
            device, action_id,
            lambda adapter: cls._run(adapter, device, action, name, use_sudo, cancel_token),
            cancel_token=cancel_token,
        )
        if res.status != Status.OK or not isinstance(res.result, ServiceActionResult):
            return res
        data: ServiceActionResult = res.result
        if port is not None and data.sent and not (cancel_token and cancel_token.is_cancelled()):
            data.port = cls._check_port(device.ip, port, action, data)
        return cls._finalize(res, data)

    # ------------------------------------------------------------------ internos

    @staticmethod
    def _run(
        adapter: OSAdapter, device: Device, action: str, name: str, use_sudo: bool,
        cancel_token: CancelToken | None,
    ) -> ServiceActionResult:
        data = ServiceActionResult(action=action, name=name, device=device.name,
                                   collected_at=time.strftime("%H:%M:%S"))
        data.command = adapter.describe_service_control(action, name, use_sudo)
        before = adapter.service_status([name])[0]
        data.before = before
        if before.state == ServiceState.NOT_FOUND:
            data.outcome = ActionOutcome.NOT_FOUND
            data.verdict = f"«{name}» no está instalado en {device.name}: no se envió ninguna orden."
            return data
        if (action == "start" and before.state == ServiceState.ACTIVE) or (
            action == "stop" and before.state == ServiceState.INACTIVE
        ):
            data.after = before
            data.outcome = ActionOutcome.UNCHANGED
            word = "activo" if action == "start" else "detenido"
            data.verdict = f"El servicio ya estaba {word} ({_label(before)}): no se envió ninguna orden."
            return data

        t0 = time.monotonic()
        response = adapter.service_control(action, name, use_sudo)
        if response.permission_denied and device.os_kind == OSKind.LINUX and not use_sudo:
            # Cuenta restringida: si polkit no autoriza la orden directa, se prueba `sudo -n` (sin pedir clave)
            # solo para este servicio de práctica ya autorizado; la evidencia deja constancia de la orden usada.
            first = (response.stderr or response.stdout).strip()
            response = adapter.service_control(action, name, True)
            data.command = adapter.describe_service_control(action, name, True)
            data.response_first_try = first
        data.sent, data.exit_code = True, response.exit_code
        data.response = (response.stderr or response.stdout).strip()
        if response.permission_denied:
            data.outcome = ActionOutcome.DENIED
            data.after = adapter.service_status([name])[0]
            data.verdict = "El equipo rechazó la orden por falta de permisos; el estado no cambió."
            return data

        # Volver a consultar el estado real hasta que sea el esperado o se agote la espera
        deadline = t0 + SERVICE_WAIT_S
        after = before
        while True:
            after = adapter.service_status([name])[0]
            label = _label(after)
            if not data.transitions or data.transitions[-1][1] != label:
                data.transitions.append((round(time.monotonic() - t0, 1), label))
            if _reached(action, before, after) or time.monotonic() >= deadline:
                break
            if cancel_token is not None and cancel_token.is_cancelled():
                raise InterruptedError("cancelada durante la verificación")
            time.sleep(SERVICE_POLL_S)
        data.after = after
        ServiceAdminService._judge(data, before, after)
        return data

    @staticmethod
    def _judge(data: ServiceActionResult, before: ServiceInfo, after: ServiceInfo) -> None:
        action, code = data.action, data.exit_code
        was, now = _label(before), _label(after)
        if _reached(action, before, after):
            data.outcome = ActionOutcome.VERIFIED
            if action == "start":
                data.verdict = f"Verificado: el servicio pasó de «{was}» a «{now}»."
            elif action == "stop":
                data.verdict = f"Verificado: el servicio pasó de «{was}» a «{now}» (detenido)."
            else:
                if before.state == ServiceState.ACTIVE:
                    why = (f"el proceso cambió de PID {before.pid} a {after.pid}" if before.pid and after.pid
                           and before.pid != after.pid else "su marca de inicio cambió")
                    data.verdict = f"Verificado: el servicio reinició ({why}) y está «{now}»."
                else:
                    data.verdict = f"Verificado: estaba «{was}» y ahora está «{now}»."
            return
        if action == "restart" and after.state == ServiceState.ACTIVE:
            data.outcome = ActionOutcome.UNVERIFIABLE
            data.verdict = (
                f"El servicio está «{now}», pero el PID no cambió ({after.pid}): no se pudo comprobar que "
                "haya reiniciado."
            )
            return
        data.outcome = ActionOutcome.NOT_REACHED
        goal = "detenido" if action == "stop" else "activo"
        proof = (
            "La orden terminó con código 0, pero el código de salida por sí solo no prueba el estado: "
            if code == 0 else f"La orden terminó con código {code}. "
        )
        data.verdict = f"{proof}el servicio sigue «{now}» y no quedó {goal} tras {SERVICE_WAIT_S} s."

    @staticmethod
    def _check_port(host: str, port: int, action: str, data: ServiceActionResult) -> PortEvidence:
        attempt = NetworkProbe.attempt(host, port, 3.0)
        label = {NetState.REACHABLE: "Abierto", NetState.PORT_CLOSED: "Cerrado"}.get(attempt.state, "Indeterminado")
        expected_open = action != "stop"
        if attempt.state == NetState.REACHABLE:
            consistent = expected_open
        elif attempt.state == NetState.PORT_CLOSED:
            consistent = not expected_open
        else:
            consistent = False  # sin respuesta no confirma nada
        return PortEvidence(host, port, label, attempt.latency_ms, expected_open, consistent, attempt.detail)

    @staticmethod
    def _finalize(res: OperationResult, data: ServiceActionResult) -> OperationResult:
        outcome = data.outcome
        notes = [data.verdict]
        if data.response_first_try:
            notes.append(
                "La orden directa fue rechazada por permisos; se reintentó una vez con «sudo -n» solo sobre este "
                f"servicio de práctica autorizado. Respuesta inicial: {data.response_first_try[:160]}"
            )
        if data.port is not None:
            p = data.port
            expect = "abierto" if p.expected_open else "cerrado"
            fit = "coherente" if p.consistent else "no confirma"
            notes.append(f"Comprobación asociada {p.host}:{p.port} → {p.label} ({fit} con el esperado: {expect}).")
        if outcome in (ActionOutcome.VERIFIED, ActionOutcome.UNCHANGED):
            return dataclasses.replace(res, executed=data.sent, verified=True, notes=notes)
        codes = {
            ActionOutcome.DENIED: (
                ErrorCode.PERMISSION_DENIED,
                "Permisos insuficientes para controlar el servicio.",
                "En Linux pide al docente permiso sudo sin contraseña y actívalo en Ajustes; "
                "en Windows entra con una cuenta administradora.",
            ),
            ActionOutcome.NOT_FOUND: (
                ErrorCode.INVALID_INPUT, data.verdict, "Comprueba el nombre exacto del servicio de práctica.",
            ),
            ActionOutcome.NOT_REACHED: (
                ErrorCode.COMMAND_FAILED, data.verdict,
                "Revisa el estado y los registros del servicio en el equipo (journalctl / Visor de eventos).",
            ),
            ActionOutcome.UNVERIFIABLE: (
                ErrorCode.PARSE_ERROR, data.verdict, "Compara con la hora de inicio del servicio en el equipo.",
            ),
        }
        code, message, step = codes[outcome]
        status = Status.WARNING if outcome == ActionOutcome.UNVERIFIABLE else Status.ERROR
        return dataclasses.replace(
            res, status=status, executed=data.sent, verified=False, notes=notes,
            error=ErrorInfo(code, message, step, data.response[:300]),
        )





def describe_control(device: Device, action: str, name: str, use_sudo: bool = False) -> str:
    """Instrucción real que se enviará (se muestra al confirmar). No abre ninguna conexión."""
    from komodo.adapters.factory import adapter_for

    return adapter_for(device.os_kind, None).describe_service_control(action, name, use_sudo)  # type: ignore[arg-type]
