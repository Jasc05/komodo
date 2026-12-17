"""Acciones 9 a 13 de extremo a extremo: SSH real contra el laboratorio local dev_lab (127.0.0.1)."""

from __future__ import annotations

import os
import time

import pytest

from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Credentials, Device, OSKind
from komodo.core.results import ErrorCode, Status
from komodo.services.host_keys import HostKeyManager
from komodo.services.monitor_service import MonitorService
from komodo.services.session_manager import SessionManager
from tools.dev_lab.server import DEV_PASSWORD, DevLabManager

WIN = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
PI1 = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)
PI2 = Device(id="raspi02", name="raspi02", ip="127.0.0.1", port=2203, os_kind=OSKind.LINUX)


def _connect(dev: Device) -> None:
    creds = Credentials("adminlab", DEV_PASSWORD)
    res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    if res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    assert res.status == Status.OK


@pytest.fixture(scope="module")
def lab(tmp_path_factory: pytest.TempPathFactory):
    set_custom_data_dir(tmp_path_factory.mktemp("devlab_monitoring"))
    manager = DevLabManager()
    manager.start()
    time.sleep(0.5)
    for dev in (WIN, PI1, PI2):
        _connect(dev)
    yield manager
    SessionManager.instance().disconnect_all()
    manager.stop()


def test_cpu_linux_and_windows_return_percent_window_and_timestamp(lab) -> None:
    for dev in (PI1, WIN):
        res = MonitorService.query_cpu(dev, 2)
        assert res.status == Status.OK and res.executed and res.verified
        reading = res.result
        assert reading.percent is not None and 0 <= reading.percent <= 100
        assert reading.window_s == 2 and reading.collected_at
        assert reading.source


def test_cpu_linux_waits_the_measurement_window(lab) -> None:
    start = time.perf_counter()
    res = MonitorService.query_cpu(PI1, 2)
    assert res.status == Status.OK
    assert time.perf_counter() - start >= 1.9  # no es una lectura instantánea
    assert len(res.result.samples) == 2


def test_cpu_changes_when_load_changes(lab) -> None:
    """Evidencia de variación (acción 9): con carga forzada la lectura sube de forma clara."""
    idle = MonitorService.query_cpu(PI2, 1).result.percent
    os.environ["DEVLAB_CPU_LOAD"] = "90"
    try:
        loaded = MonitorService.query_cpu(PI2, 1).result.percent
    finally:
        os.environ.pop("DEVLAB_CPU_LOAD", None)
    assert loaded > idle + 30


def test_memory_total_used_available_are_consistent(lab) -> None:
    for dev in (PI1, WIN):
        res = MonitorService.query_memory(dev)
        assert res.status == Status.OK
        mem = res.result
        assert mem.total_b and mem.available_b is not None and mem.used_b is not None
        assert mem.used_b + mem.available_b == pytest.approx(mem.total_b, rel=0.01)
        assert mem.available_source  # se documenta qué significa «disponible»


def test_storage_shows_location_and_free_space(lab) -> None:
    res = MonitorService.query_storage(PI2)
    assert res.status == Status.OK
    mounts = [v.mount_point for v in res.result]
    assert "/" in mounts and "/mnt/usb datos" in mounts  # raspi02 tiene una unidad extra
    for vol in res.result:
        assert vol.total_bytes >= vol.used_bytes and vol.free_bytes >= 0
    win = MonitorService.query_storage(WIN)
    assert win.status == Status.OK and any(v.mount_point.startswith("C:") for v in win.result)


def test_processes_include_visible_test_process(lab) -> None:
    lin = MonitorService.query_processes(PI1)
    assert lin.status == Status.OK
    proc = next(p for p in lin.result.items if p.name == "komodo-prueba")
    assert proc.pid == 4242 and proc.cpu_percent is not None
    win = MonitorService.query_processes(WIN)
    assert win.status == Status.OK
    assert any(p.name == "komodo-prueba.exe" for p in win.result.items)


def test_network_config_per_interface(lab) -> None:
    lin = MonitorService.query_network_config(PI2)
    assert lin.status == Status.OK
    by_name = {i.name: i for i in lin.result.interfaces}
    assert "eth0" in by_name and "lo" not in by_name
    assert by_name["eth0"].mac and any(not a.is_ipv6 for a in by_name["eth0"].addresses)
    assert len(by_name) >= 2  # raspi02 tiene varias interfaces
    win = MonitorService.query_network_config(WIN)
    assert win.status == Status.OK and win.result.interfaces


def test_queries_without_session_fail_honestly(lab) -> None:
    ghost = Device(id="nadie", name="nadie", ip="127.0.0.1", port=2299, os_kind=OSKind.LINUX)
    for res in (
        MonitorService.query_cpu(ghost, 1),
        MonitorService.query_memory(ghost),
        MonitorService.query_storage(ghost),
        MonitorService.query_processes(ghost),
        MonitorService.query_network_config(ghost),
    ):
        assert res.status == Status.ERROR
        assert res.error is not None and res.error.code == ErrorCode.NO_SESSION
        assert res.executed is False and res.verified is False
