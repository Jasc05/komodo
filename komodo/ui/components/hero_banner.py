"""Héroe del Panel principal: degradado de marca con el emblema como marca de agua."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons


class HeroBanner(QWidget):
    """Banner con saludo y dos acciones rápidas. El texto es siempre blanco sobre el rojo de marca."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(150)
        self._mark = KomodoIcons.emblem(256).pixmap(256, 256)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(4)

        self.title_label = QLabel("Bienvenido a KOMODO", self)
        self.title_label.setStyleSheet(
            f"color: {tokens.ON_BRAND}; font-size: 26px; font-weight: 700; background: transparent;"
        )
        self.sub_label = QLabel("", self)
        self.sub_label.setStyleSheet(
            f"color: {tokens.ON_BRAND}; font-size: 14px; background: transparent;"
        )
        self.sub_label.setWordWrap(True)
        lay.addWidget(self.title_label)
        lay.addWidget(self.sub_label)
        lay.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.primary_btn = QPushButton("Conectar a todos", self)
        self.secondary_btn = QPushButton("Actualizar estado", self)
        for btn in (self.primary_btn, self.secondary_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(34)
        self.primary_btn.setStyleSheet(
            f"QPushButton {{ background: {tokens.ON_BRAND}; color: {tokens.BRAND_RED_DEEP};"
            f" border: none; border-radius: 6px; padding: 0 16px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: rgba(255,255,255,0.88); }}"
            f"QPushButton:pressed {{ background: rgba(255,255,255,0.75); }}"
            f"QPushButton:disabled {{ background: rgba(255,255,255,0.45); }}"
        )
        self.secondary_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255,255,255,0.14); color: {tokens.ON_BRAND};"
            f" border: 1px solid rgba(255,255,255,0.55); border-radius: 6px; padding: 0 16px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: rgba(255,255,255,0.24); }}"
            f"QPushButton:pressed {{ background: rgba(255,255,255,0.32); }}"
        )
        row.addWidget(self.primary_btn)
        row.addWidget(self.secondary_btn)
        row.addStretch(1)
        lay.addLayout(row)

    def set_greeting(self, title: str, subtitle: str) -> None:
        self.title_label.setText(title)
        self.sub_label.setText(subtitle)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12, 12)
        p.setClipPath(clip)
        grad = QLinearGradient(QPointF(0, 0), QPointF(rect.width(), rect.height()))
        grad.setColorAt(0.0, QColor(tokens.BRAND_RED))
        grad.setColorAt(1.0, QColor(tokens.BRAND_RED_DEEP))
        p.fillRect(rect, grad)
        # Marca de agua del emblema (12 %)
        size = rect.height() * 1.25
        p.setOpacity(0.12)
        p.drawPixmap(
            QRectF(rect.width() - size * 0.85, rect.height() / 2 - size / 2, size, size),
            self._mark,
            QRectF(self._mark.rect()),
        )
        p.end()
