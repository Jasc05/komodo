"""Diálogo con el detalle técnico de un error (copiable)."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel, MessageBoxBase, PlainTextEdit, PushButton, SubtitleLabel


class ErrorDetailDialog(MessageBoxBase):
    def __init__(self, title: str, message: str, detail: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        msg = BodyLabel(message, self)
        msg.setWordWrap(True)
        self.viewLayout.addWidget(msg)
        self.text = PlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setPlainText(detail)
        self.text.setMinimumHeight(140)
        self.viewLayout.addWidget(self.text)
        copy_btn = PushButton("Copiar detalle", self)
        copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(detail))
        self.viewLayout.addWidget(copy_btn)
        self.yesButton.setText("Cerrar")
        self.cancelButton.hide()
        self.widget.setMinimumWidth(480)
