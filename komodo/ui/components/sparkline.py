"""Gráfica mínima de línea para ver cómo varía un porcentaje (0–100 %) entre mediciones."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from komodo.ui.theme import tokens


class Sparkline(QWidget):
    """Línea con área suave; el eje vertical es siempre 0–100 % para no exagerar variaciones."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(72)
        self.setFixedHeight(72)
        self._values: list[float] = []

    def set_values(self, values: list[float]) -> None:
        self._values = list(values)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        pal = tokens.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 4, -1, -4)

        # Líneas guía al 0, 50 y 100 %
        guide = QColor(pal.text_muted)
        guide.setAlpha(50)
        painter.setPen(QPen(guide, 1))
        for frac in (0.0, 0.5, 1.0):
            y = rect.bottom() - rect.height() * frac
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        if len(self._values) < 2:
            painter.setPen(QColor(pal.text_muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Haz otra medición para ver la variación")
            painter.end()
            return

        step = rect.width() / (len(self._values) - 1)
        points = [
            QPointF(rect.left() + i * step, rect.bottom() - rect.height() * max(0.0, min(100.0, v)) / 100.0)
            for i, v in enumerate(self._values)
        ]
        line = QPainterPath(points[0])
        for pt in points[1:]:
            line.lineTo(pt)
        area = QPainterPath(line)
        area.lineTo(QPointF(points[-1].x(), rect.bottom()))
        area.lineTo(QPointF(points[0].x(), rect.bottom()))
        area.closeSubpath()

        accent = QColor(pal.accent_text)
        fill = QColor(accent)
        fill.setAlpha(36)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(area)
        pen = QPen(accent, 2)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)
        painter.setBrush(accent)
        painter.drawEllipse(points[-1], 3.5, 3.5)
        painter.end()
