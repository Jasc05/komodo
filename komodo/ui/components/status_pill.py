"""Píldora visual de estado combinando icono, texto y color de fondo."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import CaptionLabel

from komodo.ui.theme import animations, tokens


class StatusPill(QWidget):
    """Píldora semántica: nunca comunica un estado solo con color (glifo + texto + color)."""

    def __init__(
        self,
        text: str = "Desconocido",
        variant: str = "neutral",
        parent: QWidget | None = None,
        pulsing: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("statusPill")
        self._text = text
        self._variant = variant  # success, warning, error, info, neutral
        self._pulsing = False
        self._pulse_alpha = 1.0
        self._text_color = tokens.current().text_primary  # se reemplaza al aplicar la variante
        self._bg_color = QColor()

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(26, 4, 12, 4)  # espacio a la izquierda para el glifo
        self._layout.setSpacing(0)

        self.label = CaptionLabel(self._text, self)
        self._layout.addWidget(self.label)
        self.setFixedHeight(26)

        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.35)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(1200)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse)

        self.update_style()
        self.set_pulsing(pulsing)

    @property
    def text(self) -> str:
        return self._text

    @property
    def variant(self) -> str:
        return self._variant

    def set_status(self, text: str, variant: str, pulsing: bool = False) -> None:
        """Actualiza el texto, la variante de color y si el glifo late."""
        changed = (text != self._text) or (variant != self._variant)
        self._text = text
        self._variant = variant
        if changed:
            self.label.setText(text)
            self.update_style()
            self.adjustSize()
        self.set_pulsing(pulsing)
        self.update()

    def set_pulsing(self, pulsing: bool) -> None:
        if pulsing == self._pulsing:
            return
        self._pulsing = pulsing
        if pulsing and not animations.reduce_motion():
            self._pulse_anim.start()
        else:
            self._pulse_anim.stop()
            self._pulse_alpha = 1.0
        self.update()

    def _on_pulse(self, value) -> None:
        self._pulse_alpha = float(value)
        self.update()

    def update_style(self) -> None:
        """Calcula los colores según el tema y la variante."""
        pal = tokens.current()
        colors = {
            "success": pal.success,
            "warning": pal.warning,
            "error": pal.error,
            "info": pal.info,
        }
        self._text_color = colors.get(self._variant, pal.text_secondary)
        if self._variant == "warning":
            self._bg_color = QColor(tokens.BRAND_YELLOW)
            self._bg_color.setAlpha(48)
        elif self._variant in colors:
            self._bg_color = QColor(self._text_color)
            self._bg_color.setAlpha(36)
        else:
            self._bg_color = QColor(pal.text_muted)
            self._bg_color.setAlpha(36)
        self.label.setStyleSheet(
            f"color: {self._text_color}; font-weight: 600; background: transparent;"
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._bg_color)
        radius = self.height() / 2
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)

        # Glifo a la izquierda (forma distinta por estado)
        color = QColor(self._text_color)
        color.setAlphaF(self._pulse_alpha)
        cx, cy = 14.0, self.height() / 2
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        if self._variant == "success":      # check
            path.moveTo(cx - 4, cy)
            path.lineTo(cx - 1, cy + 3)
            path.lineTo(cx + 4.5, cy - 3.5)
        elif self._variant == "error":      # equis
            path.moveTo(cx - 3.5, cy - 3.5)
            path.lineTo(cx + 3.5, cy + 3.5)
            path.moveTo(cx + 3.5, cy - 3.5)
            path.lineTo(cx - 3.5, cy + 3.5)
        elif self._variant == "warning":    # signo de exclamación
            path.moveTo(cx, cy - 4.5)
            path.lineTo(cx, cy + 0.8)
            painter.drawPath(path)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(cx - 1.2, cy + 2.6, 2.4, 2.4))
            painter.end()
            return
        elif self._variant == "info":       # punto sólido (late cuando está en curso)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(cx - 3.5, cy - 3.5, 7, 7))
            painter.end()
            return
        else:                               # círculo hueco
            painter.drawEllipse(QRectF(cx - 3.5, cy - 3.5, 7, 7))
            painter.end()
            return
        painter.drawPath(path)
        painter.end()
