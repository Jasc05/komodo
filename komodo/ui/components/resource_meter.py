"""Medidor horizontal de uso (CPU / RAM / disco) con umbrales y animación."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel

from komodo.core.state import THRESHOLD_CRITICAL, THRESHOLD_HIGH
from komodo.ui.theme import animations, tokens


class _Bar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self.value = 0.0          # 0..100 mostrado
        self.color = QColor(tokens.current().text_muted)  # valor inicial neutro del tema
        self.dimmed = False

    def paintEvent(self, event: QPaintEvent) -> None:
        pal = tokens.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        track = QColor(pal.text_muted)
        track.setAlpha(40)
        r = QRectF(self.rect())
        p.setBrush(track)
        p.drawRoundedRect(r, 4, 4)
        w = r.width() * max(0.0, min(100.0, self.value)) / 100.0
        if w > 0:
            c = QColor(self.color)
            c.setAlphaF(0.4 if self.dimmed else 1.0)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(0, 0, max(w, 8.0), r.height()), 4, 4)
        p.end()


UsageBar = _Bar  # barra fina reutilizable (p. ej. un medidor por núcleo de CPU)


class ResourceMeter(QWidget):
    """Etiqueta + barra + valores. Nivel indicado con texto, no solo con color."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._shown = 0.0
        self._anim = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.name_label = CaptionLabel(label, self)
        self.value_label = CaptionLabel("—", self)
        self.level_label = CaptionLabel("", self)
        head.addWidget(self.name_label)
        head.addStretch(1)
        head.addWidget(self.level_label)
        head.addWidget(self.value_label)
        lay.addLayout(head)

        self.bar = _Bar(self)
        lay.addWidget(self.bar)
        self.detail_label = CaptionLabel("", self)
        lay.addWidget(self.detail_label)
        self.update_style()
        self.set_unavailable("Sin datos")

    def update_style(self) -> None:
        self.name_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.detail_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.value_label.setStyleSheet(f"font-weight: 600; color: {tokens.current().text_primary};")

    def _level(self, percent: float) -> tuple[str, QColor]:
        pal = tokens.current()
        if percent >= THRESHOLD_CRITICAL:
            return "Crítico", QColor(pal.error)
        if percent >= THRESHOLD_HIGH:
            return "Alto", QColor(tokens.BRAND_YELLOW)
        return "", QColor(pal.info)

    def set_value(self, percent: float | None, detail: str = "", stale: bool = False) -> None:
        if percent is None:
            self.set_unavailable("No disponible")
            self.detail_label.setText(detail)
            return
        level, color = self._level(percent)
        pal = tokens.current()
        self.bar.color = color
        self.bar.dimmed = stale
        self.value_label.setText(f"{percent:.0f} %")
        self.level_label.setText(level)
        if level == "Crítico":
            self.level_label.setStyleSheet(f"font-weight: 700; color: {pal.error};")
        elif level == "Alto":
            self.level_label.setStyleSheet(f"font-weight: 700; color: {pal.warning};")
        self.detail_label.setText(detail)
        start = self._shown
        self._shown = percent
        if animations.reduce_motion() or abs(start - percent) < 0.5:
            self.bar.value = percent
            self.bar.update()
        else:
            self._anim = animations.make_value_animation(start, percent, self._on_tick, animations.DURATION_METER, self)

    def set_unavailable(self, text: str) -> None:
        self.bar.value = 0.0
        self.bar.update()
        self._shown = 0.0
        self.value_label.setText("—")
        self.level_label.setText("")
        self.detail_label.setText(text)

    def _on_tick(self, v) -> None:
        self.bar.value = float(v)
        self.bar.update()
