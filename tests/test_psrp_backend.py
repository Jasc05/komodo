"""PSRP sin red: traducción de guiones, códigos de salida, tiempo límite, cancelación y parámetros de WinRM.

La conexión real con BOSGAME-SRV no se puede simular aquí; se sustituyen WSMan y RunspacePool por dobles
y se comprueba lo que KOMODO controla: cómo pide la sesión y cómo interpreta la respuesta.
"""

from __future__ import annotations

import base64
import time
from typing import Any

import pytest
from pypsrp.complex_objects import PSInvocationState, RunspacePoolState

from komodo.adapters.windows import ps_command
from komodo.core.tasks import CancelToken
from komodo.services import psrp_backend as pb
from komodo.services.ssh_backend import CommandTimeoutError


def test_unwrap_decodes_encoded_command() -> None:
    script = "Write-Output 'hola'; exit 3"
    assert pb.unwrap_ps_command(ps_command(script)).endswith(script)


def test_unwrap_keeps_native_commands() -> None:
    assert pb.unwrap_ps_command("cmd.exe /c ver") == "cmd.exe /c ver"


def test_unwrap_handles_non_ascii() -> None:
    script = "Write-Output 'canción ñ'"
    b64 = base64.b64encode(script.encode("utf-16-le")).decode()
    assert pb.unwrap_ps_command(f"powershell.exe -NoProfile -EncodedCommand {b64}") == script


def test_wrap_rewrites_exit_and_appends_marker() -> None:
    wrapped = pb.wrap_script("if($x){ exit 2 }\nWrite-Output 'ok'")
    assert "exit 2" not in wrapped
    assert "$global:LASTEXITCODE=2;return" in wrapped
    assert wrapped.rstrip().endswith("'##KOMODO_RC:'+$global:LASTEXITCODE")


def test_split_result_extracts_code_and_error() -> None:
    out, code, err = pb.split_result(["linea 1", "linea 2\r", "##KOMODO_ERR:boom", "##KOMODO_RC:7"])
    assert out == "linea 1\nlinea 2\n" and code == 7 and err == "boom"


def test_split_result_without_marker() -> None:
    out, code, err = pb.split_result(["solo salida"])
    assert out == "solo salida\n" and code is None and err == ""


# ---------------------------------------------------------------------------------------------
# Dobles de pypsrp
# ---------------------------------------------------------------------------------------------


class FakeWSMan:
    last: FakeWSMan | None = None

    def __init__(self, host: str, **kw: Any) -> None:
        self.host, self.kw = host, kw
        FakeWSMan.last = self


class FakePool:
    state = RunspacePoolState.OPENED
    opened = closed = False
    fail_open: Exception | None = None

    def __init__(self, wsman: Any, **kw: Any) -> None:
        self.wsman, self.kw = wsman, kw

    def open(self) -> None:
        if FakePool.fail_open:
            raise FakePool.fail_open
        self.opened = True

    def close(self) -> None:
        self.closed = True


class FakeShell:
    """Sustituye pypsrp.powershell.PowerShell: reproduce una salida programada."""

    script_output: list[str] = []
    runs_for_polls = 0
    raise_on_poll: Exception | None = None
    stopped = False

    def __init__(self, pool: Any) -> None:
        self.state = PSInvocationState.NOT_STARTED
        self.output: list[str] = []
        self.streams = type("S", (), {"error": []})()
        self.polls = 0

    def add_script(self, script: str) -> FakeShell:
        self.script = script
        return self

    def add_cmdlet(self, name: str) -> FakeShell:
        return self

    def add_parameter(self, *a: Any, **k: Any) -> FakeShell:
        return self

    def begin_invoke(self) -> None:
        self.state = PSInvocationState.RUNNING

    def poll_invoke(self, timeout: float = 1) -> None:
        time.sleep(0.01)
        if FakeShell.raise_on_poll:
            raise FakeShell.raise_on_poll
        self.polls += 1
        if self.polls > FakeShell.runs_for_polls:
            self.output = list(FakeShell.script_output)
            self.state = PSInvocationState.COMPLETED

    def stop(self) -> None:
        FakeShell.stopped = True
        self.state = PSInvocationState.STOPPED


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch):
    FakeShell.script_output, FakeShell.runs_for_polls = ["##KOMODO_RC:0"], 0
    FakeShell.raise_on_poll, FakeShell.stopped, FakePool.fail_open = None, False, None
    monkeypatch.setattr(pb.PsrpConnection, "wsman_factory", FakeWSMan)
    monkeypatch.setattr(pb.PsrpConnection, "pool_factory", FakePool)
    import pypsrp.powershell as mod

    monkeypatch.setattr(mod, "PowerShell", FakeShell)
    return FakeShell


