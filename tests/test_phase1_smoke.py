"""Prueba de humo para la Fase 1: ventana principal, 10 páginas y navegación offscreen."""

from __future__ import annotations

import os
import sys

# Forzar offscreen para pruebas sin monitor
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication
from qfluentwidgets import Theme, setTheme

from komodo.config.paths import set_custom_data_dir
from komodo.ui.main_window import MainWindow
from komodo.ui.theme.theme_manager import ThemeManager


@pytest.fixture(scope="session")
def qapp(tmp_path_factory: pytest.TempPathFactory) -> QApplication:
    # Carpeta de datos temporal: las pruebas nunca tocan los datos reales del usuario
    set_custom_data_dir(tmp_path_factory.mktemp("smoke_data"))
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    ThemeManager.initialize()
    return app


def test_main_window_scaffolding_and_navigation(qapp: QApplication) -> None:
    window = MainWindow()
    window.show()
    qapp.processEvents()

    # Verificar que las 10 interfaces se hayan creado
    pages = [
        window.dashboard_page,
        window.devices_page,
        window.monitoring_page,
        window.network_page,
        window.remote_admin_page,
        window.files_page,
        window.maintenance_page,
        window.history_page,
        window.settings_page,
        window.about_page,
    ]

    for page in pages:
        assert page is not None
        window.switchTo(page)
        qapp.processEvents()

    # Probar alternancia de temas
    setTheme(Theme.LIGHT)
    qapp.processEvents()
    setTheme(Theme.DARK)
    qapp.processEvents()
    setTheme(Theme.AUTO)
    qapp.processEvents()

    # Redimensionado
    window.resize(1100, 700)
    qapp.processEvents()
    window.resize(1600, 900)
    qapp.processEvents()

    window.close()
    qapp.processEvents()
