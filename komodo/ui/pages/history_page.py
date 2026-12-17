"""Página: Historial e informes (acciones 29 y 30)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, SubtitleLabel

from komodo.core.lab_controller import LabController
from komodo.ui.components.history_panel import HistoryPanel
from komodo.ui.components.report_panel import ReportPanel
from komodo.ui.pages.base_page import BasePage


class HistoryPage(BasePage):
    """Registro de operaciones (local y en cada equipo) e informe individual de evaluación."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Historial e informes",
            subtitle="Trazabilidad de operaciones por equipo y generación del informe de evaluación",
            object_name="historyPage",
            parent=parent,
        )
        self._lab = LabController.instance()

        self.history_card = CardWidget(self.content_widget)
        lay = QVBoxLayout(self.history_card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(SubtitleLabel("Historial de operaciones", self.history_card))
        self.history_panel = HistoryPanel(self._lab, self.history_card)
        lay.addWidget(self.history_panel)
        self.add_widget(self.history_card)

        self.report_card = CardWidget(self.content_widget)
        rlay = QVBoxLayout(self.report_card)
        rlay.setContentsMargins(20, 18, 20, 18)
        rlay.setSpacing(12)
        rlay.addWidget(SubtitleLabel("Informe de evaluación", self.report_card))
        self.report_panel = ReportPanel(self._lab, self.report_card)
        rlay.addWidget(self.report_panel)
        self.add_widget(self.report_card)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.history_panel.refresh()
