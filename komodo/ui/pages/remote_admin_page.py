"""Página: Administración remota (acciones 16 a 19: servicios del sistema y de práctica)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.active_device_header import ActiveDeviceHeader
from komodo.ui.components.services_panel import ServicesPanel
from komodo.ui.pages.base_page import BasePage


class RemoteAdminPage(BasePage):
    """Servicios del sistema (consulta y control de los de práctica autorizados)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Administración remota",
            subtitle="Estado real de los servicios y control de los servicios de práctica autorizados",
            object_name="remoteAdminPage",
            parent=parent,
        )
        self._ctl = AppController.instance()

        self.card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        self.header = ActiveDeviceHeader(self._ctl.state, self.card)
        lay.addWidget(self.header)
        self.services_panel = ServicesPanel(self._ctl, self._go_connect, self.card)
        lay.addWidget(self.services_panel)
        self.add_widget(self.card)


    def _go_connect(self) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate("devices")
