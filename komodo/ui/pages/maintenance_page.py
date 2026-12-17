"""Página: Mantenimiento (acciones 27 y 28: analizar y limpiar la carpeta Temporales)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, SubtitleLabel

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.active_device_header import ActiveDeviceHeader
from komodo.ui.components.maintenance_panel import MaintenancePanel
from komodo.ui.pages.base_page import BasePage


class MaintenancePage(BasePage):
    """Análisis y limpieza de archivos temporales de práctica."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Mantenimiento",
            subtitle="Análisis y depuración controlada de archivos en la carpeta Temporales",
            object_name="maintenancePage",
            parent=parent,
        )
        self._ctl = AppController.instance()
        self.card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        self.header = ActiveDeviceHeader(self._ctl.state, self.card)
        lay.addWidget(self.header)
        lay.addWidget(SubtitleLabel("Carpeta Temporales del estudiante", self.card))
        self.panel = MaintenancePanel(self._ctl, self._go_connect, self.card)
        lay.addWidget(self.panel)
        self.add_widget(self.card)

    def _go_connect(self) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate("devices")
