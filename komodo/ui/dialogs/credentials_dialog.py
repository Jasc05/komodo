"""Diálogo de credenciales (Acción 4). La contraseña nunca se guarda."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    LineEdit,
    MessageBoxBase,
    PasswordLineEdit,
    StrongBodyLabel,
    SubtitleLabel,
)

from komodo.core.models import Device
from komodo.core.validators import validate_username
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens


class CredentialsDialog(MessageBoxBase):
    """Pide usuario y contraseña mostrando claramente A QUÉ equipo se entra."""

    def __init__(
        self,
        parent: QWidget,
        device: Device | None,
        username: str = "",
        error: str = "",
        all_devices: int = 0,
    ) -> None:
        super().__init__(parent)
        pal = tokens.current()
        title = "Conectar a todos los equipos" if device is None else f"Conectar a {device.name}"
        self.viewLayout.addWidget(SubtitleLabel(title, self))

        # Destino visible
        if device is not None:
            row = QHBoxLayout()
            row.addWidget(StrongBodyLabel(device.name, self))
            ip = CaptionLabel(f"{device.ip}:{device.port} · {device.protocol_label}", self)
            ip.setStyleSheet(f"font-family: 'Cascadia Mono','DejaVu Sans Mono',monospace; color: {pal.text_secondary};")
            row.addWidget(ip)
            row.addWidget(StatusPill("Windows" if device.os_kind.value == "windows" else "Linux", "info", self))
            row.addStretch(1)
            self.viewLayout.addLayout(row)
        else:
            hint = BodyLabel(
                f"Se usarán las mismas credenciales en {all_devices} equipos sin sesión que comparten cuenta. "
                "No se guardan en ningún lugar.",
                self,
            )
            hint.setWordWrap(True)
            self.viewLayout.addWidget(hint)

        self.viewLayout.addSpacing(6)
        self.viewLayout.addWidget(CaptionLabel("Usuario", self))
        self.user_edit = LineEdit(self)
        self.user_edit.setText(username)
        self.user_edit.setClearButtonEnabled(True)
        self.viewLayout.addWidget(self.user_edit)

        self.viewLayout.addWidget(CaptionLabel("Contraseña", self))
        self.pass_edit = PasswordLineEdit(self)
        self.pass_edit.setPlaceholderText("Contraseña de la cuenta (no se guarda)")
        self.viewLayout.addWidget(self.pass_edit)

        self.error_label = CaptionLabel(error, self)
        self.error_label.setStyleSheet(f"color: {pal.error}; font-weight: 600;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(bool(error))
        self.viewLayout.addWidget(self.error_label)

        self.yesButton.setText("Conectar")
        self.cancelButton.setText("Cancelar")
        self.widget.setMinimumWidth(440)
        self.pass_edit.returnPressed.connect(self._try_accept)
        self.user_edit.returnPressed.connect(lambda: self.pass_edit.setFocus())
        # Foco inicial útil: contraseña si hay usuario, usuario si no
        (self.pass_edit if username else self.user_edit).setFocus()

    def _try_accept(self) -> None:
        if self.validate():
            self.accept()

    def validate(self) -> bool:
        ok, msg = validate_username(self.user_edit.text())
        if not ok:
            self._show_error(msg)
            return False
        if not self.pass_edit.text():
            self._show_error("Escribe la contraseña de la cuenta.")
            return False
        return True

    def _show_error(self, msg: str) -> None:
        self.error_label.setText(msg)
        self.error_label.setVisible(True)

    @property
    def username(self) -> str:
        return self.user_edit.text().strip()

    def take_password(self) -> str:
        """Entrega la contraseña y limpia el campo inmediatamente."""
        pwd = self.pass_edit.text()
        self.pass_edit.clear()
        return pwd
