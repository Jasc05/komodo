"""Estado vacío amable: emblema atenuado, frase útil y acción opcional."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, PushButton, StrongBodyLabel

from komodo.ui.theme.icons import KomodoIcons


class EmptyState(QWidget):
    actionClicked = Signal()

    def __init__(
        self,
        title: str,
        text: str,
        button_text: str = "",
        parent: QWidget | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 20 if compact else 32, 16, 20 if compact else 32)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon = QLabel(self)
        size = 40 if compact else 64
        pm: QPixmap = KomodoIcons.emblem(size).pixmap(size, size)
        icon.setPixmap(pm)
        icon.setStyleSheet("background: transparent;")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Atenuado: el emblema no debe competir con los datos
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        eff = QGraphicsOpacityEffect(icon)
        eff.setOpacity(0.45)
        icon.setGraphicsEffect(eff)
        lay.addWidget(icon)

        self.title_label = StrongBodyLabel(title, self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title_label)

        self.text_label = (CaptionLabel if compact else BodyLabel)(text, self)
        self.text_label.setWordWrap(True)
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.text_label)

        self.button: PushButton | None = None
        if button_text:
            self.button = PushButton(button_text, self)
            self.button.clicked.connect(self.actionClicked.emit)
            lay.addWidget(self.button, 0, Qt.AlignmentFlag.AlignCenter)

    def set_texts(self, title: str, text: str) -> None:
        self.title_label.setText(title)
        self.text_label.setText(text)
