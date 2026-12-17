"""Página: Ajustes de la aplicación."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    LineEdit,
    SubtitleLabel,
    SwitchButton,
)

from komodo.config.constants import (
    DEFAULT_COMMAND_TIMEOUT_S,
    DEFAULT_CONNECT_TIMEOUT_S,
    DEFAULT_NET_PROBE_INTERVAL_S,
    DEFAULT_RESOURCE_INTERVAL_S,
)
from komodo.ui.components.seconds_picker import SecondsPicker
from komodo.ui.pages.base_page import BasePage
from komodo.ui.theme import tokens


class SettingsCard(CardWidget):
    """Tarjeta individual de configuración."""

    def __init__(
        self,
        title: str,
        description: str,
        widget: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(16)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)

        title_label = BodyLabel(title, self)
        desc_label = CaptionLabel(description, self)
        desc_label.setTextColor(
            tokens.LIGHT_PALETTE.text_secondary,
            tokens.DARK_PALETTE.text_secondary,
        )

        text_layout.addWidget(title_label)
        text_layout.addWidget(desc_label)

        layout.addLayout(text_layout, 1)
        layout.addWidget(widget)


class SettingsPage(BasePage):
    """Página de configuración de preferencias y tiempos de red."""

    theme_changed_requested = Signal(str)
    settings_saved = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Ajustes",
            subtitle="Preferencias de interfaz, tiempos de espera de red e intervalos de sondeo",
            object_name="settingsPage",
            parent=parent,
        )

        # 1. Apariencia
        sec1_title = SubtitleLabel("Apariencia e interfaz", self)
        self.add_widget(sec1_title)

        self.theme_combo = ComboBox(self)
        self.theme_combo.addItems(["Seguir al sistema (Auto)", "Tema claro", "Tema oscuro"])
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self.add_widget(
            SettingsCard(
                "Tema visual",
                "Selecciona el tema de color o adáptalo automáticamente al sistema",
                self.theme_combo,
                self,
            )
        )

        self.reduce_anim_switch = SwitchButton(self)
        self.reduce_anim_switch.setOnText("Reducidas")
        self.reduce_anim_switch.setOffText("Completas")
        self.add_widget(
            SettingsCard(
                "Reducir animaciones",
                "Minimiza los efectos de movimiento y transiciones visuales",
                self.reduce_anim_switch,
                self,
            )
        )

        # 2. Conexiones y red
        sec2_title = SubtitleLabel("Tiempos de espera e intervalos de red", self)
        self.add_widget(sec2_title)

        self.probe_interval_spin = SecondsPicker([5, 10, 15, 20, 30, 60, 120], self)
        self.probe_interval_spin.setValue(DEFAULT_NET_PROBE_INTERVAL_S)
        self.add_widget(
            SettingsCard(
                "Intervalo de verificación de red",
                "Frecuencia en segundos de la comprobación TCP a los puertos de administración (SSH 22 / WinRM 5985)",
                self.probe_interval_spin,
                self,
            )
        )

        self.resource_interval_spin = SecondsPicker([5, 10, 15, 20, 30, 60, 120], self)
        self.resource_interval_spin.setValue(DEFAULT_RESOURCE_INTERVAL_S)
        self.add_widget(
            SettingsCard(
                "Intervalo de actualización de recursos",
                "Frecuencia en segundos de consulta de CPU, RAM y disco de equipos conectados",
                self.resource_interval_spin,
                self,
            )
        )

        self.connect_timeout_spin = SecondsPicker([3, 5, 8, 10, 15, 20, 30], self)
        self.connect_timeout_spin.setValue(DEFAULT_CONNECT_TIMEOUT_S)
        self.add_widget(
            SettingsCard(
                "Tiempo límite de conexión (SSH / WinRM)",
                "Segundos máximos permitidos para establecer el canal de administración",
                self.connect_timeout_spin,
                self,
            )
        )

        self.cmd_timeout_spin = SecondsPicker([10, 15, 30, 60, 90, 120], self)
        self.cmd_timeout_spin.setValue(DEFAULT_COMMAND_TIMEOUT_S)
        self.add_widget(
            SettingsCard(
                "Tiempo límite de ejecución de comandos",
                "Segundos máximos de espera antes de cancelar un comando remoto",
                self.cmd_timeout_spin,
                self,
            )
        )

        self._build_local_base()
        self._build_services()

    def _build_local_base(self) -> None:
        sec = SubtitleLabel("Carpetas", self)
        self.add_widget(sec)
        self.local_base_edit = LineEdit(self)
        self.local_base_edit.setMinimumWidth(260)
        self.add_widget(
            SettingsCard(
                "Carpeta local base",
                "Relativa a tu carpeta de usuario (o ruta absoluta). Aquí se crea <ID>/Recuperados",
                self.local_base_edit,
                self,
            )
        )
        self.remote_win_edit = LineEdit(self)
        self.remote_win_edit.setMinimumWidth(260)
        self.add_widget(
            SettingsCard(
                "Carpeta raíz en Windows",
                "Donde se crea <ID> en bossgame (propuesta: C:\\Laboratorio). El docente la confirma.",
                self.remote_win_edit,
                self,
            )
        )
        self.remote_lin_edit = LineEdit(self)
        self.remote_lin_edit.setMinimumWidth(260)
        self.add_widget(
            SettingsCard(
                "Carpeta raíz en Linux",
                "Donde se crea <ID> en las Raspberry Pi (propuesta: /srv/laboratorio).",
                self.remote_lin_edit,
                self,
            )
        )

    def _build_services(self) -> None:
        self.add_widget(SubtitleLabel("Servicios (administración remota)", self))
        self.practice_lin_edit = LineEdit(self)
        self.practice_lin_edit.setMinimumWidth(260)
        self.practice_lin_edit.setPlaceholderText("nombre1, nombre2")
        self.add_widget(
            SettingsCard(
                "Servicios de práctica en Linux",
                "Únicos servicios que se pueden iniciar, detener o reiniciar (separados por comas). "
                "El docente confirma el nombre. SSH, WinRM, SMB y los servicios del sistema están siempre protegidos.",
                self.practice_lin_edit,
                self,
            )
        )
        self.practice_win_edit = LineEdit(self)
        self.practice_win_edit.setMinimumWidth(260)
        self.practice_win_edit.setPlaceholderText("Nombre1, Nombre2")
        self.add_widget(
            SettingsCard(
                "Servicios de práctica en Windows",
                "Nombre real del servicio (el que muestra Get-Service), separados por comas.",
                self.practice_win_edit,
                self,
            )
        )
        self.sudo_switch = SwitchButton(self)
        self.add_widget(
            SettingsCard(
                "Usar sudo sin contraseña en Linux",
                "Antepone «sudo -n» a las órdenes de servicio. Solo funciona si el docente lo permitió; "
                "nunca se envía ninguna contraseña. Si está apagado y faltan permisos, se avisa.",
                self.sudo_switch,
                self,
            )
        )

    def _clean_services(self, edit: LineEdit, windows: bool, current: str) -> str:
        """Deja solo nombres válidos y no protegidos; avisa de los que se descartan."""
        from komodo.core.models import OSKind
        from komodo.services.service_policy import parse_authorized

        kind = OSKind.WINDOWS if windows else OSKind.LINUX
        typed = [t.strip() for t in edit.text().split(",") if t.strip()]
        kept = parse_authorized(edit.text(), kind)
        dropped = [t for t in typed if t.casefold() not in {k.casefold() for k in kept}]
        cleaned = ", ".join(kept)
        if dropped:
            from komodo.ui.components.toast import show_toast

            show_toast(
                self.window(), "warning", "Servicios descartados",
                "No se admiten (inválidos, repetidos o protegidos): " + ", ".join(dropped), "",
            )
        if edit.text() != cleaned:
            edit.setText(cleaned)
        return cleaned if cleaned or not typed else current

    def _on_theme_changed(self, index: int) -> None:
        modes = ["auto", "light", "dark"]
        if 0 <= index < len(modes):
            self.theme_changed_requested.emit(modes[index])

    # ------------------------------------------------------------------ persistencia

    def bind(self, controller) -> None:
        """Carga los ajustes actuales en los controles y guarda cada cambio al instante."""
        self._ctl = controller
        s = controller.settings
        self._loading = True
        self.theme_combo.setCurrentIndex({"auto": 0, "light": 1, "dark": 2}.get(s.theme_mode, 0))
        self.reduce_anim_switch.setChecked(s.reduce_animations)
        self.probe_interval_spin.setValue(s.net_probe_interval_s)
        self.resource_interval_spin.setValue(s.resource_interval_s)
        self.connect_timeout_spin.setValue(s.connect_timeout_s)
        self.cmd_timeout_spin.setValue(s.command_timeout_s)
        self.local_base_edit.setText(s.local_base_folder)
        self.remote_win_edit.setText(s.remote_base_windows)
        self.remote_lin_edit.setText(s.remote_base_linux)
        self.practice_lin_edit.setText(s.practice_services_linux)
        self.practice_win_edit.setText(s.practice_services_windows)
        self.sudo_switch.setChecked(s.services_use_sudo)
        self._loading = False
        self.theme_changed_requested.emit(s.theme_mode)
        for w in (self.probe_interval_spin, self.resource_interval_spin, self.connect_timeout_spin, self.cmd_timeout_spin):
            w.valueChanged.connect(self._save)
        self.reduce_anim_switch.checkedChanged.connect(self._save)
        self.theme_combo.currentIndexChanged.connect(self._save)
        self.local_base_edit.editingFinished.connect(self._save)
        self.remote_win_edit.editingFinished.connect(self._save)
        self.remote_lin_edit.editingFinished.connect(self._save)
        self.practice_lin_edit.editingFinished.connect(self._save)
        self.practice_win_edit.editingFinished.connect(self._save)
        self.sudo_switch.checkedChanged.connect(self._save)

    def _checked_remote(self, edit: LineEdit, windows: bool, current: str) -> str:
        """Devuelve la ruta válida; si no lo es, avisa y restaura la anterior."""
        from komodo.core.validators import validate_remote_base

        text = edit.text().strip()
        ok, msg = validate_remote_base(text, windows)
        if ok:
            return text
        edit.setText(current)
        from komodo.ui.components.toast import show_toast

        show_toast(self.window(), "warning", "Ruta no válida", msg, "")
        return current

    def _save(self, *_args) -> None:
        if getattr(self, "_loading", False) or not hasattr(self, "_ctl"):
            return
        from dataclasses import replace

        base = self.local_base_edit.text().strip() or self._ctl.settings.local_base_folder
        cur = self._ctl.settings
        remote_win = self._checked_remote(self.remote_win_edit, True, cur.remote_base_windows)
        remote_lin = self._checked_remote(self.remote_lin_edit, False, cur.remote_base_linux)
        practice_lin = self._clean_services(self.practice_lin_edit, False, cur.practice_services_linux)
        practice_win = self._clean_services(self.practice_win_edit, True, cur.practice_services_windows)
        self._ctl.apply_settings(
            replace(
                self._ctl.settings,
                theme_mode=["auto", "light", "dark"][max(0, self.theme_combo.currentIndex())],
                reduce_animations=self.reduce_anim_switch.isChecked(),
                net_probe_interval_s=self.probe_interval_spin.value(),
                resource_interval_s=self.resource_interval_spin.value(),
                connect_timeout_s=self.connect_timeout_spin.value(),
                command_timeout_s=self.cmd_timeout_spin.value(),
                local_base_folder=base,
                remote_base_windows=remote_win,
                remote_base_linux=remote_lin,
                practice_services_linux=practice_lin,
                practice_services_windows=practice_win,
                services_use_sudo=self.sudo_switch.isChecked(),
            )
        )
