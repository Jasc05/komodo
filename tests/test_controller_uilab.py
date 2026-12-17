"""Acciones 26 a 31 con los paneles reales (offscreen) y los controladores, contra dev_lab (SSH + SFTP reales)."""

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
from komodo.core.lab_controller import LabController
from komodo.services.session_manager import SessionManager
from komodo.ui.pages.files_page import FilesPage
from komodo.ui.pages.history_page import HistoryPage
from komodo.ui.pages.maintenance_page import MaintenancePage
from komodo.ui.theme.theme_manager import ThemeManager
from tools.dev_lab import service_fixtures as fx
from tools.dev_lab.make_dev_inventory import create_dev_inventory
from tools.dev_lab.server import DEV_PASSWORD, SANDBOX_DIR, DevLabManager

USER = "adminlab"
QT_MESSAGES: list[tuple[QtMsgType, str]] = []


def wait_until(cond: Callable[[], bool], timeout: float = 30.0) -> bool:
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return cond()


def sandbox(device: str) -> Path:
    base = SANDBOX_DIR / device
    return (base if base.exists() else Path(os.environ.get("TMPDIR", "/tmp")) / "komodo_sandbox" / device) / "JSanchez"


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory):
    qInstallMessageHandler(lambda kind, _ctx, msg: QT_MESSAGES.append((kind, msg)))
    data = tmp_path_factory.mktemp("ctl_lab_data")
    set_custom_data_dir(data)
    create_dev_inventory(data)
    QApplication.instance() or QApplication(sys.argv)
    ThemeManager.initialize()
    lab = DevLabManager()
    lab.start()
    time.sleep(0.5)
    for other in ("raspi01", "raspi02", "bossgame"):          # un solo puerto de práctica abierto: el de raspi03
        listener = fx._listeners.get(other)
        if listener is not None:
            listener.close()
    ctl = AppController.instance()
    ctl.start()
    ctl.settings = ctl.settings.__class__(**{**ctl.settings.to_dict(), "local_base_folder": str(data / "local")})
    ok, msg = ctl.set_identity("Javier Sánchez", "2GS231", "JSanchez", True)
    assert ok, msg
    ctl.hostKeyRequested.connect(lambda dev_id, _r: ctl.resolve_host_key(dev_id, True))
    for dev_id in ("raspi01", "raspi03", "bossgame"):
        ctl.connect_device(ctl.state.get_device(dev_id), USER, DEV_PASSWORD)
        assert wait_until(lambda d=dev_id: ctl.state.is_authenticated(d))
    done: list[bool] = []
    ctl.folderPrepFinished.connect(lambda: done.append(True))
    ctl.prepare_folders(["raspi01", "raspi03", "bossgame"], include_local=False)
    assert wait_until(lambda: bool(done))
    (data / "local" / "JSanchez" / "Recuperados").mkdir(parents=True, exist_ok=True)
    yield ctl, LabController.instance(), data
    ctl.shutdown()
    lab.stop()
    SessionManager.instance().disconnect_all()


@pytest.fixture()
def confirm_yes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []

    def fake_exec(self: MessageBox) -> bool:
        shown.append(" ".join(self.contentLabel.text().split()))
        self.deleteLater()
        return True

    monkeypatch.setattr(MessageBox, "exec", fake_exec)
    return shown


def test_restore_button_and_result(env, confirm_yes) -> None:
    ctl, _lab, _data = env
    page = FilesPage()
    page.show()
    explorer, panel = page.explorer_panel, page.actions_panel
    finished: list[tuple[int, str, object]] = []
    ctl.fileOpFinished.connect(lambda a, d, r: finished.append((a, d, r)))
    root = sandbox("raspi01")
    src = root / "Practica26"
    src.mkdir(exist_ok=True)
    (src / "a.txt").write_text("contenido a", encoding="utf-8")
    ctl.state.set_active_device("raspi01")
    explorer.query_btn.click()
    assert wait_until(lambda: explorer.has_listing())
    assert not panel.restore_btn.isEnabled()                 # fuera de «Respaldos» no se puede restaurar
    assert ctl.create_backup("raspi01", ["Practica26"])
    assert wait_until(lambda: any(a == 25 for a, _d, _r in finished))
    assert wait_until(lambda: not ctl.is_metric_busy(20, "raspi01"))   # el explorador vuelve a listar tras la operación
    explorer._navigate(["Respaldos"])
    assert wait_until(lambda: explorer.current_relative() == ["Respaldos"] and explorer.has_listing())
    m = explorer.model
    names = [m.index(r, 0).data() for r in range(m.rowCount())]
    row = next(i for i, n in enumerate(names) if n.startswith("▸ Practica26"))
    explorer.table.selectRow(row)
    assert wait_until(lambda: panel.restore_btn.isEnabled())
    panel.restore_btn.click()
    assert wait_until(lambda: any(a == 26 for a, _d, _r in finished))
    assert "Archivos/Restauraciones" in confirm_yes[-1] or "Restauraciones" in confirm_yes[-1]
    assert "Restauración verificada" in panel.result_title.text()
    assert "1 de 1" in panel.result_body.text()
    restored = list((root / "Archivos" / "Restauraciones").glob("*/**/a.txt"))
    assert restored and restored[0].read_text(encoding="utf-8") == "contenido a"
    page.close()


