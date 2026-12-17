"""Flujos completos del controlador (acciones 1-8) contra el laboratorio local dev_lab.

Cada prueba espera por señales/estado reales procesando el bucle de eventos de Qt, igual
que lo haría la interfaz, así que también valida que los callbacks lleguen al hilo de UI.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from komodo.config.paths import set_custom_data_dir
from komodo.core.controller import AppController
from komodo.core.models import NetState, SessionState
from komodo.services.session_manager import SessionManager
from tools.dev_lab.make_dev_inventory import create_dev_inventory
from tools.dev_lab.server import DEV_PASSWORD, DevLabManager

USER = "adminlab"


def wait_until(cond: Callable[[], bool], timeout: float = 15.0) -> bool:
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return cond()


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory):
    data = tmp_path_factory.mktemp("ctl_data")
    set_custom_data_dir(data)
    create_dev_inventory(data)
    app = QApplication.instance() or QApplication(sys.argv)
    lab = DevLabManager()
    lab.start()
    time.sleep(0.5)
    ctl = AppController.instance()
    ctl.start()
    yield ctl, app, data
    ctl.shutdown()
    lab.stop()
    SessionManager.instance().disconnect_all()


def test_inventory_and_network_probe(env) -> None:
    ctl, _app, _ = env
    assert len(ctl.state.devices) == 4
    assert wait_until(
        lambda: all(ctl.state.get_net_state(d.id)[0] == NetState.REACHABLE for d in ctl.state.devices)
    ), "Los 4 equipos del laboratorio local deben quedar alcanzables"


def test_connect_requires_identity(env) -> None:
    ctl, _app, _ = env
    asked: list[bool] = []
    ctl.identityRequired.connect(lambda: asked.append(True))
    dev = ctl.state.get_device("raspi01")
    ctl.connect_device(dev, USER, DEV_PASSWORD)
    assert asked, "Sin identidad debe pedirse identificación y no conectar"
    assert ctl.state.get_session_state("raspi01") == SessionState.NOT_AUTHENTICATED


def test_set_identity_validation(env) -> None:
    ctl, _app, _ = env
    ok, msg = ctl.set_identity("", "2GS231", "JSanchez", True)
    assert not ok and msg
    ok, msg = ctl.set_identity("Javier Sánchez", "2GS231", "JSanchez", True)
    assert ok, msg
    assert ctl.state.identity is not None


def test_connect_with_trust_on_first_use(env) -> None:
    ctl, _app, _ = env
    dev = ctl.state.get_device("raspi01")
    requested: list[str] = []
    callback_threads: list[QThread] = []

    def on_key(device_id: str, _res) -> None:
        callback_threads.append(QThread.currentThread())
        requested.append(device_id)

    ctl.hostKeyRequested.connect(on_key)
    ctl.connect_device(dev, USER, DEV_PASSWORD)
    assert wait_until(lambda: bool(requested)), "Debe pedirse confirmar la huella la primera vez"
    assert callback_threads[0] == ctl.thread()
    ctl.resolve_host_key("raspi01", True)
    assert wait_until(lambda: ctl.state.is_authenticated("raspi01")), "Debe quedar autenticada"
    info = ctl.state.get_session_info("raspi01")
    assert info.get("user") == USER
    assert info.get("destination_verified") is True


def test_second_connection_does_not_ask_again(env) -> None:
    ctl, _app, _ = env
    ctl.disconnect_device("raspi01")
    assert wait_until(lambda: not ctl.is_busy("raspi01") and not ctl.state.is_authenticated("raspi01"))
    asked: list[str] = []
    ctl.hostKeyRequested.connect(lambda d, _r: asked.append(d))
    ctl.connect_device(ctl.state.get_device("raspi01"), USER, DEV_PASSWORD)
    assert wait_until(lambda: ctl.state.is_authenticated("raspi01"))
    assert not asked, "La huella ya confiada no debe volver a preguntarse"


def test_system_info_and_resources(env) -> None:
    ctl, _app, _ = env
    ctl.query_system_info("raspi01")
    assert wait_until(lambda: ctl.state.get_system_info("raspi01") is not None)
    info = ctl.state.get_system_info("raspi01")
    assert info.hostname
    ctl.refresh_resources("raspi01")
    assert wait_until(lambda: ctl.state.get_resources("raspi01") is not None)


def test_wrong_password_is_rejected_without_session(env) -> None:
    ctl, _app, _ = env
    rejected: list[str] = []
    ctl.credentialsRejected.connect(lambda d, m: rejected.append(d))
    ctl.connect_device(ctl.state.get_device("raspi02"), USER, "contraseña_incorrecta")
    # La primera vez también pide huella: se acepta para llegar a la autenticación
    asked: list[str] = []
    ctl.hostKeyRequested.connect(lambda d, _r: asked.append(d))
    if wait_until(lambda: bool(asked) or bool(rejected), timeout=10):
        if asked and not rejected:
            ctl.resolve_host_key("raspi02", True)
    assert wait_until(lambda: bool(rejected)), "Debe avisar que las credenciales fueron rechazadas"
    assert not ctl.state.is_authenticated("raspi02")
    assert ctl.state.get_session_state("raspi02") == SessionState.AUTH_ERROR


def test_prepare_folders_remote_and_idempotent(env) -> None:
    ctl, _app, _ = env
    results: dict[str, object] = {}
    ctl.folderPrepResult.connect(lambda k, r: results.__setitem__(k, r))
    done: list[bool] = []
    ctl.folderPrepFinished.connect(lambda: done.append(True))
    ctl.prepare_folders(["raspi01"], include_local=False)
    assert wait_until(lambda: bool(done))
    first = results["raspi01"]
    assert first.status.value in ("ok", "OK") or str(first.status).endswith("OK")
    results.clear()
    done.clear()
    ctl.prepare_folders(["raspi01"], include_local=False)
    assert wait_until(lambda: bool(done))
    assert "raspi01" in results, "Repetir la preparación no debe fallar"


def test_disconnect_is_idempotent(env) -> None:
    ctl, _app, _ = env
    ctl.disconnect_device("raspi01")
    ctl.disconnect_device("raspi01")
    assert wait_until(lambda: not ctl.state.is_authenticated("raspi01"))
    ctl.disconnect_device("bossgame")  # nunca conectado: tampoco debe fallar
    assert wait_until(lambda: not ctl.is_busy("bossgame"))


def test_save_and_delete_custom_device(env) -> None:
    from komodo.core.models import Device, OSKind

    ctl, _app, data = env
    dev = Device(id="extra01", name="extra01", ip="127.0.0.1", port=2299, os_kind=OSKind.LINUX)
    ok, msg = ctl.save_device(dev, is_new=True)
    assert ok, msg
    ok2, _ = ctl.save_device(dev, is_new=True)
    assert not ok2, "No se admiten duplicados"
    assert (Path(data) / "inventory.json").exists()
    assert ctl.delete_device("extra01")
    assert not ctl.delete_device("raspi01"), "Los equipos del laboratorio no se eliminan"


def test_remote_base_setting_is_persisted_and_used(env) -> None:
    from dataclasses import replace

    from komodo.config.settings import SettingsStore

    ctl, _app, _ = env
    changed: list[bool] = []
    ctl.settingsChanged.connect(lambda: changed.append(True))
    ctl.apply_settings(replace(ctl.settings, remote_base_linux="/srv/otra_raiz"))
    assert changed
    assert SettingsStore.load().remote_base_linux == "/srv/otra_raiz"
    ctl.apply_settings(replace(ctl.settings, remote_base_linux="/srv/laboratorio"))
