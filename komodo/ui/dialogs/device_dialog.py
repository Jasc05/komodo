"""Alta y edición de equipos (Acción 3) con validación en vivo."""

from __future__ import annotations

import uuid

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    LineEdit,
    MessageBoxBase,
    SubtitleLabel,
)

from komodo.config.constants import (
    DEFAULT_USER_LINUX,
    DEFAULT_USER_WINDOWS,
    PRACTICE_SERVICE_PORT,
)
from komodo.core.controller import AppController
from komodo.core.models import DEFAULT_PORT_SSH, DEFAULT_PORT_WINRM, PROTO_SSH, Device, OSKind
from komodo.core.validators import (
    validate_device_name,
    validate_ip_or_host,
    validate_port,
    validate_username,
)
from komodo.ui.components.port_edit import PortEdit
from komodo.ui.theme import tokens


class DeviceDialog(MessageBoxBase):
    def __init__(self, parent: QWidget, controller: AppController, device: Device | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._device = device
        self._is_new = device is None
        pal = tokens.current()
        self._err_style = f"color: {pal.error}; font-weight: 600;"

        self.viewLayout.addWidget(
            SubtitleLabel("Registrar equipo" if self._is_new else f"Editar {device.name}", self)
        )

        self.name_edit = LineEdit(self)
        self.addr_edit = LineEdit(self)
        self.port_spin = PortEdit(self)
        self.os_combo = ComboBox(self)
        self.os_combo.addItems(["Linux", "Windows"])
        self.user_edit = LineEdit(self)
        self.desc_edit = LineEdit(self)
        self.desc_edit.setMaxLength(120)

        self.name_err = self._field("Nombre del equipo", self.name_edit, "Ej. raspi04")
        self.addr_err = self._field("Dirección IP o nombre DNS", self.addr_edit, "Ej. 192.168.0.14")

        row = QHBoxLayout()
        col_a, col_b, col_c = QVBoxLayout(), QVBoxLayout(), QVBoxLayout()
        self.port_label = CaptionLabel("Puerto de administración (SSH 22)", self)
        col_a.addWidget(self.port_label)
        col_a.addWidget(self.port_spin)
        col_b.addWidget(CaptionLabel("Sistema operativo", self))
        col_b.addWidget(self.os_combo)
        col_c.addWidget(CaptionLabel("Usuario sugerido (la contraseña se pide al conectar)", self))
        col_c.addWidget(self.user_edit)
        row.addLayout(col_a)
        row.addLayout(col_b)
        row.addLayout(col_c, 1)
        self.viewLayout.addLayout(row)
        self.user_err = CaptionLabel("", self)
        self.user_err.setStyleSheet(self._err_style)
        self.user_err.hide()
        self.viewLayout.addWidget(self.user_err)

        self.service_port = PortEdit(self)
        self.service_port.setPlaceholderText(f"Opcional ({PRACTICE_SERVICE_PORT})")
        self.service_port.setText("")
        self.viewLayout.addWidget(
            CaptionLabel(f"Puerto TCP del servicio de práctica (laboratorio: {PRACTICE_SERVICE_PORT}; vacío = ninguno)", self)
        )
        self.viewLayout.addWidget(self.service_port)

        self.viewLayout.addWidget(CaptionLabel("Descripción (opcional)", self))
        self.viewLayout.addWidget(self.desc_edit)
        self.save_err = CaptionLabel("", self)
        self.save_err.setStyleSheet(self._err_style)
        self.save_err.setWordWrap(True)
        self.save_err.hide()
        self.viewLayout.addWidget(self.save_err)

        if device is not None:
            self.name_edit.setText(device.name)
            self.addr_edit.setText(device.ip)
            self.port_spin.setValue(device.port)
            self.os_combo.setCurrentIndex(1 if device.os_kind == OSKind.WINDOWS else 0)
            self.user_edit.setText(device.suggested_user)
            if device.service_port:
                self.service_port.setValue(device.service_port)
            self.desc_edit.setText(device.description)
            if device.is_seed:
                # Los 4 equipos del laboratorio conservan su nombre y sistema
                self.name_edit.setEnabled(False)
                self.os_combo.setEnabled(False)
        else:
            self.user_edit.setText(DEFAULT_USER_LINUX)
        self._os_index = self.os_combo.currentIndex()
        self.os_combo.currentIndexChanged.connect(self._on_os_changed)
        self._update_port_label()

        for edit in (self.name_edit, self.addr_edit, self.user_edit):
            edit.textChanged.connect(self._live_validate)
        self.yesButton.setText("Guardar")
        self.cancelButton.setText("Cancelar")
        self.widget.setMinimumWidth(500)
        self._live_validate()

    def _update_port_label(self) -> None:
        if self.os_combo.currentIndex() == 1:
            self.port_label.setText("Puerto de administración (WinRM 5985; SSH 22)")
        else:
            self.port_label.setText("Puerto de administración (SSH 22)")

    def _on_os_changed(self, index: int) -> None:
        """Al cambiar el sistema se proponen el puerto y el usuario habituales, sin pisar valores personalizados."""
        windows = index == 1
        old_default_port = DEFAULT_PORT_SSH if self._os_index != 1 else DEFAULT_PORT_WINRM
        old_default_user = DEFAULT_USER_LINUX if self._os_index != 1 else DEFAULT_USER_WINDOWS
        if self.port_spin.value() == old_default_port:
            self.port_spin.setValue(DEFAULT_PORT_WINRM if windows else DEFAULT_PORT_SSH)
        if self.user_edit.text().strip() in ("", old_default_user):
            self.user_edit.setText(DEFAULT_USER_WINDOWS if windows else DEFAULT_USER_LINUX)
        self._os_index = index
        self._update_port_label()

    def _field(self, label: str, edit: LineEdit, placeholder: str) -> CaptionLabel:
        self.viewLayout.addWidget(CaptionLabel(label, self))
        edit.setPlaceholderText(placeholder)
        self.viewLayout.addWidget(edit)
        err = CaptionLabel("", self)
        err.setStyleSheet(self._err_style)
        err.setWordWrap(True)
        err.hide()
        self.viewLayout.addWidget(err)
        return err

    @staticmethod
    def _set_err(label: CaptionLabel, msg: str) -> None:
        label.setText(msg)
        label.setVisible(bool(msg))

    def _live_validate(self) -> bool:
        ok_name, m_name = validate_device_name(self.name_edit.text()) if self.name_edit.text() else (False, "")
        ok_addr, m_addr = validate_ip_or_host(self.addr_edit.text()) if self.addr_edit.text() else (False, "")
        ok_user, m_user = validate_username(self.user_edit.text())
        # Los mensajes aparecen cuando el usuario ya escribió algo (sin gritar en campos vacíos)
        self._set_err(self.name_err, m_name if self.name_edit.text() and not ok_name else "")
        self._set_err(self.addr_err, m_addr if self.addr_edit.text() and not ok_addr else "")
        self._set_err(self.user_err, m_user if not ok_user else "")
        all_ok = ok_name and ok_addr and ok_user
        self.yesButton.setEnabled(all_ok)
        return all_ok

    def validate(self) -> bool:
        if not self._live_validate():
            return False
        ok_port, m_port = validate_port(self.port_spin.value())
        if not ok_port:
            self._set_err(self.save_err, m_port)
            return False
        base = self._device
        windows = self.os_combo.currentIndex() == 1
        port = int(self.port_spin.value())
        protocol = base.protocol if base and windows == (base.os_kind == OSKind.WINDOWS) else ""
        if windows and port == DEFAULT_PORT_SSH:
            protocol = PROTO_SSH                    # Windows con OpenSSH (no es el caso del laboratorio)
        elif windows and protocol == PROTO_SSH:
            protocol = ""
        device = Device(
            id=base.id if base else f"dev-{uuid.uuid4().hex[:8]}",
            name=self.name_edit.text().strip(),
            ip=self.addr_edit.text().strip(),
            port=port,
            os_kind=OSKind.WINDOWS if windows else OSKind.LINUX,
            suggested_user=self.user_edit.text().strip(),
            description=self.desc_edit.text().strip(),
            is_seed=base.is_seed if base else False,
            protocol=protocol,
            smb_port=base.smb_port if base else 445,
            service_port=self.service_port.value(),
        )
        ok, msg = self._controller.save_device(device, self._is_new)
        if not ok:
            self._set_err(self.save_err, msg)
            return False
        return True
