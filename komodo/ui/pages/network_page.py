"""Página: Red y diagnóstico (acciones 13 a 15)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.active_device_header import ActiveDeviceHeader
from komodo.ui.components.connectivity_panel import ConnectivityPanel
from komodo.ui.components.network_config_panel import NetworkConfigPanel
from komodo.ui.components.port_check_panel import PortCheckPanel
from komodo.ui.components.section_tabs import SectionTabs
from komodo.ui.pages.base_page import BasePage


class NetworkPage(BasePage):
    """Configuración de red de un equipo, prueba de conectividad y sondeo de un puerto TCP."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Red y diagnóstico",
            subtitle="Configuración de interfaces de red, conectividad y verificación de puertos",
            object_name="networkPage",
            parent=parent,
        )
        self._ctl = AppController.instance()

        # Acción 13: remota (equipo activo)
        self.config_card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.config_card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        self.header = ActiveDeviceHeader(self._ctl.state, self.config_card)
        lay.addWidget(self.header)
        self.config_panel = NetworkConfigPanel(self._ctl, self._go_connect, self.config_card)
        lay.addWidget(self.config_panel)
        self.add_widget(self.config_card)

        # Acciones 14 y 15: locales (se hacen desde esta computadora, no necesitan sesión)
        self.diag_card = CardWidget(self.content_widget)
        dlay = QVBoxLayout(self.diag_card)
        dlay.setContentsMargins(20, 18, 20, 18)
        dlay.setSpacing(12)
        self.tabs = SectionTabs(self.diag_card)
        self.connectivity_panel = ConnectivityPanel(self._ctl, self.tabs)
        self.port_panel = PortCheckPanel(self._ctl, self.tabs)
        self.tabs.add_tab("conn", "Probar conectividad", self.connectivity_panel)
        self.tabs.add_tab("port", "Comprobar un puerto", self.port_panel)
        dlay.addWidget(self.tabs)
        self.add_widget(self.diag_card)

    def _go_connect(self) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate("devices")
