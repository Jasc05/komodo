"""Pruebas de integración reales contra el laboratorio local dev_lab (SSH sobre 127.0.0.1)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Credentials, Device, NetState, OSKind, StudentIdentity
from komodo.core.results import ErrorCode, Status
from komodo.services.folder_service import FolderService
from komodo.services.host_keys import HostKeyManager
from komodo.services.network_probe import NetworkProbe
from komodo.services.resource_service import ResourceService
from komodo.services.session_manager import SessionManager
from komodo.services.system_info_service import SystemInfoService
from tools.dev_lab.server import DEV_PASSWORD, DevLabManager


@pytest.fixture(scope="module")
def devlab_server(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Inicia los servidores de pruebas SSH en 127.0.0.1:2201-2204 para la suite de integración."""
    temp_dir = tmp_path_factory.mktemp("devlab_data")
    set_custom_data_dir(temp_dir)

    manager = DevLabManager()
    manager.start()
    time.sleep(0.5)  # Esperar a que los sockets estén escuchando

    yield manager

    manager.stop()
    SessionManager.instance().disconnect_all()


def test_devlab_network_probe(devlab_server: DevLabManager) -> None:
    """Acción 1: Comprobar disponibilidad de red TCP en los 4 servidores de prueba."""
    ports = [2201, 2202, 2203, 2204]
    for port in ports:
        state, latency_ms = NetworkProbe.probe("127.0.0.1", port, timeout=2.0)
        assert state == NetState.REACHABLE, f"Puerto {port} debería estar alcanzable"
        assert latency_ms > 0

    # Probar un puerto que rechace conexiones o no responda
    state_closed, _ = NetworkProbe.probe("127.0.0.1", 2299, timeout=1.0)
    assert state_closed in (NetState.PORT_CLOSED, NetState.NO_RESPONSE)


def test_devlab_auth_failure(devlab_server: DevLabManager) -> None:
    """Acción 4: Manejo adecuado de contraseña incorrecta."""
    dev = Device(
        id="raspi01",
        name="raspi01",
        ip="127.0.0.1",
        port=2202,
        os_kind=OSKind.LINUX,
    )
    bad_creds = Credentials("adminlab", "contraseña_falsa")
    res = SessionManager.instance().connect(dev, bad_creds, timeout=3.0)

    # Puede retornar HOST_KEY_UNKNOWN primero si es la primera vez
    if res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        res = SessionManager.instance().connect(dev, bad_creds, timeout=3.0)

    assert res.status == Status.ERROR
    assert res.error is not None
    assert res.error.code == ErrorCode.AUTH_FAILED


def test_devlab_connect_and_host_keys(devlab_server: DevLabManager) -> None:
    """Acción 4: Flujo TOFU completo, verificación de destino y sesión autenticada."""
    dev_boss = Device(
        id="bossgame",
        name="bossgame",
        ip="127.0.0.1",
        port=2201,
        os_kind=OSKind.WINDOWS,
        protocol="ssh",
    )
    creds = Credentials("adminlab", DEV_PASSWORD)

    # 1. Primera conexión: debe lanzar advertencia de clave desconocida (TOFU)
    res = SessionManager.instance().connect(dev_boss, creds, timeout=3.0)
    if res.status == Status.WARNING and res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        assert "fingerprint" in res.result
        # Usuario acepta la clave
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        # Reintentar conexión
        res = SessionManager.instance().connect(dev_boss, creds, timeout=3.0)

    assert res.status == Status.OK
    assert res.executed is True
    assert res.verified is True
    assert SessionManager.instance().is_connected("bossgame") is True

    # 2. Conectar raspi01
    dev_pi = Device(
        id="raspi01",
        name="raspi01",
        ip="127.0.0.1",
        port=2202,
        os_kind=OSKind.LINUX,
    )
    res_pi = SessionManager.instance().connect(dev_pi, creds, timeout=3.0)
    if res_pi.status == Status.WARNING and res_pi.error and res_pi.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res_pi.result["host"], res_pi.result["key"])
        res_pi = SessionManager.instance().connect(dev_pi, creds, timeout=3.0)

    assert res_pi.status == Status.OK
    assert SessionManager.instance().is_connected("raspi01") is True


