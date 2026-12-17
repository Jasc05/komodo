"""Coordinador de diálogos y avisos de la interfaz (vive en la ventana principal)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget
from qfluentwidgets import MessageBox

from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.ui.components.toast import show_toast
from komodo.ui.dialogs.credentials_dialog import CredentialsDialog
from komodo.ui.dialogs.device_dialog import DeviceDialog
from komodo.ui.dialogs.host_key_dialog import HostKeyDialog
from komodo.ui.dialogs.identity_dialog import IdentityDialog


class UiActions(QObject):
    """Abre los diálogos y reacciona a las señales del controlador. Singleton de la ventana."""

    _instance: UiActions | None = None

    @classmethod
    def instance(cls) -> UiActions | None:
        return cls._instance

    def __init__(self, window: QWidget, controller: AppController) -> None:
        super().__init__(window)
        UiActions._instance = self
        self._window = window
        self._ctl = controller
        self._identity_open = False
        self._routes: dict[str, QWidget] = {}
        # Los avisos modales se atienden de uno en uno (p. ej. 4 huellas al «Conectar a todos»)
        self._queue: list[Callable[[], None]] = []
        self._modal_open = False

        controller.notify.connect(self._on_notify)
        controller.hostKeyRequested.connect(self._on_host_key)
        controller.credentialsRejected.connect(self._on_credentials_rejected)
        controller.destinationMismatch.connect(self._on_destination_mismatch)
        controller.identityRequired.connect(self.prompt_identity)

    def register_route(self, name: str, page: QWidget) -> None:
        self._routes[name] = page

    def navigate(self, name: str) -> None:
        page = self._routes.get(name)
        if page is not None:
            self._window.switchTo(page)

    # ------------------------------------------------------------------ avisos

    def _on_notify(self, level: str, title: str, message: str, detail: str) -> None:
        show_toast(self._window, level, title, message, detail)

    # ------------------------------------------------------------------ diálogos

    def prompt_identity(self) -> None:
        if self._identity_open:
            return
        self._identity_open = True
        try:
            ident = self._ctl.state.identity
            s = self._ctl.settings
            dlg = IdentityDialog(
                self._window,
                self._ctl,
                name=ident.full_name if ident else s.last_student_name,
                group=ident.group if ident else s.last_student_group,
                student_id=ident.student_id if ident else s.last_student_id,
            )
            if dlg.exec():
                show_toast(
                    self._window, "success", "Identidad registrada",
                    "Ya puedes conectar equipos y operar.", "",
                )
        finally:
            self._identity_open = False

    def prompt_connect(self, device_id: str, error: str = "") -> None:
        dev = self._ctl.state.get_device(device_id)
        if dev is None:
            return
        dlg = CredentialsDialog(self._window, dev, dev.suggested_user, error)
        if dlg.exec():
            pwd = dlg.take_password()
            self._ctl.connect_device(dev, dlg.username, pwd)
            del pwd
        else:
            dlg.take_password()

    def prompt_connect_all(self) -> None:
        pending = [
            d for d in self._ctl.state.devices
            if not self._ctl.state.is_authenticated(d.id) and not self._ctl.is_busy(d.id)
        ]
        if not pending:
            show_toast(self._window, "info", "Sin equipos pendientes", "Todos los equipos ya tienen sesión.", "")
            return
        # Solo se conectan juntos los equipos que comparten cuenta: en el laboratorio BOSGAME-SRV (Windows) usa otro
        # usuario y otra contraseña que las raspberry, de modo que se hace por separado.
        first = pending[0]
        pending = [d for d in pending if (d.os_kind, d.suggested_user) == (first.os_kind, first.suggested_user)]
        dlg = CredentialsDialog(self._window, None, first.suggested_user, "", all_devices=len(pending))
        if dlg.exec():
            pwd = dlg.take_password()
            self._ctl.connect_all(dlg.username, pwd, [d.id for d in pending])
            del pwd
        else:
            dlg.take_password()

    def prompt_device(self, device: Device | None = None) -> None:
        DeviceDialog(self._window, self._ctl, device).exec()

    def prompt_delete_device(self, device_id: str) -> None:
        dev = self._ctl.state.get_device(device_id)
        if dev is None or dev.is_seed:
            return
        box = MessageBox("Eliminar equipo", f"¿Eliminar «{dev.name}» del inventario? Si tiene sesión, se cerrará.", self._window)
        box.yesButton.setText("Eliminar")
        box.cancelButton.setText("Cancelar")
        if box.exec():
            self._ctl.delete_device(device_id)

    def confirm_disconnect(self, device_id: str) -> None:
        dev = self._ctl.state.get_device(device_id)
        if dev is None:
            return
        if self._ctl.is_busy(device_id):
            box = MessageBox(
                "Operación en curso",
                f"Hay una operación en curso con {dev.name}. Si desconectas ahora se cancelará. ¿Continuar?",
                self._window,
            )
            box.yesButton.setText("Desconectar")
            box.cancelButton.setText("Esperar")
            if not box.exec():
                return
        self._ctl.disconnect_device(device_id)

    # ------------------------------------------------------------------ reacciones

    def _enqueue(self, fn: Callable[[], None]) -> None:
        self._queue.append(fn)
        QTimer.singleShot(0, self._drain)

    def _drain(self) -> None:
        if self._modal_open or not self._queue:
            return
        self._modal_open = True
        try:
            self._queue.pop(0)()
        finally:
            self._modal_open = False
        if self._queue:
            QTimer.singleShot(0, self._drain)

    def _on_host_key(self, device_id: str, res: object) -> None:
        self._enqueue(lambda: self._show_host_key(device_id, res))

    def _show_host_key(self, device_id: str, res: object) -> None:
        dev = self._ctl.state.get_device(device_id)
        if dev is None:
            self._ctl.resolve_host_key(device_id, False)
            return
        fingerprint = (getattr(res, "result", None) or {}).get("fingerprint", "—")
        dlg = HostKeyDialog(self._window, dev.name, f"{dev.ip}:{dev.port}", fingerprint)
        self._ctl.resolve_host_key(device_id, bool(dlg.exec()))

    def _on_credentials_rejected(self, device_id: str, message: str) -> None:
        self._enqueue(lambda: self.prompt_connect(device_id, message))

    def _on_destination_mismatch(self, device_id: str, message: str) -> None:
        self._enqueue(lambda: self._ask_destination(device_id, message))

    def _ask_destination(self, device_id: str, message: str) -> None:
        dev = self._ctl.state.get_device(device_id)
        name = dev.name if dev else device_id
        box = MessageBox(
            "¿Es el destino correcto?",
            f"{message}\n\nLa sesión con {name} quedó marcada como «destino sin confirmar».",
            self._window,
        )
        box.yesButton.setText("Mantener conexión")
        box.cancelButton.setText("Desconectar")
        if not box.exec():
            self._ctl.disconnect_device(device_id)
