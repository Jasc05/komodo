"""Acción 31: recuperar un archivo desde la ruta que reveló el docente (solo BOSGAME, lectura).

La ruta se escribe tal cual la entregó el docente (con espacios si los tiene). Se lista la carpeta en modo solo
lectura y se descarga una copia a «Recuperados» de esta computadora; el original en BOSGAME no se toca.
"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Slot
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    LineEdit,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    TableView,
)

from komodo.adapters.base import EntryKind, FileEntry, FolderListing
from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.core.results import OperationResult, Status
from komodo.services.file_models import Collision, FileOutcome, TransferResult
from komodo.services.reveal_service import is_reveal_device, resolve_origin
from komodo.services.transfer_metrics import format_bytes
from komodo.ui.components.file_dialogs import CollisionDialog
from komodo.ui.components.result_box import ResultBox
from komodo.ui.components.transfer_card import TransferCard
from komodo.ui.theme import tokens

COLUMNS = ["Nombre", "Tipo", "Tamaño", "Modificado"]
KIND_TEXT = {EntryKind.FILE: "Archivo", EntryKind.FOLDER: "Carpeta", EntryKind.SYMLINK: "Enlace (no se descarga)",
             EntryKind.OTHER: "Otro (no se descarga)"}


class EntriesModel(QAbstractTableModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: list[FileEntry] = []

    def set_entries(self, entries: list[FileEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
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
        entry = self.entry(index.row())
        if entry is None or role != Qt.ItemDataRole.DisplayRole:
            return None
        return [entry.name, KIND_TEXT.get(entry.kind, "Otro"),
                format_bytes(entry.size_b) if entry.kind == EntryKind.FILE else "—", entry.modified or "—"][index.column()]


class RevealPanel(QWidget):
    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        self._folder = ""             # carpeta ya listada (normalizada)
        self._pending_name = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.intro = CaptionLabel(
            "Escribe la ruta que reveló el docente, por ejemplo D:\\Entrega Final, \\\\192.168.10.223\\EvaluacionSemestral\\Turno o EvaluacionSemestral\\Turno. Solo lectura: se lista y se copia "
            "un archivo a «Recuperados»; el original en BOSGAME no se modifica ni se borra.", self)
        self.intro.setWordWrap(True)
        root.addWidget(self.intro)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.path_edit = LineEdit(self)
        self.path_edit.setPlaceholderText("Ruta completa en BOSGAME, p. ej. D:\\Carpeta o EvaluacionSemestral\\Turno")
        self.path_edit.setClearButtonEnabled(True)
        self.list_btn = PrimaryPushButton(FluentIcon.FOLDER, "Listar carpeta", self)
        self.get_btn = PushButton(FluentIcon.DOWNLOAD, "Descargar seleccionado", self)
        row.addWidget(self.path_edit, 1)
        row.addWidget(self.list_btn)
        row.addWidget(self.get_btn)
        root.addLayout(row)
        self.hint = CaptionLabel("", self)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        self.model = EntriesModel(self)
        self.table = TableView(self)
        self.table.setModel(self.model)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(TableView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(200)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 170), (2, 100), (3, 150)):
            self.table.setColumnWidth(col, width)
        root.addWidget(self.table)
        self.transfer = TransferCard(self)
        root.addWidget(self.transfer)
        self.result = ResultBox(self)
        root.addWidget(self.result)

        self.list_btn.clicked.connect(self._on_list)
        self.get_btn.clicked.connect(self._on_get)
        self.path_edit.textChanged.connect(lambda _t: self.update_buttons())
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.update_buttons())
        self.transfer.cancelRequested.connect(self._on_cancel)
        self._state.activeDeviceChanged.connect(lambda _id: self.update_buttons())
        self._state.sessionChanged.connect(lambda _id: self.update_buttons())
        self._ctl.metricBusyChanged.connect(lambda *_: self.update_buttons())
        self._ctl.revealListed.connect(self._on_listed)
        self._ctl.fileOpFinished.connect(self._on_finished)
        self._ctl.transferStarted.connect(self._on_transfer_started)
        self.update_style()
        self.update_buttons()

    # ------------------------------------------------------------------ contexto

    def _device(self) -> Device | None:
        return next((d for d in self._state.devices if is_reveal_device(d)), None)

    def _is_reveal_id(self, device_id: str) -> bool:
        dev = self._device()
        return dev is not None and dev.id == device_id

    def _selected(self) -> FileEntry | None:
        rows = self.table.selectionModel().selectedRows()
        return self.model.entry(rows[0].row()) if rows else None

    def _blocked(self) -> str:
        dev = self._device()
        if dev is None:
            return "BOSGAME no está en el inventario."
        if self._state.identity is None:
            return "Identifícate primero."
        if not self._state.is_authenticated(dev.id):
            return f"Conecta {dev.name} (Windows) para recuperar desde una ruta revelada."
        if self._ctl.is_files_busy(dev.id):
            return "Hay una operación de archivos en curso en este equipo."
        return ""

    @Slot()
    def update_buttons(self) -> None:
        reason = self._blocked()
        ready = reason == ""
        entry = self._selected()
        is_file = entry is not None and entry.kind == EntryKind.FILE and bool(self._folder)
        self.list_btn.setEnabled(ready and bool(self.path_edit.text().strip()))
        self.get_btn.setEnabled(ready and is_file)
        self.get_btn.setToolTip("" if is_file else "Lista la carpeta y selecciona un archivo (no una carpeta ni un enlace).")
        self.hint.setText(reason or (f"Carpeta listada: {self._folder}" if self._folder else
                                     "Escribe la ruta y pulsa «Listar carpeta»."))

    # ------------------------------------------------------------------ acciones

    def _on_list(self) -> None:
        dev = self._device()
        if dev is None:
            return
        ok, msg, normalized, _local = resolve_origin(dev, self.path_edit.text())
        if not ok:
            self.result.show_result("La ruta no es válida", msg, "error")
            return
        self.result.clear()
        self.model.set_entries([])
        self._folder = ""
        self._ctl.list_reveal(dev.id, normalized)

    @Slot(str, object)
    def _on_listed(self, device_id: str, res: OperationResult) -> None:
        listing = res.result if isinstance(res.result, FolderListing) else None
        if listing is None or listing.blocked or res.status == Status.ERROR:
            why = (listing.blocked if listing is not None and listing.blocked else
                   (res.error.user_message if res.error else "No se pudo listar la carpeta."))
            step = res.error.next_step if res.error else ""
            self.result.show_result("No se pudo listar la carpeta", f"{why}\n{step}".strip(), "error")
        else:
            self._folder = listing.path
            self.model.set_entries(listing.entries)
            note = " La lista se recortó: hay más elementos." if listing.truncated else ""
            self.result.show_result("Carpeta listada",
                                    f"{listing.path}: {len(listing.entries)} elemento(s).{note}", "success")
        self.update_buttons()

    def _on_get(self) -> None:
        dev, entry = self._device(), self._selected()
        if dev is None or entry is None or entry.kind != EntryKind.FILE or not self._folder:
            return
        box = MessageBox(
            "¿Descargar este archivo?",
            f"Origen: {dev.name}:{self._folder}\\{entry.name} ({format_bytes(entry.size_b)})\n"
            "Destino: «Recuperados» de esta computadora.\n\nSolo lectura: el original se conserva. Se compara "
            "SHA-256 del equipo con el del archivo recibido.", self.window())
        box.yesButton.setText("Descargar")
        box.cancelButton.setText("Cancelar")
        if not box.exec():
            return
        self._start(dev, entry.name, Collision.ASK)

    def _start(self, dev: Device, name: str, collision: Collision) -> None:
        self.result.clear()
        self._pending_name = name
        self._ctl.recover_revealed(dev.id, self._folder, name, collision)

    def _on_cancel(self) -> None:
        dev = self._device()
        if dev is not None:
            self._ctl.cancel_files(dev.id)
            self.transfer.cancel_btn.setEnabled(False)

    @Slot(str, object)
    def _on_transfer_started(self, device_id: str, monitor: object) -> None:
        if self._is_reveal_id(device_id) and self._ctl.is_metric_busy(31, device_id):
            self.transfer.attach(monitor, "receive")  # type: ignore[arg-type]

    @Slot(int, str, object)
    def _on_finished(self, action_id: int, device_id: str, res: OperationResult) -> None:
        if action_id != 31 or not self._is_reveal_id(device_id):
            return
        out = res.result
        self.transfer.finish(out if isinstance(out, TransferResult) else None)
        if isinstance(out, TransferResult) and out.outcome == FileOutcome.NEEDS_DECISION:
            self.transfer.hide()
            dev = self._device()
            existing = getattr(out, "existing", None)
            dialog = CollisionDialog(existing.name if existing is not None else self._pending_name, existing,
                                     out.size_b, getattr(out, "suggested_name", ""), self.window())
            if dev is not None and dialog.exec() and dialog.choice is not None:
                self._start(dev, self._pending_name, dialog.choice)
            else:
                self.result.show_result("Operación cancelada", "El nombre ya existía y no se cambió nada.", "warning")
        elif isinstance(out, TransferResult) and res.error is None:
            lines = [f"«{out.final_name}» recuperado: {format_bytes(out.size_b)} → {out.destination}",
                     "Las sumas SHA-256 del origen y del destino coinciden." if out.verified
                     else "No se pudo verificar la integridad.",
                     "Original en BOSGAME conservado: " + ("sí." if out.original_kept else "no se pudo comprobar.")]
            self.result.show_result("Recuperación verificada" if out.verified else "Recuperación con advertencias",
                                    "\n".join(lines), "success" if out.verified else "warning")
        elif res.error is not None:
            lines = [res.error.user_message, res.error.next_step, *res.notes]
            self.result.show_result("Operación cancelada" if res.status == Status.CANCELLED else "No se pudo recuperar",
                                    "\n".join(x for x in lines if x), "warning" if res.status == Status.CANCELLED else "error")
        self.update_buttons()

    def update_style(self) -> None:
        for label in (self.intro, self.hint):
            label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
