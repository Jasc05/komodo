"""Pruebas unitarias para el contrato de resultados y traducción de errores."""

from __future__ import annotations

import socket

from paramiko.ssh_exception import (
    AuthenticationException,
    BadHostKeyException,
)

from komodo.core.errors import translate_exception
from komodo.core.results import ErrorCode, OperationResult, Status


def test_operation_result_contract() -> None:
    res = OperationResult(
        operation_id="OP-12345678",
        action_id=1,
        target="bossgame",
        status=Status.OK,
        result={"equipos": 4},
        executed=True,
        verified=True,
    )
    assert res.operation_id == "OP-12345678"
    assert res.action_id == 1
    assert res.status == Status.OK
    assert res.executed is True
    assert res.verified is True
    assert res.error is None


def test_translate_exception_dns() -> None:
    exc = socket.gaierror(11001, "getaddrinfo failed")
    err = translate_exception(exc, {"target": "bossgame"})
    assert err.code == ErrorCode.HOST_UNRESOLVED
    assert "No se pudo resolver" in err.user_message


def test_translate_exception_connection_refused() -> None:
    exc = ConnectionRefusedError("Connection refused")
    err = translate_exception(exc, {"target": "raspi01", "port": 22})
    assert err.code == ErrorCode.CONNECTION_REFUSED
    assert "rechazó la conexión en el puerto 22" in err.user_message


def test_translate_exception_timeout() -> None:
    exc = TimeoutError("Timed out")
    err = translate_exception(exc, {"target": "raspi02"})
    assert err.code == ErrorCode.NO_RESPONSE
    assert "no respondió a tiempo" in err.user_message
    assert "NO significa" in err.user_message or "necesariamente" in err.user_message


def test_translate_exception_auth_failed() -> None:
    exc = AuthenticationException("Auth failed")
    err = translate_exception(exc, {"target": "bossgame", "user": "adminlab"})
    assert err.code == ErrorCode.AUTH_FAILED
    assert "Credenciales no aceptadas" in err.user_message


def test_translate_exception_host_key_changed() -> None:
    exc = BadHostKeyException("192.168.0.10", None, None)
    err = translate_exception(exc, {"target": "bossgame"})
    assert err.code == ErrorCode.HOST_KEY_CHANGED
    assert "huella digital" in err.user_message.lower()


def test_translate_exception_permission() -> None:
    exc = PermissionError("Permission denied")
    err = translate_exception(exc, {"path": "/srv/laboratorio/AMartinez"})
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert "Acceso denegado" in err.user_message
