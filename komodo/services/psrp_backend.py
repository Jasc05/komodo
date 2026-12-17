"""Transporte PSRP (PowerShell Remoting Protocol) sobre WinRM para administrar Windows (BOSGAME-SRV).

El manual del semestral fija el mecanismo: PSRP sobre WinRM en el puerto TCP 5985 (HTTP de la LAN), autenticación
NTLM y cifrado de mensajes obligatorio (`encryption="always"`). `pywinrm` usa WinRS y la cuenta estudiantil no
está autorizada para eso; `pypsrp` abre un *runspace* de PowerShell, que sí lo está.

Diseño:
  * Una sola sesión persistente (`RunspacePool` abierto al conectar). Cada comando crea un `PowerShell` nuevo
    dentro de ese runspace, así que no se paga la negociación NTLM en cada consulta.
  * `PsrpCommandRunner` cumple el protocolo `CommandRunner` que ya usan los adaptadores: recibe el mismo
    `powershell.exe -EncodedCommand …` que se generaba para SSH, lo decodifica y lo ejecuta DENTRO del runspace.
    Así los scripts de los adaptadores (CIM, archivos, servicios) no cambian.
  * PSRP no tiene «código de salida» como un proceso: las palabras `exit N` de los scripts se convierten en
    `$global:LASTEXITCODE=N; return` y el ejecutor añade una marca final con el valor, de modo que el contrato
    `CommandResult.exit_code` se mantiene.
  * La espera es por sondeo corto: se puede cancelar y el plazo es real (se detiene la tubería remota).
"""

from __future__ import annotations

import base64
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from komodo.core.errors import CommandTimeoutError
from komodo.core.tasks import CancelToken
from komodo.services.ssh_backend import MAX_OUTPUT_BYTES, CommandResult

RC_MARK = "##KOMODO_RC:"
ERR_MARK = "##KOMODO_ERR:"
POLL_S = 1  # segundos que el servidor retiene cada sondeo (también la rapidez de la cancelación)

_ENCODED = re.compile(r"-EncodedCommand\s+([A-Za-z0-9+/=]+)", re.IGNORECASE)
_EXIT = re.compile(r"\bexit\s+(\d+)")


# ---------------------------------------------------------------------------------------------
# Traducción de comandos (funciones puras, con pruebas)
# ---------------------------------------------------------------------------------------------


def unwrap_ps_command(cmd: str) -> str:
    """`powershell.exe … -EncodedCommand <b64>` → el guion en texto; cualquier otra cosa se deja igual.

    Un comando nativo (p. ej. `cmd.exe /c ver`) también se ejecuta bien desde PowerShell.
    """
    text = cmd.strip()
    match = _ENCODED.search(text)
    if match and text.lower().startswith("powershell"):
        return base64.b64decode(match.group(1)).decode("utf-16-le")
    return text


def wrap_script(script: str) -> str:
    """Guion → guion ejecutable en el runspace, que siempre termina con la marca del código de salida.

    `exit N` no sirve en un runspace compartido (cerraría la sesión o se perdería el valor), de modo que se
    sustituye por la asignación de `$LASTEXITCODE` y `return`.
    """
    body = _EXIT.sub(lambda m: f"$global:LASTEXITCODE={m.group(1)};return", script)
    return (
        "$global:LASTEXITCODE=0;"
        "try{&{" + body + "\n}}"
        f"catch{{'{ERR_MARK}'+$_.Exception.Message;$global:LASTEXITCODE=1}};"
        f"'{RC_MARK}'+$global:LASTEXITCODE"
    )


def split_result(lines: list[str]) -> tuple[str, int | None, str]:
    """Salida del runspace → (stdout sin marcas, código de salida o None si no llegó la marca, error del guion)."""
    out: list[str] = []
    code: int | None = None
    error = ""
    for line in lines:
        for piece in str(line).split("\n"):
            clean = piece.rstrip("\r")
            if clean.startswith(RC_MARK):
                try:
                    code = int(clean[len(RC_MARK):].strip() or "0")
                except ValueError:
                    code = 1
            elif clean.startswith(ERR_MARK):
                error = clean[len(ERR_MARK):].strip()
            else:
                out.append(clean)
    return "\n".join(out).strip("\n") + ("\n" if out else ""), code, error


# ---------------------------------------------------------------------------------------------
# Conexión
# ---------------------------------------------------------------------------------------------


class PsrpConnectionError(Exception):
    """No se pudo abrir el runspace (red, autenticación o permisos); conserva la excepción original."""


@dataclass
class PsrpOptions:
    host: str
    port: int = 5985
    username: str = ""
    password: str = ""
    connect_timeout_s: float = 6.0
    operation_timeout_s: int = 20


