"""Página: Monitoreo (acciones 8 a 12)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.active_device_header import ActiveDeviceHeader
from komodo.ui.components.cpu_panel import CpuPanel
from komodo.ui.components.memory_panel import MemoryPanel
from komodo.ui.components.process_panel import ProcessPanel
from komodo.ui.components.section_tabs import SectionTabs
from komodo.ui.components.storage_panel import StoragePanel
from komodo.ui.components.system_info_card import SystemInfoCard
from komodo.ui.pages.base_page import BasePage


class MonitoringPage(BasePage):
    """Información del equipo activo y monitoreo detallado de recursos."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Monitoreo de equipos",
            subtitle="Especificaciones del sistema y consumo de CPU, memoria, almacenamiento y procesos",
            object_name="monitoringPage",
            parent=parent,
        )
        self._ctl = AppController.instance()

        # Acción 8
        self.info_card = SystemInfoCard(self._ctl, self._go_connect, self.content_widget)
        self.add_widget(self.info_card)

        # Acciones 9 a 12: una pestaña por consulta, todas sobre el equipo activo
        self.card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        self.header = ActiveDeviceHeader(self._ctl.state, self.card)
        lay.addWidget(self.header)
        self.tabs = SectionTabs(self.card)
        self.cpu_panel = CpuPanel(self._ctl, self._go_connect, self.tabs)
        self.memory_panel = MemoryPanel(self._ctl, self._go_connect, self.tabs)
        self.storage_panel = StoragePanel(self._ctl, self._go_connect, self.tabs)
        self.process_panel = ProcessPanel(self._ctl, self._go_connect, self.tabs)
        self.tabs.add_tab("cpu", "CPU", self.cpu_panel)
        self.tabs.add_tab("ram", "Memoria RAM", self.memory_panel)
        self.tabs.add_tab("disk", "Almacenamiento", self.storage_panel)
        self.tabs.add_tab("proc", "Procesos", self.process_panel)
        lay.addWidget(self.tabs)
        self.add_widget(self.card)

    def _go_connect(self) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate("devices")
