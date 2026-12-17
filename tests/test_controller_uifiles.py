"""Acciones 21 a 25 con el panel real (offscreen) y el controlador, contra dev_lab (SSH + SFTP reales)."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QFileDialog
from qfluentwidgets import MessageBox

from komodo.config.paths import set_custom_data_dir
from komodo.core.controller import AppController
from komodo.services.file_models import Collision, FileOutcome
from komodo.services.session_manager import SessionManager
from komodo.ui.components.file_dialogs import CollisionDialog, NameDialog
from komodo.ui.pages.files_page import FilesPage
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


def sandbox(device: str) -> Path:
    base = SANDBOX_DIR / device
    return (base if base.exists() else Path(os.environ.get("TMPDIR", "/tmp")) / "komodo_sandbox" / device) / "JSanchez"


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory):
    qInstallMessageHandler(lambda kind, _ctx, msg: QT_MESSAGES.append((kind, msg)))
    data = tmp_path_factory.mktemp("ctl_files_data")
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
    for dev_id in ("raspi01", "bossgame"):
        ctl.connect_device(ctl.state.get_device(dev_id), USER, DEV_PASSWORD)
        assert wait_until(lambda d=dev_id: ctl.state.is_authenticated(d))
    done: list[bool] = []
    ctl.folderPrepFinished.connect(lambda: done.append(True))
    ctl.prepare_folders(["raspi01", "bossgame"], include_local=False)
    assert wait_until(lambda: bool(done))
    (data / "local" / "JSanchez" / "Recuperados").mkdir(parents=True, exist_ok=True)
    page = FilesPage()
    page.show()
    yield ctl, page, data
    page.close()
    ctl.shutdown()
    lab.stop()
    SessionManager.instance().disconnect_all()


@pytest.fixture()
def confirm_yes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []

    def fake_exec(self: MessageBox) -> bool:
        shown.append(" ".join(self.contentLabel.text().split()))  # el diálogo parte las líneas
        self.deleteLater()
        return True

    monkeypatch.setattr(MessageBox, "exec", fake_exec)
    return shown


class Driver:
    """Atajos para manejar el panel como lo haría el estudiante."""

    def __init__(self, ctl: AppController, page: FilesPage, device: str) -> None:
        self.ctl, self.page, self.device = ctl, page, device
        self.explorer, self.panel = page.explorer_panel, page.actions_panel
        self.finished: list[tuple[int, str, object]] = []
        ctl.fileOpFinished.connect(lambda a, d, r: self.finished.append((a, d, r)))

    def query(self) -> None:
        self.ctl.state.set_active_device(self.device)
        self.explorer.query_btn.click()
        assert wait_until(lambda: self.ctl.state.get_metric(20, self.device) is not None and self.explorer.has_listing())
        assert wait_until(lambda: not self.ctl.is_metric_busy(20, self.device))

    def names(self) -> list[str]:
        m = self.explorer.model
        return [m.index(r, 0).data() for r in range(m.rowCount())]

    def open_folder(self, name: str) -> None:
        self.explorer.table.doubleClicked.emit(self.explorer.model.index(self.names().index(f"▸ {name}"), 0))
        assert wait_until(lambda: self.explorer.current_relative()[-1:] == [name] and self.explorer.has_listing())
        assert wait_until(lambda: not self.ctl.is_metric_busy(20, self.device))

    def select(self, name: str) -> None:
        self.explorer.table.selectRow(self.names().index(name))
        assert self.explorer.selected_entry() is not None

    def run(self, button: str, action: int) -> object:
        btn = getattr(self.panel, button)
        assert wait_until(btn.isEnabled)   # tras cada operación el explorador vuelve a listar la carpeta
        before = len(self.finished)
        btn.click()
        assert wait_until(lambda: len(self.finished) > before and self.finished[-1][0] == action)
        assert wait_until(lambda: not self.ctl.is_files_busy(self.device))
        return self.finished[-1][2]


@pytest.fixture()
def drv(env):
    ctl, page, _ = env
    d = Driver(ctl, page, "raspi01")
    d.query()
    if d.explorer.current_relative():
        d.explorer.up_btn.click()
        assert wait_until(lambda: d.explorer.current_relative() == [])
    return d


def patch_name(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    def fake(self: NameDialog) -> bool:
        self.edit.setText(name)
        ok = self.value() == name
        self.deleteLater()
        return ok

    monkeypatch.setattr(NameDialog, "exec", fake)


def patch_collision(monkeypatch: pytest.MonkeyPatch, choice: Collision | None) -> list[str]:
    seen: list[str] = []

    def fake(self: CollisionDialog) -> bool:
        seen.append(self.title_label.text() if hasattr(self, "title_label") else "")
        self.choice = choice
        self.deleteLater()
        return choice is not None

    monkeypatch.setattr(CollisionDialog, "exec", fake)
    return seen


def test_buttons_follow_context(env, drv: Driver) -> None:
    panel = drv.panel
    assert panel.new_btn.isEnabled() and panel.send_btn.isEnabled() and panel.backup_btn.isEnabled()
    assert not panel.receive_btn.isEnabled() and not panel.copy_btn.isEnabled()
    assert "Selecciona un archivo" in panel.receive_btn.toolTip()
    drv.select("identificacion.txt")
    assert panel.receive_btn.isEnabled() and panel.copy_btn.isEnabled()
    drv.select("▸ Archivos") if "▸ Archivos" in drv.names() else None
    # sobre una carpeta no se descarga ni se copia
    row = drv.names().index("▸ Archivos")
    drv.explorer.table.selectRow(row)
    assert not panel.receive_btn.isEnabled() and not panel.copy_btn.isEnabled()
    # explorando esta computadora no hay operaciones remotas
    drv.explorer.location.setCurrentIndex(1)
    assert not panel.new_btn.isEnabled() and "equipo remoto" in panel.new_btn.toolTip()
    drv.explorer.location.setCurrentIndex(0)


def test_create_folder_confirms_and_refreshes_listing(env, drv: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"prueba-{uuid.uuid4().hex[:6]}"
    patch_name(monkeypatch, name)
    try:
        out = drv.run("new_btn", 21)
        assert out.verified and out.executed  # type: ignore[attr-defined]
        assert (sandbox("raspi01") / name).is_dir()
        assert drv.panel.result_title.text().startswith("✔") and "confirmada" in drv.panel.result_title.text()
        assert wait_until(lambda: f"▸ {name}" in drv.names())
        # repetir el nombre no borra nada y se avisa como «ya existía»
        (sandbox("raspi01") / name / "dato.txt").write_text("x", encoding="utf-8")
        out = drv.run("new_btn", 21)
        assert out.status.value == "warning" or out.result.existed  # type: ignore[attr-defined]
        assert (sandbox("raspi01") / name / "dato.txt").exists()
        assert "ya existía" in drv.panel.result_title.text()
    finally:
        shutil.rmtree(sandbox("raspi01") / name, ignore_errors=True)


def test_create_folder_invalid_name_is_blocked_by_dialog(env, drv: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_name(monkeypatch, "../escape")
    before = len(drv.finished)
    drv.panel.new_btn.click()
    QApplication.processEvents()
    assert len(drv.finished) == before and not (sandbox("raspi01").parent / "escape").exists()


def test_send_receive_copy_and_collisions(env, drv: Driver, monkeypatch: pytest.MonkeyPatch,
                                          confirm_yes: list[str], tmp_path: Path) -> None:
    ctl, _page, data = env
    drv.open_folder("Archivos")
    local = tmp_path / "datos-ui.bin"
    payload = os.urandom(300_000)
    local.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    remote = sandbox("raspi01") / "Archivos"
    created: list[Path] = []
    for old in [*remote.glob("datos-ui*"), *remote.glob(".komodo-*")]:   # restos de una ejecución interrumpida
        old.unlink(missing_ok=True)
    (Path(ctl.settings.local_base_folder) / "JSanchez" / "Recuperados" / "datos-ui.bin").unlink(missing_ok=True)
    unexpected = patch_collision(monkeypatch, None)   # si aparece un diálogo sin esperarlo, se anota
    try:
        # --- 22: enviar con indicadores y verificación
        monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(local), "")))
        out = drv.run("send_btn", 22).result
        assert out.outcome == FileOutcome.COMPLETED and out.verified and out.sha_source == digest
        assert hashlib.sha256((remote / "datos-ui.bin").read_bytes()).hexdigest() == digest
        assert "SFTP" in confirm_yes[-1] and "SHA-256" in confirm_yes[-1] and local.name in confirm_yes[-1]
        assert not list(remote.glob(".komodo-*"))
        created.append(remote / "datos-ui.bin")
        assert "Transferencia verificada" in drv.panel.result_title.text() and not unexpected
        assert "MB/s" in drv.panel.transfer.values["Velocidad promedio"].text()

        # --- 22: el nombre ya existe → se pregunta; «conservar ambos»
        seen = patch_collision(monkeypatch, Collision.RENAME)
        out = drv.run("send_btn", 22).result
        assert seen and out.renamed and out.final_name == "datos-ui (1).bin" and out.verified
        created.append(remote / "datos-ui (1).bin")
        assert (remote / "datos-ui.bin").read_bytes() == payload

        # --- 22: el nombre ya existe → el estudiante cancela: nada cambia
        patch_collision(monkeypatch, None)
        mtime = (remote / "datos-ui.bin").stat().st_mtime_ns
        drv.run("send_btn", 22)
        assert wait_until(lambda: "cancelada" in drv.panel.result_title.text().lower())
        assert (remote / "datos-ui.bin").stat().st_mtime_ns == mtime
        assert not (remote / "datos-ui (2).bin").exists()

        # --- 23: descargar a Recuperados con verificación
        assert wait_until(lambda: "datos-ui.bin" in drv.names())
        drv.select("datos-ui.bin")
        out = drv.run("receive_btn", 23).result
        got = Path(ctl.settings.local_base_folder) / "JSanchez" / "Recuperados" / "datos-ui.bin"
        assert out.outcome == FileOutcome.COMPLETED and out.verified
        assert hashlib.sha256(got.read_bytes()).hexdigest() == digest
        assert not list(got.parent.glob("*.part"))
        assert "Recuperados" in confirm_yes[-1]

        # --- 24: copiar conservando el original
        drv.select("datos-ui.bin")
        patch_name(monkeypatch, "datos-ui-copia.bin")
        out = drv.run("copy_btn", 24).result
        assert out.outcome == FileOutcome.COMPLETED and out.verified and out.original_kept
        assert (remote / "datos-ui-copia.bin").read_bytes() == payload and (remote / "datos-ui.bin").exists()
        created.append(remote / "datos-ui-copia.bin")
        assert "Original conservado" in drv.panel.result_body.text()

        # --- 24: copiar sobre un nombre existente → sobrescribir tras decidir
        assert wait_until(lambda: "datos-ui-copia.bin" in drv.names())
        drv.select("datos-ui.bin")
        patch_collision(monkeypatch, Collision.OVERWRITE)
        out = drv.run("copy_btn", 24).result
        assert out.overwritten and out.verified
    finally:
        for path in created:
            path.unlink(missing_ok=True)
        for leftover in remote.glob(".komodo-*"):
            leftover.unlink(missing_ok=True)
        (Path(ctl.settings.local_base_folder) / "JSanchez" / "Recuperados" / "datos-ui.bin").unlink(missing_ok=True)


def test_backup_from_panel_writes_manifest_and_excludes_itself(env, drv: Driver, confirm_yes: list[str]) -> None:
    drv.open_folder("Archivos")
    remote = sandbox("raspi01") / "Archivos"
    (remote / "uno.txt").write_text("uno", encoding="utf-8")
    backups = sandbox("raspi01") / "Respaldos"
    before = set(backups.glob("*")) if backups.exists() else set()
    try:
        out = drv.run("backup_btn", 25).result
        assert out.verified and out.manifest_written and not out.mismatches
        new = set(backups.glob("*")) - before
        assert len(new) == 1
        folder = new.pop()
        manifest = (folder / "MANIFIESTO.csv").read_text(encoding="utf-8")
        assert "uno.txt" in manifest and "Respaldos" not in manifest.split("ruta,", 1)[-1]
        assert (folder / "datos" / "uno.txt").read_text(encoding="utf-8") == "uno"
        assert "MANIFIESTO.csv" in confirm_yes[-1]
        assert "Respaldo creado y verificado" in drv.panel.result_title.text()
        assert not drv.panel.op_bar.isVisible()
    finally:
        (remote / "uno.txt").unlink(missing_ok=True)
        for old in set(backups.glob("*")) - before:
            shutil.rmtree(old, ignore_errors=True)


def test_backup_is_disabled_inside_respaldos(env, drv: Driver) -> None:
    drv.open_folder("Respaldos")
    assert not drv.panel.backup_btn.isEnabled() and "Respaldos" in drv.panel.backup_btn.toolTip()
    drv.explorer.up_btn.click()
    assert wait_until(lambda: drv.explorer.current_relative() == [])


def test_windows_device_create_folder(env, monkeypatch: pytest.MonkeyPatch) -> None:
    ctl, page, _ = env
    d = Driver(ctl, page, "bossgame")
    d.query()
    name = f"prueba-{uuid.uuid4().hex[:6]}"
    patch_name(monkeypatch, name)
    try:
        out = d.run("new_btn", 21).result
        assert out.confirmed and (sandbox("bossgame") / name).is_dir()  # type: ignore[attr-defined]
    finally:
        shutil.rmtree(sandbox("bossgame") / name, ignore_errors=True)
    ctl.state.set_active_device("raspi01")


def test_no_qt_warnings_were_emitted(env) -> None:
    bad = [m for kind, m in QT_MESSAGES if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg)]
    assert not bad, bad
