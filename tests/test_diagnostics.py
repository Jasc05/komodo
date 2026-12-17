"""Acciones 14 y 15: ping, clasificación de resultados y comprobación de puertos TCP (local)."""

from __future__ import annotations

import socket

import pytest

from komodo.core.models import NetState
from komodo.core.results import Status
from komodo.services.diagnostics_service import (
    ConnectivityService,
    Outcome,
    PortCheckService,
    build_ping_command,
    classify_port_state,
    classify_series,
    parse_ping_output,
)

LINUX_PING = """PING 192.168.1.10 (192.168.1.10) 56(84) bytes of data.
64 bytes from 192.168.1.10: icmp_seq=1 ttl=64 time=0.412 ms
64 bytes from 192.168.1.10: icmp_seq=2 ttl=64 time=0.380 ms
"""
WINDOWS_ES = """Respuesta desde 192.168.1.10: bytes=32 tiempo<1m TTL=128
Respuesta desde 192.168.1.10: bytes=32 tiempo=2ms TTL=128
Respuesta desde 192.168.1.1: Host de destino inaccesible.
Tiempo de espera agotado para esta solicitud.
"""


def test_parse_ping_linux() -> None:
    received, times, sub = parse_ping_output(LINUX_PING)
    assert received == 2 and times == [0.412, 0.38] and sub is False


def test_parse_ping_windows_spanish_counts_only_real_replies() -> None:
    received, times, sub = parse_ping_output(WINDOWS_ES)
    assert received == 2  # «Host de destino inaccesible» y «Tiempo de espera agotado» NO cuentan
    assert times == [1.0, 2.0] and sub is True


def test_ping_command_is_a_list_without_shell_interpretation() -> None:
    args = build_ping_command("192.168.1.10; rm -rf /", 4, 2, platform="linux")
    assert isinstance(args, list) and args[-1] == "192.168.1.10; rm -rf /"
    assert build_ping_command("h", 4, 2, platform="win32")[:3] == ["ping", "-n", "4"]


def test_classify_series_and_port_states() -> None:
    assert classify_series(4, 4) == Outcome.RESPONDS
    assert classify_series(4, 1) == Outcome.PARTIAL
    assert classify_series(4, 0) == Outcome.NO_RESPONSE
    assert classify_port_state(NetState.REACHABLE)[0] == "Abierto"
    assert classify_port_state(NetState.PORT_CLOSED)[0] == "Cerrado"
    assert classify_port_state(NetState.NO_RESPONSE)[0] == "Indeterminado"


def test_connectivity_icmp_no_response_is_not_reported_as_powered_off() -> None:
    def fake_runner(_args, _timeout):
        return "Request timed out.\n", 1

    res = ConnectivityService.test("127.0.0.1", "ICMP", runner=fake_runner)
    assert res.status == Status.OK
    assert res.result.outcome == Outcome.NO_RESPONSE
    assert "apagado" in res.result.summary and "no significa" in res.result.summary.lower()
    assert res.result.avg_ms is None  # sin respuestas no hay tiempos inventados


def test_connectivity_icmp_success_measures_ms() -> None:
    res = ConnectivityService.test("127.0.0.1", "ICMP", runner=lambda *_: (LINUX_PING, 0))
    assert res.result.received == 2 and res.result.min_ms == 0.38


@pytest.mark.parametrize("host", ["", "999.1.1.1", "a b"])
def test_invalid_destination_is_rejected_without_probing(host: str) -> None:
    for res in (ConnectivityService.test(host), PortCheckService.check(host, 22)):
        assert res.status == Status.ERROR
        assert res.executed is False


@pytest.mark.parametrize("port", [0, 65536, "abc", -1])
def test_invalid_port_is_rejected(port) -> None:
    assert PortCheckService.check("127.0.0.1", port).status == Status.ERROR
    assert ConnectivityService.test("127.0.0.1", "TCP", port).status == Status.ERROR


def test_port_open_vs_closed_on_loopback() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    open_port = server.getsockname()[1]
    try:
        opened = PortCheckService.check("127.0.0.1", open_port, 2)
        assert opened.result.state == NetState.REACHABLE and opened.result.label == "Abierto"
        assert opened.result.latency_ms is not None
    finally:
        server.close()
    closed = PortCheckService.check("127.0.0.1", open_port, 2)
    assert closed.result.state == NetState.PORT_CLOSED and closed.result.label == "Cerrado"
    assert closed.result.latency_ms is None


def test_unresolvable_name_is_indeterminate() -> None:
    res = PortCheckService.check("host-que-no-existe.invalid", 22, 1)
    assert res.status == Status.OK and res.result.label == "Indeterminado"


def test_tcp_connectivity_accepts_then_refuses() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    port = server.getsockname()[1]
    try:
        ok = ConnectivityService.test("127.0.0.1", "TCP", port)
        assert ok.result.outcome == Outcome.RESPONDS and ok.result.received == ok.result.sent
    finally:
        server.close()
    refused = ConnectivityService.test("127.0.0.1", "TCP", port)
    assert refused.result.outcome == Outcome.REFUSED
