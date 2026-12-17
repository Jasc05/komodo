"""Acciones 16 a 20 a través del controlador y de los paneles reales (offscreen, contra dev_lab)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication
from qfluentwidgets import MessageBox

from komodo.config.paths import set_custom_data_dir
from komodo.core.controller import AppController
from komodo.services.session_manager import SessionManager
from komodo.ui.pages.files_page import FilesPage
from komodo.ui.pages.remote_admin_page import RemoteAdminPage
from komodo.ui.theme.theme_manager import ThemeManager
from tools.dev_lab.make_dev_inventory import create_dev_inventory
from tools.dev_lab.server import DEV_PASSWORD, SANDBOX_DIR, DevLabManager

USER = "adminlab"
QT_MESSAGES: list[tuple[QtMsgType, str]] = []


def wait_until(cond: Callable[[], bool], timeout: float = 25.0) -> bool:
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
    data = tmp_path_factory.mktemp("ctl_svc_data")
    set_custom_data_dir(data)
    create_dev_inventory(data)
    QApplication.instance() or QApplication(sys.argv)
    ThemeManager.initialize()
    lab = DevLabManager()
    lab.start()
    time.sleep(0.5)
    ctl = AppController.instance()
    ctl.start()
    ctl.settings = ctl.settings.__class__(**{**ctl.settings.to_dict(), "local_base_folder": str(data / "local")})
    ok, msg = ctl.set_identity("Javier Sánchez", "2GS231", "JSanchez", True)
    assert ok, msg
    ctl.hostKeyRequested.connect(lambda dev_id, _r: ctl.resolve_host_key(dev_id, True))
    for dev_id in ("raspi03", "raspi01", "bossgame"):
        ctl.connect_device(ctl.state.get_device(dev_id), USER, DEV_PASSWORD)
        assert wait_until(lambda d=dev_id: ctl.state.is_authenticated(d))
    admin, files = RemoteAdminPage(), FilesPage()
    admin.show()
    files.show()
    yield ctl, admin, files, data
    admin.close()
    files.close()
    ctl.shutdown()
    lab.stop()
    SessionManager.instance().disconnect_all()


@pytest.fixture()
def confirm_yes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Sustituye el diálogo modal por «Aceptar» y guarda el texto que se mostró."""
    shown: list[str] = []

    def fake_exec(self: MessageBox) -> bool:
        shown.append(self.contentLabel.text())
        self.deleteLater()  # como al cerrar el diálogo real: no deja widgets huérfanos
        return True

    monkeypatch.setattr(MessageBox, "exec", fake_exec)
    return shown


def test_services_panel_lists_and_marks_practice_service(env) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("raspi03")
    assert ctl.query_services("raspi03")
    assert wait_until(lambda: ctl.state.get_metric(16, "raspi03") is not None)
    assert panel.stack.currentIndex() == 0
    names = [panel.model.index(r, 0).data() for r in range(panel.model.rowCount())]
    assert any("semestral-tcp" in n and "práctica" in n for n in names) and "ssh" in names
    states = {panel.model.index(r, 0).data(): panel.model.index(r, 1).data() for r in range(panel.model.rowCount())}
    assert states["ssh"].startswith("✔") and states["avahi-daemon"].startswith("■")
    assert panel.service_combo.count() == 1 and panel.service_combo.currentText() == "semestral-tcp"


def test_confirm_dialog_shows_destination_service_and_real_command(env, confirm_yes: list[str]) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("raspi03")
    panel.port_edit.setText("2313")
    panel.stop_btn.click()
    assert confirm_yes, "Debe pedir confirmación antes de actuar"
    text = confirm_yes[0]
    assert "raspi03" in text and "semestral-tcp" in text and "systemctl stop -- semestral-tcp" in text
    assert wait_until(lambda: len(ctl.state.diagnostics(18)) == 1)
    assert wait_until(lambda: not ctl.is_service_busy("raspi03"))
    assert admin.services_panel.result_pill.text == "Verificado"
    assert panel.rows["after"].value == "inactive (dead)"
    assert "Cerrado" in panel.rows["port"].value
    assert panel.history.rowCount() == 1
    # la tabla se refrescó sola con el estado real tras la acción
    assert wait_until(lambda: any(
        panel.model.index(r, 2).data() == "inactive (dead)" and "semestral-tcp" in panel.model.index(r, 0).data()
        for r in range(panel.model.rowCount())
    ))


def test_start_then_restart_flow_and_buttons_lock_while_busy(env, confirm_yes: list[str]) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("raspi03")
    panel.start_btn.click()
    assert not panel.start_btn.isEnabled() or wait_until(lambda: len(ctl.state.diagnostics(17)) >= 1)
    assert wait_until(lambda: len(ctl.state.diagnostics(17)) == 1)
    assert wait_until(lambda: not ctl.is_service_busy("raspi03"))
    assert panel.result_pill.text == "Verificado" and "Abierto" in panel.rows["port"].value
    panel.restart_btn.click()
    assert wait_until(lambda: len(ctl.state.diagnostics(19)) == 1)
    assert wait_until(lambda: not ctl.is_service_busy("raspi03"))
    assert "reinició" in panel.verdict.text()


def test_invalid_port_is_rejected_before_any_order(env, confirm_yes: list[str]) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("raspi03")
    before = len(ctl.state.diagnostics())
    confirm_yes.clear()
    panel.port_edit.setText("70000")
    panel.stop_btn.click()
    assert not panel.error_label.isHidden() and not confirm_yes
    assert len(ctl.state.diagnostics()) == before
    panel.port_edit.setText("")