def test_maintenance_page_analyze_and_clean(env, confirm_yes) -> None:
    ctl, _lab, _data = env
    temp = sandbox("raspi01") / "Temporales"
    temp.mkdir(exist_ok=True)
    for name in ("uno.tmp", "dos.tmp"):
        (temp / name).write_text("x" * 300, encoding="utf-8")
    page = MaintenancePage()
    page.show()
    panel = page.panel
    ctl.state.set_active_device("raspi01")
    assert wait_until(lambda: panel.analyze_btn.isEnabled())
    assert not panel.clean_btn.isEnabled()
    panel.analyze_btn.click()
    assert wait_until(lambda: panel.model.rowCount() >= 2)
    assert "archivo(s)" in panel.summary.text()
    assert not panel.clean_btn.isEnabled()                   # sin marcar nada no se puede limpiar
    panel.all_btn.click()
    assert wait_until(lambda: panel.clean_btn.isEnabled())
    assert "(2)" in panel.clean_btn.text() or "(" in panel.clean_btn.text()
    panel.clean_btn.click()
    assert wait_until(lambda: "Limpieza verificada" in panel.result.title.text())
    assert "liberado" in panel.result.body.text()
    assert list(temp.iterdir()) == []
    assert wait_until(lambda: panel.model.rowCount() == 0)
    page.close()


def test_reveal_panel_lists_and_downloads(env, confirm_yes) -> None:
    ctl, _lab, data = env
    folder = SANDBOX_DIR / "bossgame" / "_reveal" / "D" / "Entrega Final"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "nota.txt").write_text("secreto del docente", encoding="utf-8")
    page = FilesPage()
    page.show()
    panel = page.reveal_panel
    assert wait_until(lambda: not panel.list_btn.isEnabled())   # sin ruta no se puede listar
    panel.path_edit.setText("C:\\Windows")
    panel.list_btn.click()
    assert wait_until(lambda: "no es válida" in panel.result.title.text() or "No se pudo" in panel.result.title.text())
    panel.path_edit.setText("D:\\Entrega Final")
    panel.list_btn.click()
    assert wait_until(lambda: panel.model.rowCount() == 1)
    assert not panel.get_btn.isEnabled()
    panel.table.selectRow(0)
    assert wait_until(lambda: panel.get_btn.isEnabled())
    panel.get_btn.click()
    assert wait_until(lambda: "Recuperación verificada" in panel.result.title.text())
    assert "conservado" in panel.result.body.text()
    got = list((data / "local" / "JSanchez" / "Recuperados").glob("nota*.txt"))
    assert got and got[0].read_text(encoding="utf-8") == "secreto del docente"
    assert (folder / "nota.txt").exists()                      # el original no se toca
    page.close()


def test_history_and_report_pages(env) -> None:
    ctl, lab, _data = env
    page = HistoryPage()
    page.show()
    hp, rp = page.history_panel, page.report_panel
    hp.refresh()
    assert wait_until(lambda: hp.model.rowCount() > 0)
    assert "operación(es) leídas de esta computadora" in hp.summary.text()
    hp.result_combo.setCurrentIndex(1)                          # solo «verificada»
    assert wait_until(lambda: hp.model.rowCount() > 0 and all("verificada" in (hp.model.row_at(i).result)
                                                              for i in range(hp.model.rowCount())))
    hp.result_combo.setCurrentIndex(0)
    hp.source_combo.setCurrentIndex(hp._source_ids.index("raspi01"))
    assert wait_until(lambda: "leídas de el equipo" in hp.summary.text() or "del equipo" in hp.summary.text())
    assert hp.model.rowCount() > 0 and all(r.origin == "equipo" for r in (hp.model.row_at(i) for i in range(hp.model.rowCount())))
    rp.generate_btn.click()
    assert wait_until(lambda: rp.result.isVisible() and rp.table.rowCount() >= 1)
    assert "Informe generado" in rp.result.title.text()
    assert rp._last is not None and Path(rp._last.local_path).exists()
    assert rp.open_btn.isEnabled() and rp.resend_btn.isEnabled()
    devices_with_copy = {rp.table.item(r, 0).text() for r in range(rp.table.rowCount())}
    assert "raspi01" in devices_with_copy
    page.close()


def test_no_qt_warnings_were_emitted() -> None:
    bad = [m for kind, m in QT_MESSAGES if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg)]
    assert bad == []
