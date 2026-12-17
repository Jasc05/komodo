"""Barra de contexto visible fija en todas las páginas de KOMODO."""

from __future__ import annotations

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon,
    TransparentPushButton,
)

from komodo.core.state import AppState
from komodo.ui.components.state_maps import session_pill
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens


class ContextBar(QFrame):
    """Barra de contexto exigida: Estudiante, equipo activo, IP y estado de conexión."""

    request_identity = Signal()
    device_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("contextBar")
        self.setFixedHeight(48)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(16)

        # Sección del estudiante
        self.student_icon = QLabel(self)
        self.student_icon.setPixmap(FluentIcon.PEOPLE.icon().pixmap(18, 18))
        self.student_label = CaptionLabel("No identificado", self)

        self.identify_button = TransparentPushButton("Identifícate", self)
        self.identify_button.setIcon(FluentIcon.EDIT)
        self.identify_button.setFixedHeight(28)
        self.identify_button.clicked.connect(self.request_identity.emit)

        # Separador vertical
        sep1 = QFrame(self)
        sep1.setFrameShape(QFrame.Shape.VLine)
        sep1.setFixedWidth(1)

        # Sección de equipo activo
        self.device_icon = QLabel(self)
        self.device_icon.setPixmap(FluentIcon.IOT.icon().pixmap(18, 18))

        device_prefix = CaptionLabel("Equipo activo:", self)
        self.device_combo = ComboBox(self)
        self.device_combo.setMinimumWidth(160)
        self.device_combo.setFixedHeight(30)
        self.device_combo.currentTextChanged.connect(self._on_combo_changed)

        self.ip_label = CaptionLabel("—", self)
        self.ip_label.setStyleSheet("font-family: monospace; font-size: 12px;")

        # Separador vertical
        sep2 = QFrame(self)
        sep2.setFrameShape(QFrame.Shape.VLine)
        sep2.setFixedWidth(1)

        # Estado de conexión
        conn_prefix = CaptionLabel("Conexión:", self)
        self.status_pill = StatusPill("Desconectado", "neutral", self)

        # Agregar al layout
        layout.addWidget(self.student_icon)
        layout.addWidget(self.student_label)
        layout.addWidget(self.identify_button)
        layout.addWidget(sep1)
        layout.addWidget(self.device_icon)
        layout.addWidget(device_prefix)
        layout.addWidget(self.device_combo)
        layout.addWidget(self.ip_label)
        layout.addWidget(sep2)
        layout.addWidget(conn_prefix)
        layout.addWidget(self.status_pill)
        layout.addStretch(1)

        self.update_style()

    def update_style(self) -> None:
        """Actualiza el estilo del contenedor según el tema."""
        pal = tokens.current()
        self.setStyleSheet(
            f"ContextBar {{"
            f"  background-color: {pal.bg_surface};"
            f"  border: 1px solid {pal.border};"
            f"  border-radius: 8px;"
            f"}}"
        )
        self.status_pill.update_style()

    def bind(self, state: AppState) -> None:
        """Conecta la barra al estado central para que refleje siempre la realidad."""
        self._state = state
        state.devicesChanged.connect(self._sync)
        state.activeDeviceChanged.connect(self._sync)
        state.identityChanged.connect(self._sync)
        state.sessionChanged.connect(self._sync)
        self.device_changed.connect(self._on_user_selected)
        self._sync()

    @Slot(str)
    def _on_user_selected(self, name: str) -> None:
        dev = self._state.get_device(name)
        if dev is not None:
            self._state.set_active_device(dev.id)

    @Slot()
    def _sync(self, *_args: object) -> None:
        state = self._state
        ident = state.identity
        if ident is not None:
            self.set_identity(ident.full_name, ident.student_id or "sin matrícula", ident.group)
        else:
            self.set_identity(None, None, None)
        devices = [{"id": d.id, "name": d.name} for d in state.devices]
        self.update_device_list(devices, state.active_device_id)
        dev = state.active_device
        if dev is None:
            self.set_active_device_info("", "Desconectado", "neutral")
            return
        text, variant, _late = session_pill(state.get_session_state(dev.id))
        self.set_active_device_info(f"{dev.ip}:{dev.port}", text, variant)

    def _on_combo_changed(self, text: str) -> None:
        if text:
            self.device_changed.emit(text)

    def set_identity(
        self,
        full_name: str | None,
        student_id: str | None,
        group: str | None,
    ) -> None:
        """Actualiza la visualización de la identidad del estudiante."""
        if full_name and student_id:
            txt = f"{full_name} · {student_id}"
            if group:
                txt += f" ({group})"
            self.student_label.setText(txt)
            self.identify_button.setText("Cambiar")
        else:
            self.student_label.setText("Sin identificar — Requerido para operar")
            self.identify_button.setText("Identifícate")

    def update_device_list(self, devices: list[dict], active_id: str | None) -> None:
        """Actualiza la lista de equipos en el selector desplegable."""
        names = [dev.get("name", dev.get("id", "")) for dev in devices]
        current = [self.device_combo.itemText(i) for i in range(self.device_combo.count())]
        if names == current and devices:
            # Misma lista: solo se ajusta la selección, sin reconstruir el desplegable
            for i, dev in enumerate(devices):
                if active_id and dev.get("id") == active_id and self.device_combo.currentIndex() != i:
                    self.device_combo.blockSignals(True)
                    self.device_combo.setCurrentIndex(i)
                    self.device_combo.blockSignals(False)
            return
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        selected_index = 0

        for i, dev in enumerate(devices):
            name = dev.get("name", dev.get("id", ""))
            self.device_combo.addItem(name, userData=dev.get("id"))
            if active_id and dev.get("id") == active_id:
                selected_index = i

        if devices:
            self.device_combo.setCurrentIndex(selected_index)
        self.device_combo.blockSignals(False)

    def set_active_device_info(
        self,
        ip: str,
        session_text: str,
        session_variant: str,
    ) -> None:
        """Actualiza la IP y la píldora de sesión del equipo activo."""
        self.ip_label.setText(ip if ip else "—")
        self.status_pill.set_status(session_text, session_variant)
