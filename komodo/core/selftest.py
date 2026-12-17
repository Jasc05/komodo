"""Autoprueba de integridad de KOMODO (`python -m komodo --selftest`).

Crea la ventana, recorre las diez páginas, abre y cierra los diálogos, alterna el tema,
redimensiona y cierra. Devuelve 0 si todo salió bien y 1 si hubo cualquier excepción.
"""

from __future__ import annotations

import logging
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication
from qfluentwidgets import Theme, setTheme


def run_selftest(app: QApplication) -> int:
    from komodo.config import paths

    errors: list[str] = []
    steps = 0

    # Cualquier excepción no capturada o aviso de Qt durante la autoprueba cuenta como fallo
    problems: list[str] = []
    previous_hook = sys.excepthook

    def hook(exc_type, exc, tb) -> None:
        problems.append("".join(traceback.format_exception(exc_type, exc, tb)))
        previous_hook(exc_type, exc, tb)

    sys.excepthook = hook

    def qt_handler(mode, _ctx, message) -> None:
        # Avisos propios del plugin «offscreen» (tooltips, tamaños), inocuos y ajenos a KOMODO
        if "This plugin does not support" in message:
            return
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            problems.append(f"Qt: {message}")
        print(message, file=sys.stderr)

    qInstallMessageHandler(qt_handler)

    # Los errores registrados (p. ej. excepciones capturadas dentro de una página) también cuentan
    class _ErrorCollector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.levelno >= logging.ERROR:
                problems.append(f"log: {record.getMessage()}")

    collector = _ErrorCollector()
    logging.getLogger().addHandler(collector)

    def check(name: str, fn) -> None:
        nonlocal steps
        steps += 1
        try:
            fn()
            print(f"  [ok] {name}")
        except Exception:
            errors.append(name)
            print(f"  [FALLO] {name}")
            traceback.print_exc()

    # Carpeta de datos temporal para no tocar los datos reales del usuario
    tmp = None
    if not paths.is_dev_environment():
        tmp = tempfile.TemporaryDirectory(prefix="komodo-selftest-")
        paths.set_custom_data_dir(tmp.name)

    from komodo.ui.main_window import MainWindow

    holder: dict = {}

    def build() -> None:
        win = MainWindow()
        win.show()
        win.boot()
        app.processEvents()
        holder["win"] = win

    check("Crear ventana principal y cargar inventario", build)
    win = holder.get("win")
    if win is None:
        print("Autoprueba fallida: no se pudo crear la ventana.")
        return 1

    def navigate() -> None:
        for page in (
            win.dashboard_page, win.devices_page, win.monitoring_page, win.network_page,
            win.remote_admin_page, win.files_page, win.maintenance_page, win.history_page,
            win.settings_page, win.about_page,
        ):
            win.switchTo(page)
            app.processEvents()

    check("Navegar las 10 páginas", navigate)

    def themes() -> None:
        for theme in (Theme.LIGHT, Theme.DARK, Theme.AUTO):
            setTheme(theme)
            app.processEvents()

    check("Alternar tema claro/oscuro/automático", themes)

    def sizes() -> None:
        for w, h in ((1100, 700), (1920, 1080), (1280, 800)):
            win.resize(w, h)
            app.processEvents()

    check("Redimensionar ventana", sizes)

    def inventory() -> None:
        assert len(win.controller.state.devices) >= 4, "El inventario debe tener 4 equipos"

    check("Inventario con los 4 equipos del laboratorio", inventory)

    def dialogs() -> None:
        from komodo.core.models import Device, OSKind
        from komodo.ui.dialogs.credentials_dialog import CredentialsDialog
        from komodo.ui.dialogs.device_dialog import DeviceDialog
        from komodo.ui.dialogs.error_detail_dialog import ErrorDetailDialog
        from komodo.ui.dialogs.host_key_dialog import HostKeyDialog
        from komodo.ui.dialogs.identity_dialog import IdentityDialog

        dev = Device(id="x", name="x", ip="127.0.0.1", port=22, os_kind=OSKind.LINUX)
        ctl = win.controller
        for dlg in (
            IdentityDialog(win, ctl, "Javier Sánchez", "2GS231", ""),
            DeviceDialog(win, ctl, None),
            DeviceDialog(win, ctl, dev),
            CredentialsDialog(win, dev, "semestral", "Contraseña incorrecta", 0),
            CredentialsDialog(win, None, "semestral", "", 4),
            HostKeyDialog(win, "raspi01", "192.168.0.11:22", "SHA256:abc"),
            ErrorDetailDialog("Error", "Mensaje", "Detalle", win),
        ):
            dlg.show()
            app.processEvents()
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

    check("Abrir y cerrar los diálogos", dialogs)

    def no_stray_windows() -> None:
        """Al refrescar no debe aparecer ninguna ventana suelta (parpadeo en blanco)."""
        from PySide6.QtCore import QEvent, QObject

        stray: list[str] = []

        class Watcher(QObject):
            def eventFilter(self, obj, event) -> bool:  # noqa: N802
                if event.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow() and obj is not win and type(obj).__name__ != "ToolTip":
                    stray.append(type(obj).__name__)
                return False

        watcher = Watcher()
        app.installEventFilter(watcher)
        try:
            for page in (win.dashboard_page, win.devices_page, win.monitoring_page, win.dashboard_page):
                win.switchTo(page)
                win.controller.refresh_network(manual=True)
                end = time.time() + 1.2
                while time.time() < end:
                    app.processEvents()
                    time.sleep(0.01)
        finally:
            app.removeEventFilter(watcher)
        assert not stray, f"Aparecieron ventanas sueltas: {stray}"

    check("Sin ventanas sueltas al refrescar", no_stray_windows)

    def close() -> None:
        win.close()
        app.processEvents()

    check("Cierre ordenado", close)

    sys.excepthook = previous_hook
    logging.getLogger().removeHandler(collector)
    qInstallMessageHandler(None)
    if problems:
        print(f"  [FALLO] {len(problems)} excepciones o avisos de Qt durante la autoprueba:")
        for p in problems[:10]:
            print("   -", p.strip().splitlines()[-1])
        errors.append("avisos/excepciones")

    if tmp is not None:
        tmp.cleanup()
    if errors:
        print(f"Autoprueba: {len(errors)} de {steps} comprobaciones fallaron.")
        return 1
    print(f"Autoprueba correcta: {steps} comprobaciones.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(1)
