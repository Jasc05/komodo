"""Acción 30: generar el informe de evaluación y ver, equipo por equipo, qué copias quedaron verificadas."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QTableWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    TableWidget,
)

from komodo.core.lab_controller import LabController
from komodo.core.results import OperationResult, Status
from komodo.services.report_service import (
    COPY_OK,
    COPY_PENDING,
    SCOPE_SESSION,
    SCOPE_STUDENT,
    ReportResult,
)
from komodo.services.transfer_metrics import format_bytes
from komodo.ui.components.result_box import ResultBox
from komodo.ui.theme import tokens

STATE_TEXT = {COPY_OK: "✔ verificada", COPY_PENDING: "▲ pendiente", "error": "✖ error"}
SCOPES = [("Sesión actual", SCOPE_SESSION), ("Todo lo del estudiante", SCOPE_STUDENT)]


class ReportPanel(QWidget):
    def __init__(self, controller: LabController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lab = controller
        self._app = controller.app
        self._last: ReportResult | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.intro = CaptionLabel(
            "El informe resume identidad, equipos, acciones (ejecutada vs. verificada), errores, transferencias y "
            "evidencias del historial. Se guarda una copia aquí y otra en «Informes» de cada equipo con sesión; "
            "cada copia se comprueba con SHA-256.", self)
        self.intro.setWordWrap(True)
        root.addWidget(self.intro)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.scope_combo = ComboBox(self)
        for label, _value in SCOPES:
            self.scope_combo.addItem(label)
        self.generate_btn = PrimaryPushButton(FluentIcon.DOCUMENT, "Generar informe", self)
        self.open_btn = PushButton(FluentIcon.FOLDER, "Abrir copia local", self)
        self.resend_btn = PushButton(FluentIcon.SEND, "Copiar a equipos con sesión", self)
        row.addWidget(CaptionLabel("Alcance", self))
        row.addWidget(self.scope_combo)
        row.addStretch(1)
        row.addWidget(self.open_btn)
        row.addWidget(self.resend_btn)
        row.addWidget(self.generate_btn)
        root.addLayout(row)
        self.hint = CaptionLabel("", self)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        self.info = BodyLabel("", self)
        self.info.setWordWrap(True)
        self.info.hide()
        root.addWidget(self.info)
        self.table = TableWidget(self)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["Equipo", "Copia", "Ubicación o motivo"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setMinimumHeight(150)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 120)
        self.table.setColumnWidth(1, 150)
        self.table.hide()
        root.addWidget(self.table)
        self.result = ResultBox(self)
        root.addWidget(self.result)

        self.generate_btn.clicked.connect(self._on_generate)
        self.open_btn.clicked.connect(self._on_open)
        self.resend_btn.clicked.connect(self._on_resend)
        self._lab.reportFinished.connect(self._on_finished)
        self._app.metricBusyChanged.connect(lambda *_: self.update_buttons())
        self._app.state.sessionChanged.connect(lambda _id: self.update_buttons())
        self.update_style()
        self.update_buttons()

    def update_buttons(self) -> None:
        busy = self._lab.is_report_busy()
        ident = self._app.state.identity is not None
        connected = any(self._app.state.is_authenticated(d.id) for d in self._app.state.devices)
        self.generate_btn.setEnabled(ident and not busy)
        self.open_btn.setEnabled(self._last is not None and Path(self._last.local_path).exists())
        self.resend_btn.setEnabled(self._last is not None and connected and not busy and ident)
        self.hint.setText("Identifícate primero." if not ident else
                          ("Generando el informe…" if busy else
                           ("Sin equipos con sesión: se guardará solo la copia local y el resto quedará pendiente."
                            if not connected else "")))

    @Slot()
    def _on_generate(self) -> None:
        self.result.clear()
        self._lab.generate_report(SCOPES[self.scope_combo.currentIndex()][1])

    @Slot()
    def _on_open(self) -> None:
        if self._last is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._last.local_path))

    @Slot()
    def _on_resend(self) -> None:
        if self._last is not None:
            self.result.clear()
            self._lab.resend_report(self._last.local_path)

    @Slot(object)
    def _on_finished(self, res: OperationResult) -> None:
        rep = res.result
        if not isinstance(rep, ReportResult) or not rep.local_path:
            why = res.error.user_message if res.error else "No se pudo generar el informe."
            step = res.error.next_step if res.error else ""
            self.result.show_result("No se generó el informe", f"{why}\n{step}".strip(), "error")
            self.update_buttons()
            return
        self._last = rep
        self.info.setText(
            f"{rep.file_name} · {format_bytes(rep.size_b)} · SHA-256 {rep.sha256[:16]}…\n"
            f"{rep.actions} acción(es), {rep.errors} con error o cancelada(s), {rep.transfers} transferencia(s).\n"
            f"Copia local: {rep.local_path} ({'verificada' if rep.local_verified else 'sin verificar'})")
        self.info.show()
        self.table.setRowCount(len(rep.copies))
        for row, copy in enumerate(rep.copies):
            for col, text in enumerate((copy.device, STATE_TEXT.get(copy.state, copy.state), copy.path or copy.message)):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.table.setVisible(bool(rep.copies))
        if res.status == Status.OK:
            self.result.show_result("Informe generado y verificado",
                                    "La copia local y todas las copias en los equipos coinciden con el informe.", "success")
        else:
            bad = "\n".join(f"• {c.device}: {c.state}. {c.message}" for c in rep.pending)
            self.result.show_result("Informe generado con copias pendientes",
                                    bad or "; ".join(res.notes), "warning")
        self.update_buttons()

    def update_style(self) -> None:
        for label in (self.intro, self.hint):
            label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
