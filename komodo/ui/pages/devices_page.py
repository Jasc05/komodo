"""Página: Equipos y conexiones (Acciones 3, 4, 5, 6 y 7)."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, PrimaryPushButton, PushButton, SubtitleLabel

from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.components.device_row import DeviceRow
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.folder_card import FolderCard
from komodo.ui.components.identity_card import IdentityCard
from komodo.ui.pages.base_page import BasePage
from komodo.ui.theme import tokens


class DevicesPage(BasePage):
    """Identidad, inventario, sesiones autenticadas y carpetas de evaluación."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Equipos y conexiones",
            subtitle="Identidad del estudiante, inventario, sesiones autenticadas (SSH / PSRP-WinRM) y carpetas de evaluación",
            object_name="devicesPage",
            parent=parent,
        )
        self._ctl = AppController.instance()
        self._state = self._ctl.state
        self._row_ids: list[str] = []

        # Acción 6
        self.add_widget(self._title("Estudiante", "Se asocia a cada operación y a tu carpeta en los equipos"))
        self.identity_card = IdentityCard(self._ctl, self._edit_identity, self.content_widget)
        self.add_widget(self.identity_card)

        # Acciones 3, 4 y 5
        self.add_widget(self._title("Equipos del laboratorio", "Registrar, conectar y desconectar"))
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.add_btn = PrimaryPushButton(FluentIcon.ADD, "Registrar equipo", self)
        self.refresh_btn = PushButton(FluentIcon.SYNC, "Actualizar estado", self)
        self.all_btn = PushButton(FluentIcon.CONNECT, "Conectar a todos", self)
        self.none_btn = PushButton(FluentIcon.CANCEL, "Desconectar todos", self)
        for b in (self.add_btn, self.refresh_btn, self.all_btn, self.none_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        bar_holder = QWidget(self.content_widget)
        bar_holder.setLayout(bar)
        self.add_widget(bar_holder)
        self.add_btn.clicked.connect(lambda: self._ui(lambda u: u.prompt_device(None)))
        self.refresh_btn.clicked.connect(lambda: self._ctl.refresh_network(manual=True))
        self.all_btn.clicked.connect(self._connect_all)
        self.none_btn.clicked.connect(self._ctl.disconnect_all)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(10)
        rows_holder = QWidget(self.content_widget)
        rows_holder.setLayout(self.rows_box)
        self.add_widget(rows_holder)
        self.empty = EmptyState(
            "Todavía no hay equipos", "Registra el primero con «Registrar equipo».", parent=self.content_widget
        )
        self.add_widget(self.empty)

        # Acción 7
        self.add_widget(self._title("Preparación de carpetas", "Estructura física del estudiante en cada equipo"))
        self.folder_card = FolderCard(self._ctl, self.content_widget)
        self.add_widget(self.folder_card)

        self._state.devicesChanged.connect(self._rebuild_rows)
        self._state.identityChanged.connect(self._update_toolbar)
        self._state.sessionChanged.connect(self._update_toolbar)
        self._rebuild_rows()
        self._update_toolbar()

    def _title(self, title: str, hint: str) -> QWidget:
        box = QWidget(self.content_widget)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(SubtitleLabel(title, box))
        cap = CaptionLabel(hint, box)
        cap.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        lay.addWidget(cap)
        return box

    def _ui(self, fn) -> None:
        ui = UiActions.instance()
        if ui:
            fn(ui)

    def _edit_identity(self) -> None:
        self._ui(lambda u: u.prompt_identity())

    def _connect_all(self) -> None:
        if not self._ctl.has_identity():
            self._ctl.identityRequired.emit()
            return
        self._ui(lambda u: u.prompt_connect_all())

    @Slot()
    def _update_toolbar(self) -> None:
        has_id = self._ctl.has_identity()
        self.all_btn.setEnabled(has_id)
        self.all_btn.setToolTip("" if has_id else "Identifícate primero.")
        self.none_btn.setEnabled(any(self._state.is_authenticated(d.id) for d in self._state.devices))

    @Slot()
    def _rebuild_rows(self) -> None:
        ids = [d.id for d in self._state.devices]
        self.empty.setVisible(not ids)
        if ids == self._row_ids:
            return
        self._row_ids = ids
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        rows = []
        for did in ids:
            row = DeviceRow(did, self._ctl, self)
            row.selected.connect(self._state.set_active_device)
            row.connectRequested.connect(lambda d: self._ui(lambda u: u.prompt_connect(d)))
            row.disconnectRequested.connect(lambda d: self._ui(lambda u: u.confirm_disconnect(d)))
            row.editRequested.connect(self._edit_device)
            row.deleteRequested.connect(lambda d: self._ui(lambda u: u.prompt_delete_device(d)))
            self.rows_box.addWidget(row)
            rows.append(row)
        self.animate_sections(rows)

    def _edit_device(self, device_id: str) -> None:
        dev = self._state.get_device(device_id)
        if dev is not None:
            self._ui(lambda u: u.prompt_device(dev))