def test_devlab_system_info(devlab_server: DevLabManager) -> None:
    """Acción 8: Consultar información real en equipos Windows y Linux conectados."""
    dev_boss = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
    dev_pi = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)

    # Consulta en Windows
    res_w = SystemInfoService.query_system_info(dev_boss)
    assert res_w.status == Status.OK
    assert res_w.verified is True
    assert "Windows 11" in res_w.result.os_name
    assert "Intel" in res_w.result.cpu_model

    # Consulta en Linux
    res_l = SystemInfoService.query_system_info(dev_pi)
    assert res_l.status == Status.OK
    assert res_l.verified is True
    assert "Debian" in res_l.result.os_name
    assert "Cortex-A76" in res_l.result.cpu_model
    assert res_l.result.installed_ram_gib is not None
    assert 7.5 <= res_l.result.installed_ram_gib <= 8.5


def test_devlab_resources(devlab_server: DevLabManager) -> None:
    """Acción 2: Resumen de CPU, RAM y disco en equipos conectados."""
    dev_boss = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
    dev_pi = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)

    res_w = ResourceService.collect_device_resources(dev_boss)
    assert res_w.status == Status.OK
    assert res_w.result.cpu_percent is not None
    assert res_w.result.ram_used_b is not None
    assert len(res_w.result.disks) > 0

    res_l = ResourceService.collect_device_resources(dev_pi)
    assert res_l.status == Status.OK
    assert res_l.result.cpu_percent is not None
    assert res_l.result.ram_used_b is not None


def test_devlab_folder_prep_and_physical_verification(devlab_server: DevLabManager) -> None:
    """Acción 7: Creación y verificación física en sandbox de dev_lab."""
    identity = StudentIdentity(
        full_name="Javier Sánchez",
        group="2GS231",
        student_id="JSanchez",
        validated_by_teacher=True,
        session_id="S-TEST-1234",
    )
    dev_pi = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)

    # 1. Preparar en raspi01
    res = FolderService.prepare_remote_device(dev_pi, identity)
    assert res.status == Status.OK
    assert res.verified is True

    # 2. Comprobar que físicamente se crearon las carpetas y archivos en el sandbox
    sandbox_path = Path("tools/dev_lab/.sandbox/raspi01/JSanchez")
    if not sandbox_path.exists():
        import tempfile
        sandbox_path = Path(tempfile.gettempdir()) / "komodo_sandbox" / "raspi01" / "JSanchez"
    assert sandbox_path.exists()
    assert (sandbox_path / "Archivos").is_dir()
    assert (sandbox_path / "Respaldos").is_dir()
    assert (sandbox_path / "Evidencias").is_dir()
    assert (sandbox_path / "Informes").is_dir()
    assert (sandbox_path / "Temporales").is_dir()

    id_file = sandbox_path / "identificacion.txt"
    assert id_file.exists()
    content = id_file.read_text(encoding="utf-8")
    assert "Javier Sánchez" in content
    assert "S-TEST-1234" in content

    # 3. Preparar una segunda vez: identificacion.txt debe ser anexado con '---', no sobreescrito
    res2 = FolderService.prepare_remote_device(dev_pi, identity)
    assert res2.status == Status.OK
    content2 = id_file.read_text(encoding="utf-8")
    assert "---" in content2


def test_devlab_disconnect(devlab_server: DevLabManager) -> None:
    """Acción 5: Desconexión limpia e idempotente."""
    assert SessionManager.instance().is_connected("bossgame") is True
    res = SessionManager.instance().disconnect("bossgame")
    assert res.status == Status.OK
    assert SessionManager.instance().is_connected("bossgame") is False

    # Idempotencia: llamar desconectar de nuevo no debe fallar
    res2 = SessionManager.instance().disconnect("bossgame")
    assert res2.status == Status.OK
