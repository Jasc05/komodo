"""Paneles del Panel principal: alertas reales y actividad reciente."""

from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, StrongBodyLabel, SubtitleLabel

from komodo.core.controller import AppController
from komodo.services.evidence_log import EvidenceLog
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens


def _clear(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.deleteLater()


class AlertsPanel(CardWidget):
    """Alertas derivadas únicamente de estados reales (red, sesión, recursos)."""

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = controller.state
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(SubtitleLabel("Alertas", self))
        head.addStretch(1)
        self.count_pill = StatusPill("0 activas", "neutral", self)
        head.addWidget(self.count_pill)
        root.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        root.addLayout(self.body)
        root.addStretch(1)
        self._state.alertsChanged.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        _clear(self.body)
        alerts = self._state.alerts
        if not alerts:
            self.count_pill.set_status("Sin alertas", "success")
            self.body.addWidget(
                EmptyState("Todo en orden", "No hay alertas activas con los datos actuales.", parent=self, compact=True)
            )
            return
        self.count_pill.set_status(f"{len(alerts)} activas", "error" if any(a["level"] == "error" for a in alerts) else "warning")
        for a in alerts[:6]:
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(
                StatusPill("Crítico" if a["level"] == "error" else "Aviso", "error" if a["level"] == "error" else "warning", self),
                0,
                Qt.AlignmentFlag.AlignTop,
            )
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(StrongBodyLabel(a["title"], self))
            detail = CaptionLabel(a["detail"], self)
            detail.setWordWrap(True)
            detail.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
            col.addWidget(detail)
            row.addLayout(col, 1)
            holder = QWidget(self)
            holder.setLayout(row)
            self.body.addWidget(holder)


class ActivityPanel(CardWidget):
    """Últimas operaciones registradas en el historial local."""

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        root.addWidget(SubtitleLabel("Actividad reciente", self))
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        root.addLayout(self.body)
        root.addStretch(1)
        controller.activityLogged.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        _clear(self.body)
        entries = EvidenceLog.get_recent(8)
        if not entries:
            self.body.addWidget(
                EmptyState("Sin actividad todavía", "Aquí verás tus últimas operaciones.", parent=self, compact=True)
            )
            return
        for e in entries:
            row = QHBoxLayout()
            row.setSpacing(10)
            ts = str(e.get("timestamp", ""))
            clock = ts[11:19] if len(ts) >= 19 else "--:--:--"
            time_label = CaptionLabel(clock, self)
            time_label.setStyleSheet("font-family: 'Cascadia Mono','DejaVu Sans Mono',monospace;")
            time_label.setFixedWidth(62)
            status = e.get("status", "")
            ok = status in ("ok",) and bool(e.get("executed"))
            pill = StatusPill(
                "Correcta" if ok else ("Con avisos" if status == "warning" else "Fallida"),
                "success" if ok else ("warning" if status == "warning" else "error"),
                self,
            )
            title = CaptionLabel(f"{e.get('action_name', '')} · {e.get('device', '')}", self)
            row.addWidget(time_label)
            row.addWidget(title, 1)
            row.addWidget(pill)
            holder = QWidget(self)
            holder.setLayout(row)
            self.body.addWidget(holder)
