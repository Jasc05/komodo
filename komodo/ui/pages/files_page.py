"""Página: Archivos y recuperación (acciones 20 a 26 y 31)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, SubtitleLabel

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.file_actions_panel import FileActionsPanel
from komodo.ui.components.file_explorer_panel import FileExplorerPanel
from komodo.ui.components.reveal_panel import RevealPanel
from komodo.ui.pages.base_page import BasePage


class FilesPage(BasePage):
    """Exploración de la carpeta del estudiante, transferencias y respaldos."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Archivos y recuperación",
            subtitle="Exploración segura, transferencia medida, respaldos, restauración e integridad",
            object_name="filesPage",
            parent=parent,
        )

        self._ctl = AppController.instance()

        # Acción 20: explorador de la carpeta del estudiante
        self.explorer_card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.explorer_card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(SubtitleLabel("Explorar la carpeta del estudiante", self.explorer_card))
        self.explorer_panel = FileExplorerPanel(self._ctl, self._go_connect, self.explorer_card)
        lay.addWidget(self.explorer_panel)
        self.add_widget(self.explorer_card)

        # Acciones 21 a 25: operan sobre la carpeta y el archivo que muestra el explorador
        self.actions_card = CardWidget(self.content_widget)
        alay = QVBoxLayout(self.actions_card)
        alay.setContentsMargins(20, 18, 20, 18)
        alay.setSpacing(12)
        alay.addWidget(SubtitleLabel("Operaciones sobre archivos", self.actions_card))
        self.actions_panel = FileActionsPanel(self._ctl, self.explorer_panel, self.actions_card)
        alay.addWidget(self.actions_panel)
        self.add_widget(self.actions_card)

        # Acción 31: recuperar desde la ruta que reveló el docente (solo BOSGAME)
        self.reveal_card = CardWidget(self.content_widget)
        rlay = QVBoxLayout(self.reveal_card)
        rlay.setContentsMargins(20, 18, 20, 18)
        rlay.setSpacing(12)
        rlay.addWidget(SubtitleLabel("Recuperar desde una ruta revelada (BOSGAME)", self.reveal_card))
        self.reveal_panel = RevealPanel(self._ctl, self.reveal_card)
        rlay.addWidget(self.reveal_panel)
        self.add_widget(self.reveal_card)

    def _go_connect(self) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate("devices")
