"""Avisos consistentes (InfoBar) con detalle técnico opcional."""

from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import QWidget
from qfluentwidgets import InfoBar, InfoBarPosition, PushButton

# Duraciones (ms): éxito breve, errores más largos, críticos permanentes
DURATION_SUCCESS = 3000
DURATION_INFO = 4000
DURATION_WARNING = 6000
DURATION_ERROR = 8000


def show_toast(parent: QWidget, level: str, title: str, content: str, detail: str = "") -> None:
    """Muestra un aviso. Si hay `detail`, añade el botón «Ver detalles técnicos»."""
    if parent is None or not shiboken6.isValid(parent):
        return
    factory = {
        "success": (InfoBar.success, DURATION_SUCCESS),
        "info": (InfoBar.info, DURATION_INFO),
        "warning": (InfoBar.warning, DURATION_WARNING),
        "error": (InfoBar.error, DURATION_ERROR),
    }.get(level, (InfoBar.info, DURATION_INFO))
    fn, duration = factory
    bar = fn(
        title=title,
        content=content,
        isClosable=True,
        position=InfoBarPosition.TOP_RIGHT,
        duration=duration,
        parent=parent,
    )
    if detail:
        from komodo.ui.dialogs.error_detail_dialog import ErrorDetailDialog

        btn = PushButton("Ver detalles técnicos", bar)

        def _open() -> None:
            dlg = ErrorDetailDialog(title, content, detail, parent)
            dlg.exec()

        btn.clicked.connect(_open)
        bar.addWidget(btn)