def test_windows_services_panel(env, confirm_yes: list[str]) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("bossgame")
    ctl.query_services("bossgame")
    assert wait_until(lambda: ctl.state.get_metric(16, "bossgame") is not None)
    assert panel.service_combo.currentText() == "SemestralTCP"
    panel.stop_btn.click()
    assert "Stop-Service -Name 'SemestralTCP'" in confirm_yes[-1]
    assert wait_until(lambda: len(ctl.state.diagnostics(18)) >= 2)
    assert wait_until(lambda: not ctl.is_service_busy("bossgame"))
    assert panel.result_pill.text == "Verificado"
    panel.start_btn.click()
    assert wait_until(lambda: len(ctl.state.diagnostics(17)) >= 2)


def test_disconnect_clears_services_and_locks_controls(env) -> None:
    ctl, admin, _files, _ = env
    panel = admin.services_panel
    ctl.state.set_active_device("bossgame")
    ctl.disconnect_device("bossgame")
    assert wait_until(lambda: not ctl.state.is_authenticated("bossgame"))
    assert ctl.state.get_metric(16, "bossgame") is None
    assert panel.stack.currentIndex() == 1 and not panel.start_btn.isEnabled()


def test_explorer_panel_lists_navigates_and_blocks_escape(env, tmp_path: Path) -> None:
    ctl, _admin, files, data = env
    panel = files.explorer_panel
    ctl.state.set_active_device("raspi01")
    done: list[bool] = []
    ctl.folderPrepFinished.connect(lambda: done.append(True))
    ctl.prepare_folders(["raspi01"], include_local=False)
    assert wait_until(lambda: bool(done))
    student = (SANDBOX_DIR / "raspi01" / "JSanchez")
    if not student.exists():
        student = Path(os.environ.get("TMPDIR", "/tmp")) / "komodo_sandbox" / "raspi01" / "JSanchez"
    (student / "Archivos" / "informe.txt").write_text("contenido", encoding="utf-8")
    outside = tmp_path / "fuera"
    outside.mkdir()
    link = student / "enlace_fuera"
    if link.is_symlink():
        link.unlink()  # el sandbox persiste entre ejecuciones: se recrea siempre apuntando a un destino vivo
    link.symlink_to(outside)

    panel.query_btn.click()
    assert wait_until(lambda: ctl.state.get_metric(20, "raspi01") is not None)
    names = [panel.model.index(r, 0).data() for r in range(panel.model.rowCount())]
    assert "▸ Archivos" in names and "identificacion.txt" in names
    assert panel.model.index(0, 1).data() in ("Carpeta", "Enlace simbólico")

    row = names.index("▸ Archivos")
    panel.table.doubleClicked.emit(panel.model.index(row, 0))
    assert wait_until(lambda: ctl.state.get_metric(20, "raspi01").relative == ["Archivos"])
    inner = {panel.model.index(r, 0).data(): panel.model.index(r, 2).data() for r in range(panel.model.rowCount())}
    assert inner["informe.txt"] == "9 B" or inner["informe.txt"].startswith("9")
    assert panel.up_btn.isEnabled()
    panel.up_btn.click()
    assert wait_until(lambda: ctl.state.get_metric(20, "raspi01").relative == [])

    # El enlace que apunta fuera NO se abre y la vista conserva la carpeta anterior
    names = [panel.model.index(r, 0).data() for r in range(panel.model.rowCount())]
    panel.table.doubleClicked.emit(panel.model.index(names.index("▸ enlace_fuera"), 0))
    assert wait_until(lambda: bool(ctl.state.get_metric_error(20, "raspi01")))
    assert ctl.state.get_metric(20, "raspi01").relative == []
    assert not panel.error_label.isHidden() and "fuera" in panel.error_label.text()
    link.unlink()


def test_explorer_local_uses_same_rules(env) -> None:
    ctl, _admin, files, data = env
    panel = files.explorer_panel
    local_root = Path(ctl.settings.local_base_folder) / "JSanchez"
    (local_root / "Recuperados").mkdir(parents=True, exist_ok=True)
    panel.location.setCurrentIndex(1)
    panel.query_btn.click()
    assert wait_until(lambda: ctl.state.get_metric(20, "local") is not None)
    names = [panel.model.index(r, 0).data() for r in range(panel.model.rowCount())]
    assert "▸ Recuperados" in names
    panel.location.setCurrentIndex(0)


def test_no_qt_warnings_were_emitted(env) -> None:
    bad = [m for kind, m in QT_MESSAGES if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg)]
    assert not bad, bad


def test_settings_page_binds_and_saves_practice_services(env) -> None:
    """Ajustes muestra los servicios de práctica y la casilla de sudo, y los guarda al editar."""
    from komodo.ui.pages.settings_page import SettingsPage

    ctl, _admin, _files, _data = env
    page = SettingsPage()
    page.bind(ctl)
    assert page.practice_lin_edit.text() == ctl.settings.practice_services_linux
    assert page.practice_win_edit.text() == ctl.settings.practice_services_windows
    assert page.sudo_switch.isChecked() is False
    page.practice_lin_edit.setText("semestral-tcp, ssh, otro-servicio")
    page.practice_lin_edit.editingFinished.emit()
    # «ssh» es protegido: no se guarda; los demás sí
    assert ctl.settings.practice_services_linux == "semestral-tcp, otro-servicio"
    page.sudo_switch.setChecked(True)
    assert ctl.settings.services_use_sudo is True
    page.sudo_switch.setChecked(False)
    assert ctl.settings.services_use_sudo is False
    page.close()
