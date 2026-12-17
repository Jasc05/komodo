"""Bloques «esqueleto» con brillo animado para estados de carga."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPaintEvent
from PySide6.QtWidgets import QVBoxLayout, QWidget

from komodo.ui.theme import animations, tokens


class SkeletonBlock(QWidget):
    """Rectángulo redondeado con un destello que lo recorre (1,4 s, en bucle)."""

    def __init__(self, height: int = 16, radius: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(height)
        self._radius = radius
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(-0.3)
        self._anim.setEndValue(1.3)
        self._anim.setDuration(1400)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_phase)

    def _on_phase(self, value) -> None:
        self._phase = float(value)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not animations.reduce_motion():
            self._anim.start()

    def hideEvent(self, event) -> None:
        self._anim.stop()
        super().hideEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        pal = tokens.current()
        base = QColor(pal.text_muted)
        base.setAlpha(34)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        painter.setBrush(base)
        painter.drawRoundedRect(rect, self._radius, self._radius)
        if self._anim.state() == QVariantAnimation.State.Running:
            w = rect.width()
            grad = QLinearGradient(self._phase * w - 0.3 * w, 0, self._phase * w + 0.3 * w, 0)
            shine = QColor(pal.text_muted)
            shine.setAlpha(0)
            mid = QColor(pal.text_muted)
            mid.setAlpha(46)
            grad.setColorAt(0.0, shine)
            grad.setColorAt(0.5, mid)
            grad.setColorAt(1.0, shine)
            painter.setBrush(grad)
            painter.drawRoundedRect(rect, self._radius, self._radius)
        painter.end()


class SkeletonList(QWidget):
    """Varias filas esqueleto con anchos variados (carga de listas de datos)."""

    def __init__(self, rows: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        for i in range(rows):
            block = SkeletonBlock(18, 6, self)
            block.setMaximumWidth(560 - (i % 3) * 90)
            lay.addWidget(block)
