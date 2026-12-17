"""Acciones 9 a 15 a través del controlador y de los paneles reales (offscreen, contra dev_lab).

Valida el flujo completo de la interfaz: botón → TaskRunner → servicio → estado → panel, y que
no se emita ninguna advertencia de Qt.
"""

from __future__ import annotations

import os
import socket
import sys
import time
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

from komodo.config.paths import set_custom_data_dir
from komodo.core.controller import AppController
from komodo.services.session_manager import SessionManager
from komodo.ui.pages.monitoring_page import MonitoringPage
from komodo.ui.pages.network_page import NetworkPage
from komodo.ui.theme.theme_manager import ThemeManager
from tools.dev_lab.make_dev_inventory import create_dev_inventory
from tools.dev_lab.server import DEV_PASSWORD, DevLabManager

USER = "adminlab"
QT_MESSAGES: list[tuple[QtMsgType, str]] = []


def wait_until(cond: Callable[[], bool], timeout: float = 20.0) -> bool:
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
    qInstallMessageHandler(lambda kind, _ctx, msg: QT_MESSAGES.append((kind, msg)))
    data = tmp_path_factory.mktemp("ctl_mon_data")
    set_custom_data_dir(data)
    create_dev_inventory(data)
    QApplication.instance() or QApplication(sys.argv)
    ThemeManager.initialize()
    lab = DevLabManager()
    lab.start()
    time.sleep(0.5)
    ctl = AppController.instance()
    ctl.start()
    ok, msg = ctl.set_identity("Javier Sánchez", "2GS231", "JSanchez", True)
    assert ok, msg
    ctl.hostKeyRequested.connect(lambda dev_id, _r: ctl.resolve_host_key(dev_id, True))
    for dev_id in ("raspi01", "bossgame"):
        ctl.connect_device(ctl.state.get_device(dev_id), USER, DEV_PASSWORD)
        assert wait_until(lambda d=dev_id: ctl.state.is_authenticated(d))
    mon, net = MonitoringPage(), NetworkPage()
    mon.show()
    net.show()
    yield ctl, mon, net
    mon.close()
    net.close()
    ctl.shutdown()
    lab.stop()
    SessionManager.instance().disconnect_all()


def _query(ctl, name: str, dev_id: str, action: int, **kw) -> None:
    ctl.state.set_active_device(dev_id)
    assert getattr(ctl, name)(dev_id, **kw)
    assert wait_until(lambda: ctl.state.get_metric(action, dev_id) is not None)


def test_cpu_flow_fills_state_history_and_panel(env) -> None:
    ctl, mon, _net = env
    _query(ctl, "query_cpu", "raspi01", 9, window_s=1)
    assert ctl.query_cpu("raspi01", window_s=1)
    assert wait_until(lambda: len(ctl.state.cpu_history("raspi01")) >= 2), "Cada consulta añade un punto al historial"
    panel = mon.cpu_panel
    assert panel.stack.currentIndex() == 0, "Con datos reales el panel debe mostrarlos"
    assert "%" in panel.time_label.text() or panel.time_label.text()  # pie con hora y duración


def test_memory_storage_processes_network_panels_render(env) -> None:
    ctl, mon, net = env
    _query(ctl, "query_memory", "raspi01", 10)
    _query(ctl, "query_storage", "raspi01", 11)
    _query(ctl, "query_processes", "raspi01", 12)
    _query(ctl, "query_network_config", "raspi01", 13)
    for panel in (mon.memory_panel, mon.storage_panel, mon.process_panel, net.config_panel):
        assert panel.stack.currentIndex() == 0
    model = mon.process_panel.model
    names = [model.index(r, 1).data() for r in range(model.rowCount())]
    assert "komodo-prueba" in names
    mon.process_panel.search.setText("komodo")
    assert mon.process_panel.proxy.rowCount() >= 1
    mon.process_panel.search.setText("zzz-no-existe")
    assert mon.process_panel.proxy.rowCount() == 0
    mon.process_panel.search.setText("")


def test_windows_device_panels(env) -> None:
    ctl, mon, net = env
    _query(ctl, "query_cpu", "bossgame", 9, window_s=1)
    _query(ctl, "query_processes", "bossgame", 12)
    _query(ctl, "query_network_config", "bossgame", 13)
    model = mon.process_panel.model
    assert any(model.index(r, 1).data() == "komodo-prueba.exe" for r in range(model.rowCount()))
    assert mon.cpu_panel.stack.currentIndex() == 0 and net.config_panel.stack.currentIndex() == 0


def test_disconnect_clears_data_and_shows_waiting_state(env) -> None:
    ctl, mon, _net = env
    ctl.state.set_active_device("bossgame")
    ctl.disconnect_device("bossgame")
    assert wait_until(lambda: not ctl.state.is_authenticated("bossgame"))
    assert ctl.state.get_metric(9, "bossgame") is None, "Sin sesión no debe quedar un dato viejo como vigente"
    assert mon.cpu_panel.stack.currentIndex() == 1
    assert not mon.cpu_panel.query_btn.isEnabled()


def test_connectivity_and_port_panels_use_local_probe(env) -> None:
    ctl, _mon, net = env
    ctl.state.clear_diagnostics()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    port = server.getsockname()[1]
    try:
        conn = net.connectivity_panel
        conn.picker.combo.setCurrentIndex(conn.picker.combo.count() - 1)  # «Otra dirección…»
        conn.picker.edit.setText("127.0.0.1")
        conn.method.setCurrentItem("TCP")
        conn.port.setValue(port)
        conn.run_btn.click()
        assert wait_until(lambda: len(ctl.state.diagnostics(14)) == 1)
        assert conn.pill.text == "Responde"

        pp = net.port_panel
        pp.picker.combo.setCurrentIndex(pp.picker.combo.count() - 1)
        pp.picker.edit.setText("127.0.0.1")
        pp.port.setValue(port)
        pp.run_btn.click()
        assert wait_until(lambda: len(ctl.state.diagnostics(15)) == 1)
        assert pp.pill.text == "Abierto"
    finally:
        server.close()
    pp.run_btn.click()
    assert wait_until(lambda: len(ctl.state.diagnostics(15)) == 2)
    assert pp.pill.text == "Cerrado"
    assert pp.history.rowCount() == 2


def test_invalid_destination_shows_message_and_runs_nothing(env) -> None:
    ctl, _mon, net = env
    before = len(ctl.state.diagnostics(15))
    pp = net.port_panel
    pp.picker.combo.setCurrentIndex(pp.picker.combo.count() - 1)
    pp.picker.edit.setText("999.1.1.1")
    pp.run_btn.click()
    assert not pp.error_label.isHidden()
    pp.picker.edit.setText("127.0.0.1")
    pp.port.setText("70000")
    pp.run_btn.click()
    assert not pp.error_label.isHidden()
    assert len(ctl.state.diagnostics(15)) == before


def test_no_qt_warnings_were_emitted(env) -> None:
    bad = [m for kind, m in QT_MESSAGES if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg)]
    assert not bad, bad
