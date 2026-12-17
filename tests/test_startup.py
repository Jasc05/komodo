"""Arranque de KOMODO: ventana centrada y salida estándar segura cuando no hay consola."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent


def test_main_window_is_centered_on_available_area(tmp_path) -> None:
    from komodo.config.paths import set_custom_data_dir
    from komodo.ui.main_window import MainWindow
    from komodo.ui.theme.theme_manager import ThemeManager

    set_custom_data_dir(tmp_path)
    app = QApplication.instance() or QApplication([])
    ThemeManager.initialize()
    window = MainWindow()
    window.center_on_screen()
    screen = QGuiApplication.primaryScreen()
    assert screen is not None
    area: QRect = screen.availableGeometry()
    frame = window.geometry()
    assert area.contains(frame)                                           # cabe entera en la pantalla
    assert abs((frame.x() + frame.width() // 2) - area.center().x()) <= 2
    assert abs((frame.y() + frame.height() // 2) - area.center().y()) <= 2
    window.close()
    window.deleteLater()
    app.processEvents()


def test_window_shrinks_to_fit_small_screens(tmp_path, monkeypatch) -> None:
    from komodo.config.paths import set_custom_data_dir
    from komodo.ui.main_window import MainWindow
    from komodo.ui.theme.theme_manager import ThemeManager

    set_custom_data_dir(tmp_path)
    app = QApplication.instance() or QApplication([])
    ThemeManager.initialize()
    window = MainWindow()
    small = QRect(0, 0, 1024, 600)

    class FakeScreen:
        def availableGeometry(self) -> QRect:  # noqa: N802 - nombre de Qt
            return small

    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pos: FakeScreen()))
    window.center_on_screen()
    assert window.width() <= small.width() and window.height() <= small.height()
    assert window.x() >= 0 and window.y() >= 0
    window.close()
    window.deleteLater()
    app.processEvents()


def test_std_streams_are_replaced_when_missing(monkeypatch) -> None:
    import komodo._stdio as stdio

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    importlib.reload(stdio)
    assert sys.stdout is not None and sys.stderr is not None
    print("sin consola: no debe fallar", file=sys.stderr)
    sys.stdout.close()
    sys.stderr.close()


def test_app_starts_without_stdout_and_stderr() -> None:
    """Simula pythonw.exe: flujos estándar ausentes. La autoprueba debe terminar bien y sin escribir nada."""
    code = (
        "import sys; sys.stdout = None; sys.stderr = None; sys.stdin = None; "
        "import komodo._stdio; from komodo.app import run_safely; "
        "sys.argv = ['komodo', '--selftest']; "
        "raise SystemExit(run_safely())"
    )
    env = {"QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                            timeout=120, check=False)
    assert result.returncode == 0, result.stderr


def test_windows_launchers_do_not_open_a_console() -> None:
    bat = (ROOT / "run_komodo.bat").read_text(encoding="ascii")
    assert "pythonw.exe" in bat and 'start ""' in bat and "python main.py" not in bat
    vbs = (ROOT / "KOMODO.vbs").read_text(encoding="ascii")
    assert "pythonw.exe" in vbs and ".Run" in vbs
    dev = (ROOT / "run_devlab.bat").read_text(encoding="utf-8")
    assert "pythonw.exe" in dev
