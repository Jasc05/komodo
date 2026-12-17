"""Envoltorio y protocolo de ejecución de comandos remotos sobre SSH."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

import paramiko

from komodo.core.errors import CommandTimeoutError
from komodo.core.tasks import CancelToken

MAX_OUTPUT_BYTES = 1024 * 1024  # Límite de 1 MiB de salida para evitar agotamiento de memoria


@dataclass
class CommandResult:
    """Resultado de la ejecución de un comando en un equipo remoto o simulado."""

    stdout: str
    stderr: str
    exit_code: int
    elapsed_ms: int


class CommandRunner(Protocol):
    """Protocolo formal para ejecutar comandos remotos (permite usar fakes en tests)."""

    def run(
        self,
        cmd: str,
        timeout: float = 20.0,
        cancel_token: CancelToken | None = None,
    ) -> CommandResult:
        """Ejecuta un comando y devuelve CommandResult."""
        ...


class SSHCommandRunner:
    """Ejecutor de comandos sobre un SSHClient de Paramiko sin llamadas bloqueantes."""

    # Espera mínima configurable en Ajustes: equipos lentos (p. ej. PowerShell en frío) la necesitan
    default_timeout_s: float = 20.0

    def __init__(self, client: paramiko.SSHClient) -> None:
        self.client = client

    def run(
        self,
        cmd: str,
        timeout: float = 20.0,
        cancel_token: CancelToken | None = None,
    ) -> CommandResult:
        """Ejecuta un comando en un canal interactivo sondeado sin bloquear recv_exit_status()."""
        transport = self.client.get_transport()
        if transport is None or not transport.is_active():
            raise ConnectionResetError("La conexión SSH ya no se encuentra activa.")

        channel = transport.open_session()
        channel.setblocking(False)
        start_time = time.perf_counter()
        timeout = max(float(timeout), float(self.default_timeout_s))
        deadline = start_time + timeout

        channel.exec_command(cmd)

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        stdout_len = 0
        stderr_len = 0

        while True:
            # 1. Comprobar cancelación
            if cancel_token and cancel_token.is_cancelled():
                channel.close()
                raise InterruptedError("La ejecución del comando fue cancelada por el usuario.")

            # 2. Comprobar tiempo de espera
            now = time.perf_counter()
            if now > deadline:
                channel.close()
                raise CommandTimeoutError(f"El comando excedió el tiempo límite de {timeout} segundos.")

            # 3. Leer stdout disponible
            while channel.recv_ready():
                chunk = channel.recv(4096)
                if not chunk:
                    break
                if stdout_len < MAX_OUTPUT_BYTES:
                    stdout_chunks.append(chunk)
                    stdout_len += len(chunk)

            # 4. Leer stderr disponible
            while channel.recv_stderr_ready():
                chunk = channel.recv_stderr(4096)
                if not chunk:
                    break
                if stderr_len < MAX_OUTPUT_BYTES:
                    stderr_chunks.append(chunk)
                    stderr_len += len(chunk)

            # 5. Comprobar si el proceso remoto ya finalizó
            if channel.exit_status_ready():
                # Drenar datos residuales que hayan llegado tras finalizar
                while channel.recv_ready():
                    chunk = channel.recv(4096)
                    if chunk and stdout_len < MAX_OUTPUT_BYTES:
                        stdout_chunks.append(chunk)
                        stdout_len += len(chunk)
                while channel.recv_stderr_ready():
                    chunk = channel.recv_stderr(4096)
                    if chunk and stderr_len < MAX_OUTPUT_BYTES:
                        stderr_chunks.append(chunk)
                        stderr_len += len(chunk)

                exit_code = channel.recv_exit_status()
                channel.close()
                break

            time.sleep(0.05)

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        stdout_str = b"".join(stdout_chunks).decode("utf-8-sig", errors="replace")
        stderr_str = b"".join(stderr_chunks).decode("utf-8-sig", errors="replace")

        return CommandResult(
            stdout=stdout_str,
            stderr=stderr_str,
            exit_code=exit_code,
            elapsed_ms=elapsed_ms,
        )
