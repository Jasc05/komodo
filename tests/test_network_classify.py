"""Pruebas unitarias para el clasificador de errores de red TCP."""

from __future__ import annotations

import errno
import socket

from komodo.core.models import NetState
from komodo.services.network_probe import classify_connect_error


def test_classify_gaierror() -> None:
    exc = socket.gaierror(11001, "getaddrinfo failed")
    assert classify_connect_error(exc) == NetState.UNRESOLVED


def test_classify_connection_refused() -> None:
    exc = ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
    assert classify_connect_error(exc) == NetState.PORT_CLOSED

    # En Windows: WSAECONNREFUSED = 10061
    exc_win = OSError(10061, "Unknown error")
    assert classify_connect_error(exc_win) == NetState.PORT_CLOSED


def test_classify_timeouts() -> None:
    assert classify_connect_error(TimeoutError()) == NetState.NO_RESPONSE
    assert classify_connect_error(socket.timeout()) == NetState.NO_RESPONSE

    # Códigos de error de red inalcanzable y timeout
    for code in [10060, 10065, 10051, 110, 113, 101]:
        exc = OSError(code, "Network unreachable or timed out")
        assert classify_connect_error(exc) == NetState.NO_RESPONSE


def test_classify_other_error() -> None:
    exc = PermissionError("Permission denied")
    assert classify_connect_error(exc) == NetState.UNVERIFIED
