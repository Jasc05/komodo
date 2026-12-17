"""Acción 20: explorar la carpeta del estudiante (nombres, tipos y tamaños) sin salir de ella."""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    BreadcrumbBar,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    TableView,
)

from komodo.adapters.base import EntryKind, FileEntry, FolderListing
from komodo.core.controller import AppController
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.formatting import exact_bytes, fmt_bytes
from komodo.ui.components.skeleton import SkeletonList
from komodo.ui.components.state_maps import relative_time
from komodo.ui.theme import tokens

COLUMNS = ["Nombre", "Tipo", "Tamaño", "Modificado"]
KIND_TEXT = {
    EntryKind.FOLDER: "Carpeta",
    EntryKind.FILE: "Archivo",
    EntryKind.SYMLINK: "Enlace simbólico",
    EntryKind.OTHER: "Otro",
}
KIND_ORDER = {EntryKind.FOLDER: 0, EntryKind.SYMLINK: 1, EntryKind.FILE: 2, EntryKind.OTHER: 3}
LOCAL = "local"


class FileModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[FileEntry] = []

    def set_entries(self, entries: list[FileEntry]) -> None:
        self.beginResetModel()
        self._entries = sorted(entries, key=lambda e: (KIND_ORDER[e.kind], e.name.casefold()))
        self.endResetModel()

    def entry(self, row: int) -> FileEntry | None:
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        e, col = self._entries[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return ("▸ " if e.kind in (EntryKind.FOLDER, EntryKind.SYMLINK) else "") + e.name
            if col == 1:
                return KIND_TEXT[e.kind]
            if col == 2:
                return fmt_bytes(e.size_b) if e.size_b is not None else "—"
            return e.modified or "—"
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 0 and e.kind == EntryKind.SYMLINK:
                return f"Enlace simbólico → {e.link_target or '?'} (se resuelve antes de entrar)"
            if col == 2 and e.size_b is not None:
                return exact_bytes(e.size_b)
        if role == Qt.ItemDataRole.TextAlignmentRole and col == 2:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class FileExplorerPanel(QWidget):
    # La vista cambió (listado, equipo, sesión o selección): las acciones 21 a 25 ajustan sus botones
    contextChanged = Signal()

    def __init__(self, controller: AppController, on_connect: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.location = ComboBox(self)
        self.location.setMinimumWidth(250)
        self.location.addItems(["Equipo activo", "Esta computadora"])
        self.up_btn = PushButton(FluentIcon.UP, "Subir", self)
        self.query_btn = PrimaryPushButton(FluentIcon.SYNC, "Consultar", self)
        bar.addWidget(self.location)
        bar.addWidget(self.up_btn)
        bar.addWidget(self.query_btn)
        bar.addStretch(1)
        root.addLayout(bar)

        self.crumbs = BreadcrumbBar(self)
        root.addWidget(self.crumbs)
        self.error_label = CaptionLabel("", self)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        self.stack = QStackedWidget(self)
        self.model = FileModel(self)
        self.table = TableView(self.stack)
        self.table.setModel(self.model)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(320)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 150), (2, 110), (3, 150)):
            self.table.setColumnWidth(col, width)
        self.empty = EmptyState("Sin sesión", "", "Ir a conectar", self.stack)
        self.empty.actionClicked.connect(on_connect)
        self.skeleton = SkeletonList(5, self.stack)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.skeleton)
        root.addWidget(self.stack)

        self.footer = CaptionLabel("", self)
        self.footer.setWordWrap(True)
        self.note = CaptionLabel(
            "Solo se lista dentro de tu carpeta asignada. La ruta real se resuelve en el equipo (incluidos los "
            "enlaces): si queda fuera de tu espacio, no se muestra. Doble clic en una carpeta para entrar.",
            self,
        )
        self.note.setWordWrap(True)
        root.addWidget(self.footer)
        root.addWidget(self.note)

        self._rel: list[str] = []
        self.query_btn.clicked.connect(lambda: self._navigate(self._current_rel()))
        self.up_btn.clicked.connect(lambda: self._navigate(self._current_rel()[:-1]))
        self.table.doubleClicked.connect(self._on_open)
        self.table.selectionModel().selectionChanged.connect(lambda *_a: self.contextChanged.emit())
        self.crumbs.currentItemChanged.connect(self._on_crumb)
        self.location.currentIndexChanged.connect(lambda _i: self.refresh())

        self._state.metricChanged.connect(self._on_metric)
        self._state.activeDeviceChanged.connect(lambda _d: self.refresh())
        self._state.sessionChanged.connect(lambda _d: self.refresh())
        self._state.identityChanged.connect(self.refresh)
        self._state.devicesChanged.connect(self.refresh)
        self._ctl.metricBusyChanged.connect(self._on_busy)
        self._ctl.secondTick.connect(self._update_footer)
        self.update_style()
        self.refresh()

    # ------------------------------------------------------------------ objetivo y datos

    def _key(self) -> str | None:
        return LOCAL if self.location.currentIndex() == 1 else self._state.active_device_id

    def _listing(self) -> FolderListing | None:
        key, ident = self._key(), self._state.identity
        if key is None or ident is None:
            return None
        data = self._state.get_metric(20, key)
        if not isinstance(data, FolderListing):
            return None
        # Un listado de otra identidad no debe mostrarse como vigente
        return data if re.split(r"[\\/]", data.root.rstrip("\\/"))[-1] == ident.student_id else None

    def _current_rel(self) -> list[str]:
        listing = self._listing()
        return list(listing.relative) if listing else []

    def _navigate(self, rel: list[str]) -> None:
        key = self._key()
        if key is not None:
            self._ctl.list_folder(key, rel)

    def _on_open(self, index: QModelIndex) -> None:
        entry = self.model.entry(index.row())
        if entry is not None and entry.kind in (EntryKind.FOLDER, EntryKind.SYMLINK):
            self._navigate([*self._current_rel(), entry.name])

    def _on_crumb(self, route_key: str) -> None:
        if route_key.isdigit():
            self._navigate(self._current_rel()[: int(route_key)])

    @Slot(int, str)
    def _on_metric(self, action_id: int, key: str) -> None:
        if action_id == 20 and key == self._key():
            self.refresh()

    @Slot(int, str, bool)
    def _on_busy(self, action_id: int, key: str, _busy: bool) -> None:
        if action_id == 20 and key == self._key():
            self.refresh()

    # ------------------------------------------------------------------ vista

    def _set_empty(self, title: str, text: str, button: bool) -> None:
        self.empty.set_texts(title, text)
        if self.empty.button is not None:
            self.empty.button.setVisible(button)  # «Ir a conectar» solo cuando falta sesión o identidad
        self.stack.setCurrentIndex(1)
        self.footer.setText("")
        self.up_btn.setEnabled(False)

    # ------------------------------------------------------------------ contexto para las acciones 21 a 25

    def device_id(self) -> str | None:
        """Equipo remoto que se está explorando (None si se explora esta computadora o no hay equipo)."""
        key = self._key()
        return None if key in (None, LOCAL) else key

    def current_relative(self) -> list[str]:
        return self._current_rel()

    def has_listing(self) -> bool:
        return self._listing() is not None

    def selected_entry(self) -> FileEntry | None:
        rows = self.table.selectionModel().selectedRows()
        return self.model.entry(rows[0].row()) if rows else None

    @Slot()
    def refresh(self) -> None:
        self._refresh_view()
        self.contextChanged.emit()

    def _refresh_view(self) -> None:
        dev = self._state.active_device
        self.location.setItemText(0, f"Equipo activo: {dev.name}" if dev else "Equipo activo: —")
        key = self._key()
        ident = self._state.identity
        local = key == LOCAL
        busy = bool(key and self._ctl.is_metric_busy(20, key))
        authenticated = local or bool(dev and self._state.is_authenticated(dev.id))
        self.query_btn.setEnabled(bool(ident and key and authenticated and not busy))
        self.error_label.hide()

        if ident is None:
            self._set_empty("Sin identificar", "Identifícate para explorar tu carpeta de estudiante.", True)
            return
        if key is None:
            self._set_empty("Sin equipos", "Registra un equipo en Equipos y conexiones.", False)
            return
        if not authenticated:
            self._set_empty("Sin sesión", f"Conecta {dev.name if dev else 'el equipo'} para explorar su carpeta.", True)
            return
        listing = self._listing()
        if listing is None:
            if busy:
                self.stack.setCurrentIndex(2)
                self.footer.setText("")
            else:
                self._set_empty("Aún sin explorar", "Pulsa «Consultar» para listar tu carpeta de estudiante.", False)
            self._set_crumbs([])
            self.up_btn.setEnabled(False)
            return

        self.model.set_entries(listing.entries)
        self.stack.setCurrentIndex(0)
        self._set_crumbs(listing.relative)
        self.up_btn.setEnabled(bool(listing.relative) and not busy)
        error = self._state.get_metric_error(20, key)
        if error:
            self.error_label.setText(f"No se pudo abrir la carpeta pedida: {error}")
            self.error_label.show()
        self._update_footer()

    def _set_crumbs(self, rel: list[str]) -> None:
        ident = self._state.identity
        self.crumbs.blockSignals(True)
        self.crumbs.clear()
        self.crumbs.addItem("0", ident.student_id if ident else "—")
        for i, part in enumerate(rel, start=1):
            self.crumbs.addItem(str(i), part)
        self.crumbs.blockSignals(False)

    @Slot()
    def _update_footer(self) -> None:
        key = self._key()
        listing = self._listing()
        if key is None or listing is None or self.stack.currentIndex() != 0:
            return
        meta = self._state.get_metric_meta(20, key)
        when = ""
        if meta is not None:
            clock = time.strftime("%H:%M:%S", time.localtime(meta[0]))
            when = f" · consultado a las {clock} ({relative_time(time.time() - meta[0])}, {meta[1]} ms)"
        count = len(listing.entries)
        extra = " · listado incompleto (límite de salida)" if listing.truncated else ""
        self.footer.setText(
            f"{count} elemento{'s' if count != 1 else ''} · ruta real: {listing.path}{when}{extra}"
        )

    def update_style(self) -> None:
        sec = (tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.footer.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.note.setTextColor(*sec)
        self.error_label.setTextColor(tokens.LIGHT_PALETTE.error, tokens.DARK_PALETTE.error)
