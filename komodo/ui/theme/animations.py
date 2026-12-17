"""Utilidades de animación suaves y seguras para KOMODO.

Reglas de robustez:
- Las animaciones respetan el ajuste «Reducir animaciones» (duración 0, sin movimiento).
- Con QGraphicsOpacityEffect el efecto se elimina al terminar para evitar artefactos.
- Si el widget se destruye durante la animación, no se produce ningún error.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

_reduce_motion = False

DURATION_HOVER = 120
DURATION_ENTER = 220
DURATION_PAGE = 180
DURATION_METER = 400
DURATION_COUNT = 500


def set_reduce_motion(enabled: bool) -> None:
    """Activa o desactiva globalmente la reducción de animaciones."""
    global _reduce_motion
    _reduce_motion = bool(enabled)


def reduce_motion() -> bool:
    return _reduce_motion


def fade_in(widget: QWidget, duration: int = DURATION_ENTER, delay: int = 0) -> None:
    """Aparición con fundido (sin desplazamiento, para no mover layouts)."""
    if _reduce_motion or widget is None or not shiboken6.isValid(widget):
        return

    def _start() -> None:
        if not shiboken6.isValid(widget):
            return
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", widget)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _done() -> None:
            if shiboken6.isValid(widget):
                widget.setGraphicsEffect(None)

        anim.finished.connect(_done)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    if delay > 0:
        QTimer.singleShot(delay, _start)
    else:
        _start()


def stagger_fade_in(widgets: list[QWidget], step_ms: int = 40, max_items: int = 8) -> None:
    """Aparición escalonada de varios elementos (máximo `max_items` animados)."""
    for i, w in enumerate(widgets[:max_items]):
        fade_in(w, DURATION_ENTER, delay=i * step_ms)


def slide_fade_in(widget: QWidget, dy: int = 8, duration: int = DURATION_ENTER) -> None:
    """Fundido + ligero desplazamiento vertical; se usa en elementos aislados (diálogos, avisos)."""
    if _reduce_motion or not shiboken6.isValid(widget):
        return
    end_pos = widget.pos()
    widget.move(end_pos + QPoint(0, dy))
    anim = QPropertyAnimation(widget, b"pos", widget)
    anim.setDuration(duration)
    anim.setStartValue(end_pos + QPoint(0, dy))
    anim.setEndValue(end_pos)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
    fade_in(widget, duration)


def make_value_animation(
    start: float,
    end: float,
    on_value,
    duration: int = DURATION_METER,
    parent=None,
) -> QVariantAnimation:
    """Crea y lanza una animación numérica; con «reducir animaciones» salta al valor final."""
    anim = QVariantAnimation(parent)
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setDuration(0 if _reduce_motion else duration)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.valueChanged.connect(on_value)
    anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
    return anim
