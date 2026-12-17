"""Tarjeta del estudiante identificado (Acción 6)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    FluentIcon,
    PrimaryPushButton,
    StrongBodyLabel,
    ToolTipFilter,
    TransparentToolButton,
)

from komodo.core.controller import AppController
from komodo.ui.theme import tokens


class IdentityCard(CardWidget):
    def __init__(self, controller: AppController, on_edit, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = controller.state
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(16)

        self.avatar = QLabel("?", self)
        self.avatar.setFixedSize(52, 52)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.avatar)

        col = QVBoxLayout()
        col.setSpacing(1)
        self.name_label = StrongBodyLabel("", self)
        self.detail_label = CaptionLabel("", self)
        self.session_label = CaptionLabel("", self)
        self.detail_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        col.addWidget(self.name_label)
        col.addWidget(self.detail_label)
        col.addWidget(self.session_label)
        lay.addLayout(col, 1)

        self.copy_btn = TransparentToolButton(FluentIcon.COPY, self)
        self.copy_btn.setToolTip("Copiar identificador de sesión")
        self.copy_btn.installEventFilter(ToolTipFilter(self.copy_btn))
        self.copy_btn.clicked.connect(self._copy_session)
        self.edit_btn = PrimaryPushButton("Identificarme", self)
        self.edit_btn.clicked.connect(on_edit)
        lay.addWidget(self.copy_btn)
        lay.addWidget(self.edit_btn)

        self._state.identityChanged.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        pal = tokens.current()
        ident = self._state.identity
        mono = "font-family: 'Cascadia Mono','DejaVu Sans Mono',monospace;"
        if ident is None:
            self.avatar.setText("?")
            self.avatar.setStyleSheet(
                f"background: {pal.bg_surface_alt}; color: {pal.text_muted}; border-radius: 26px; font-size: 20px; font-weight: 700;"
            )
            self.name_label.setText("Sin identificar")
            self.detail_label.setText("Requerido antes de conectar o preparar carpetas.")
            self.session_label.setText("")
            self.copy_btn.setEnabled(False)
            self.edit_btn.setText("Identificarme")
            return
        initials = "".join(w[0] for w in ident.full_name.split()[:2]).upper() or "?"
        self.avatar.setText(initials)
        self.avatar.setStyleSheet(
            f"background: {pal.accent_text}; color: {tokens.ON_BRAND}; border-radius: 26px; font-size: 18px; font-weight: 700;"
        )
        self.name_label.setText(ident.full_name)
        self.detail_label.setText(f"Identificador {ident.student_id} · Grupo {ident.group}")
        self.session_label.setText(f"Sesión {ident.session_id}")
        self.session_label.setStyleSheet(f"{mono} color: {pal.text_muted};")
        self.copy_btn.setEnabled(True)
        self.edit_btn.setText("Cambiar")

    def _copy_session(self) -> None:
        ident = self._state.identity
        if ident:
            QGuiApplication.clipboard().setText(ident.session_id)
