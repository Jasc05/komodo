"""Diálogos de las acciones 21 a 25: pedir un nombre y decidir qué hacer ante un nombre repetido."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    LineEdit,
    MessageBoxBase,
    PushButton,
    SubtitleLabel,
)

from komodo.adapters.base import FileEntry
from komodo.core.validators import validate_path_segment
from komodo.services.file_models import Collision
from komodo.services.transfer_metrics import format_bytes
from komodo.ui.theme import tokens


class NameDialog(MessageBoxBase):
    """Pide un nombre de carpeta o archivo y lo valida mientras se escribe (sin enviar nada aún)."""

    def __init__(self, title: str, message: str, initial: str, accept_text: str, parent: QWidget,
                 validator: Callable[[str], tuple[bool, str]] = validate_path_segment) -> None:
        super().__init__(parent)
        self._validator = validator
        self.title_label = SubtitleLabel(title, self)
        self.message_label = BodyLabel(message, self)
        self.message_label.setWordWrap(True)
        self.edit = LineEdit(self)
        self.edit.setText(initial)
        self.edit.setMinimumWidth(380)
        self.edit.setClearButtonEnabled(True)
        self.error_label = CaptionLabel("", self)
        self.error_label.setWordWrap(True)
        self.error_label.setTextColor(tokens.LIGHT_PALETTE.error, tokens.DARK_PALETTE.error)
        for widget in (self.title_label, self.message_label, self.edit, self.error_label):
            self.viewLayout.addWidget(widget)
        self.yesButton.setText(accept_text)
        self.cancelButton.setText("Cancelar")
        self.edit.textChanged.connect(self._check)
        self._check(initial)
        self.widget.setMinimumWidth(440)

    def _check(self, text: str) -> None:
        ok, msg = self._validator(text.strip())
        self.error_label.setText("" if ok or not text.strip() else msg)
        self.yesButton.setEnabled(ok)

    def value(self) -> str:
        return self.edit.text().strip()


def _entry_line(label: str, name: str, entry: FileEntry | None, size: int | None) -> str:
    when = f" · modificado {entry.modified}" if entry is not None and entry.modified else ""
    return f"{label}: {name} — {format_bytes(size)}{when}"


class CollisionDialog(MessageBoxBase):
    """El nombre ya existe: reemplazar, conservar ambos con un nombre nuevo o cancelar (nunca en silencio)."""

    def __init__(self, existing_name: str, existing: FileEntry | None, new_size: int | None,
                 suggested: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.choice: Collision | None = None
        self.viewLayout.addWidget(SubtitleLabel("Ya existe un archivo con ese nombre", self))
        text = BodyLabel(
            f"{_entry_line('Existente', existing_name, existing, existing.size_b if existing else None)}\n"
            f"{('Nuevo: ' + format_bytes(new_size)) if new_size is not None else ''}\n\n"
            f"«Conservar ambos» guarda el nuevo como «{suggested}». «Reemplazar» sobrescribe el existente.",
            self,
        )
        text.setWordWrap(True)
        self.viewLayout.addWidget(text)
        self.yesButton.setText("Reemplazar el existente")
        self.cancelButton.setText("Cancelar")
        self.keep_button = PushButton("Conservar ambos", self)
        self.buttonLayout.insertWidget(1, self.keep_button)
        self.keep_button.clicked.connect(self._keep)
        self.yesButton.clicked.connect(self._replace)
        self.widget.setMinimumWidth(440)

    def _keep(self) -> None:
        self.choice = Collision.RENAME
        self.accept()

    def _replace(self) -> None:
        self.choice = Collision.OVERWRITE
