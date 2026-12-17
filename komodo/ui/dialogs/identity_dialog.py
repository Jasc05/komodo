"""Identificación del estudiante (Acción 6)."""

from __future__ import annotations

import re

from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
    LineEdit,
    MessageBoxBase,
    SubtitleLabel,
)

from komodo.core.controller import AppController
from komodo.core.validators import validate_student_id
from komodo.ui.theme import tokens


def suggest_student_id(full_name: str) -> str:
    """Propone un identificador tipo «JSanchez» (inicial + primer apellido)."""
    parts = [p for p in re.split(r"\s+", full_name.strip()) if p]
    if len(parts) < 2:
        return ""
    last = parts[-2] if len(parts) >= 3 else parts[-1]
    norm = (
        (parts[0][0] + last)
        .translate(str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunAEIOUUN"))
    )
    return re.sub(r"[^A-Za-z0-9]", "", norm)


class IdentityDialog(MessageBoxBase):
    def __init__(
        self,
        parent: QWidget,
        controller: AppController,
        name: str = "",
        group: str = "",
        student_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        pal = tokens.current()
        self.viewLayout.addWidget(SubtitleLabel("Identificación del estudiante", self))
        intro = BodyLabel(
            "Estos datos se asocian a cada operación y a tu carpeta en los equipos.", self
        )
        intro.setWordWrap(True)
        self.viewLayout.addWidget(intro)

        self.viewLayout.addWidget(CaptionLabel("Nombre completo", self))
        self.name_edit = LineEdit(self)
        self.name_edit.setText(name)
        self.name_edit.setPlaceholderText("Ej. Javier Sánchez")
        self.viewLayout.addWidget(self.name_edit)

        self.viewLayout.addWidget(CaptionLabel("Grupo", self))
        self.group_edit = LineEdit(self)
        self.group_edit.setText(group)
        self.group_edit.setPlaceholderText("Ej. 2GS231")
        self.viewLayout.addWidget(self.group_edit)

        self.viewLayout.addWidget(CaptionLabel("Identificador (nombre de tu carpeta)", self))
        self.id_edit = LineEdit(self)
        self.id_edit.setText(student_id or suggest_student_id(name))
        self.id_edit.setPlaceholderText("Ej. AMartinez — solo letras, números, guion y guion bajo")
        self.viewLayout.addWidget(self.id_edit)

        self.validated_check = CheckBox("El identificador fue asignado o validado por el docente", self)
        self.viewLayout.addWidget(self.validated_check)

        self.error_label = CaptionLabel("", self)
        self.error_label.setStyleSheet(f"color: {pal.error}; font-weight: 600;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.viewLayout.addWidget(self.error_label)

        self.name_edit.textChanged.connect(self._maybe_suggest)
        self.yesButton.setText("Guardar identidad")
        self.cancelButton.setText("Más tarde")
        self.widget.setMinimumWidth(480)
        self._id_touched = bool(student_id)
        self.id_edit.textEdited.connect(lambda _t: setattr(self, "_id_touched", True))

    def _maybe_suggest(self, text: str) -> None:
        if not self._id_touched:
            self.id_edit.setText(suggest_student_id(text))

    def validate(self) -> bool:
        ok, msg = validate_student_id(self.id_edit.text())
        if not ok:
            return self._fail(msg)
        done, err = self._controller.set_identity(
            self.name_edit.text(),
            self.group_edit.text(),
            self.id_edit.text(),
            self.validated_check.isChecked(),
        )
        if not done:
            return self._fail(err)
        return True

    def _fail(self, msg: str) -> bool:
        self.error_label.setText(msg)
        self.error_label.show()
        return False
