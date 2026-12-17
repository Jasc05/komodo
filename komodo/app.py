"""Punto de arranque e inicialización de la aplicación Qt de KOMODO."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
from qfluentwidgets import SplashScreen

from komodo.config.paths import set_custom_data_dir
from komodo.core.log_setup import setup_logging
from komodo.ui.main_window import MainWindow
from komodo.ui.theme.icons import KomodoIcons
from komodo.ui.theme.theme_manager import ThemeManager


def parse_args(args: list[str] | None = None) -> argparse.Namespace:
    """Parsea los argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="KOMODO — Diagnóstico y Administración LAN")
    parser.add_argument(
        "--data-dir",
        type=str,
        default=None,
        help="Ruta alternativa de carpeta de datos (para entorno local de pruebas)",
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Ejecuta la autoprueba de integridad y cierra con código 0 o 1",
    )
    return parser.parse_args(args)


def setup_windows_taskbar_icon() -> None:
    """Configura el identificador de modelo de aplicación para la barra de tareas de Windows."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Komodo.App")
        except (AttributeError, OSError):
            # No crítico si falla en versiones reducidas de Windows
            return


def show_fatal_error(message: str) -> None:
    """Avisa de un error de arranque. Sin consola nadie vería el texto, así que en Windows se usa un cuadro nativo."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "KOMODO", 0x10)  # MB_ICONERROR
            return
        except (AttributeError, OSError):
            pass
    print(message, file=sys.stderr)


def run_safely() -> int:
    """Ejecuta KOMODO; si algo falla al arrancar lo deja en el registro y lo muestra en un cuadro de aviso."""
    try:
        return run()
    except Exception as exc:  # noqa: BLE001 - última red de seguridad del arranque
        import logging
        import traceback

        try:
            logging.getLogger("komodo").critical("Fallo al iniciar KOMODO:\n%s", traceback.format_exc())
        except Exception:  # noqa: BLE001
            pass
        show_fatal_error(f"KOMODO no pudo iniciar:\n\n{type(exc).__name__}: {exc}\n\n"
                         "El detalle quedó en la carpeta de registros (logs) de KOMODO.")
        return 1


def run() -> int:
    """Función principal de inicio de KOMODO."""
    # Política de redondeo para escalado HiDPI antes de crear QApplication
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    setup_windows_taskbar_icon()

    opts = parse_args(sys.argv[1:])

    # Configurar carpeta de datos personalizada si se especificó
    if opts.data_dir:
        set_custom_data_dir(opts.data_dir)

    app = QApplication(sys.argv)
    app.setApplicationName("Komodo")
    app.setWindowIcon(KomodoIcons.app_icon())
    setup_logging()

    # Inicializar tokens y estilos
    ThemeManager.initialize()

    # Si se pide --selftest, se delega al módulo de pruebas
    if opts.selftest:
        from komodo.core.selftest import run_selftest
        return run_selftest(app)

    # Crear ventana principal
    window = MainWindow()
    window.center_on_screen()   # antes de mostrarla: aparece en el centro y sin saltos

    # Pantalla de bienvenida (Splash) mientras se cargan inventario y ajustes
    splash = SplashScreen(KomodoIcons.emblem(128), window)
    splash.setIconSize(QSize(100, 100))
    window.show()
    window.boot()
    QTimer.singleShot(450, splash.finish)

    # Identificación al arrancar: se puede posponer, pero las operaciones quedan bloqueadas
    QTimer.singleShot(700, window.ui_actions.prompt_identity)

    return app.exec()