class PsrpConnection:
    """Sesión PSRP persistente con un equipo Windows. Segura entre hilos: las órdenes se serializan."""

    # Fábricas sustituibles en las pruebas (la red real no se puede simular de otra forma)
    wsman_factory: Callable[..., Any] | None = None
    pool_factory: Callable[..., Any] | None = None

    def __init__(self, options: PsrpOptions) -> None:
        self.options = options
        self._wsman: Any = None
        self._pool: Any = None
        self._lock = threading.RLock()
        self.broken = False
        self.opened_at = ""

    # --- ciclo de vida ------------------------------------------------------------------------

    def open(self) -> None:
        from pypsrp.powershell import RunspacePool
        from pypsrp.wsman import WSMan

        o = self.options
        wsman_cls = self.wsman_factory or WSMan
        pool_cls = self.pool_factory or RunspacePool
        # HTTP (5985) con NTLM y cifrado de mensajes obligatorio, tal como exige el manual del laboratorio
        self._wsman = wsman_cls(
            o.host,
            port=o.port,
            username=o.username,
            password=o.password,
            ssl=False,
            auth="ntlm",
            encryption="always",
            connection_timeout=max(2, int(o.connect_timeout_s)),
            operation_timeout=int(o.operation_timeout_s),
            read_timeout=int(o.operation_timeout_s) + 25,
        )
        pool = pool_cls(self._wsman, min_runspaces=1, max_runspaces=1)
        try:
            pool.open()
        except Exception:
            self.close()
            raise
        self._pool = pool
        self.broken = False
        self.opened_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        # La contraseña ya no se necesita en nuestros objetos: la conserva solo la sesión NTLM de la biblioteca
        self.options.password = ""

    def close(self) -> None:
        pool, self._pool = self._pool, None
        self.broken = True
        if pool is not None:
            try:
                pool.close()
            except Exception:
                pass
        self._wsman = None

    @property
    def is_alive(self) -> bool:
        if self._pool is None or self.broken:
            return False
        try:
            from pypsrp.complex_objects import RunspacePoolState

            return getattr(self._pool, "state", RunspacePoolState.OPENED) == RunspacePoolState.OPENED
        except Exception:
            return not self.broken

    # --- ejecución ----------------------------------------------------------------------------

    def execute(self, script: str, timeout: float, cancel_token: CancelToken | None = None) -> tuple[list[str], str]:
        """Ejecuta `script` y devuelve (líneas de salida, texto de errores no terminantes).

        Lanza `CommandTimeoutError`, `InterruptedError` (cancelación) o la excepción de transporte original
        (y marca la sesión como rota) si se pierde la conexión.
        """
        from pypsrp.complex_objects import PSInvocationState
        from pypsrp.powershell import PowerShell

        with self._lock:
            pool = self._pool
            if pool is None or self.broken:
                raise ConnectionResetError("La sesión PSRP ya no se encuentra activa.")
            ps = PowerShell(pool)
            ps.add_script(script)
            ps.add_cmdlet("Out-String").add_parameter("Stream")
            deadline = time.monotonic() + timeout
            try:
                ps.begin_invoke()
                while ps.state == PSInvocationState.RUNNING:
                    if cancel_token is not None and cancel_token.is_cancelled():
                        self._stop(ps)
                        raise InterruptedError("La ejecución del comando fue cancelada por el usuario.")
                    if time.monotonic() > deadline:
                        self._stop(ps)
                        raise CommandTimeoutError(f"El comando excedió el tiempo límite de {timeout:g} segundos.")
                    ps.poll_invoke(timeout=POLL_S)
            except (InterruptedError, CommandTimeoutError):
                raise
            except Exception:
                self.broken = True
                raise
            errors = "\n".join(str(e) for e in getattr(ps.streams, "error", []) or [])
            return [str(x) for x in ps.output], errors

    @staticmethod
    def _stop(ps: Any) -> None:
        try:
            ps.stop()
        except Exception:
            pass


class PsrpCommandRunner:
    """Ejecutor compatible con `CommandRunner`: corre los guiones de los adaptadores dentro del runspace."""

    default_timeout_s: float = 20.0

    def __init__(self, connection: PsrpConnection) -> None:
        self.connection = connection

    def run(self, cmd: str, timeout: float = 20.0, cancel_token: CancelToken | None = None) -> CommandResult:
        timeout = float(timeout) if timeout else float(self.default_timeout_s)
        started = time.perf_counter()
        script = wrap_script(unwrap_ps_command(cmd))
        lines, errors = self.connection.execute(script, timeout, cancel_token)
        stdout, code, script_error = split_result(lines)
        stderr = (script_error + "\n" + errors).strip()
        if code is None:
            # Sin marca final: la tubería terminó con error antes de llegar al final del guion
            code = 1 if (errors or script_error) else 0
        stdout = stdout[:MAX_OUTPUT_BYTES]
        return CommandResult(stdout=stdout, stderr=stderr[:MAX_OUTPUT_BYTES], exit_code=code,
                             elapsed_ms=int((time.perf_counter() - started) * 1000))