def _conn(password: str = "p4ss") -> pb.PsrpConnection:
    conn = pb.PsrpConnection(pb.PsrpOptions(host="192.168.10.223", username="BOSGAME-SRV\\Semestral", password=password))
    conn.open()
    return conn


def test_open_uses_ntlm_http_and_mandatory_encryption(fakes) -> None:
    conn = _conn()
    kw = FakeWSMan.last.kw  # type: ignore[union-attr]
    assert kw["port"] == 5985 and kw["ssl"] is False
    assert kw["auth"] == "ntlm" and kw["encryption"] == "always"
    assert conn.is_alive
    # la contraseña no se conserva en las opciones de KOMODO
    assert conn.options.password == ""


def test_open_failure_propagates_and_closes(fakes) -> None:
    FakePool.fail_open = PermissionError("401")
    conn = pb.PsrpConnection(pb.PsrpOptions(host="h", username="u", password="x"))
    with pytest.raises(PermissionError):
        conn.open()
    assert not conn.is_alive


def test_runner_returns_stdout_and_exit_code(fakes) -> None:
    FakeShell.script_output = ["OK", "##KOMODO_RC:0"]
    runner = pb.PsrpCommandRunner(_conn())
    res = runner.run(ps_command("Write-Output 'OK'"), timeout=5)
    assert res.exit_code == 0 and res.stdout == "OK\n"


def test_runner_propagates_nonzero_exit(fakes) -> None:
    FakeShell.script_output = ["ERR:denied:no", "##KOMODO_RC:1"]
    res = pb.PsrpCommandRunner(_conn()).run(ps_command("exit 1"), timeout=5)
    assert res.exit_code == 1 and "ERR:denied" in res.stdout


def test_runner_script_exception_becomes_failure(fakes) -> None:
    FakeShell.script_output = ["##KOMODO_ERR:Acceso denegado", "##KOMODO_RC:1"]
    res = pb.PsrpCommandRunner(_conn()).run(ps_command("x"), timeout=5)
    assert res.exit_code == 1 and "Acceso denegado" in res.stderr


def test_timeout_stops_the_pipeline(fakes) -> None:
    FakeShell.runs_for_polls = 10_000
    runner = pb.PsrpCommandRunner(_conn())
    with pytest.raises(CommandTimeoutError):
        runner.run(ps_command("Start-Sleep 99"), timeout=0.1)
    assert FakeShell.stopped


def test_cancellation_stops_the_pipeline(fakes) -> None:
    FakeShell.runs_for_polls = 10_000
    token = CancelToken()
    token.cancel()
    with pytest.raises(InterruptedError):
        pb.PsrpCommandRunner(_conn()).run(ps_command("Start-Sleep 99"), timeout=5, cancel_token=token)
    assert FakeShell.stopped


def test_transport_error_marks_session_broken(fakes) -> None:
    FakeShell.raise_on_poll = ConnectionResetError("reset")
    conn = _conn()
    with pytest.raises(ConnectionResetError):
        pb.PsrpCommandRunner(conn).run(ps_command("x"), timeout=5)
    assert not conn.is_alive
    with pytest.raises(ConnectionResetError):
        pb.PsrpCommandRunner(conn).run(ps_command("x"), timeout=5)


def test_close_is_idempotent(fakes) -> None:
    conn = _conn()
    conn.close()
    conn.close()
    assert not conn.is_alive
