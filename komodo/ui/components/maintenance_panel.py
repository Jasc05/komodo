"""Acciones 27 y 28: analizar la carpeta Temporales (solo lectura) y limpiar solo lo que el estudiante marque."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Slot
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    TableView,
)

from komodo.adapters.base import EntryKind
from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.core.results import OperationResult, Status
from komodo.services.file_models import CleanupResult, TempAnalysis, TempItem
from komodo.services.transfer_metrics import format_bytes
from komodo.ui.components.result_box import ResultBox
from komodo.ui.theme import tokens

COLUMNS = ["", "Elemento (dentro de Temporales)", "Tipo", "Tamaño", "Modificado", "Estado"]
KIND_TEXT = {EntryKind.FILE: "Archivo", EntryKind.FOLDER: "Carpeta", EntryKind.SYMLINK: "Enlace", EntryKind.OTHER: "Otro"}


class TempModel(QAbstractTableModel):
    """Elementos del análisis con casilla; solo los borrables se pueden marcar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[TempItem] = []
        self._checked: set[str] = set()

    def set_items(self, items: list[TempItem]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self._checked = set()
        self.endResetModel()

    def item(self, row: int) -> TempItem | None:
        return self._items[row] if 0 <= row < len(self._items) else None

    def selected(self) -> list[TempItem]:
        return [i for i in self._items if i.path in self._checked and i.deletable]

    def set_all(self, checked: bool) -> None:
        self.beginResetModel()
        self._checked = {i.path for i in self._items if i.deletable} if checked else set()
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        item = self.item(index.row())
        if index.column() == 0 and item is not None and item.deletable:
            base |= Qt.ItemFlag.ItemIsUserCheckable
        return base

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        item = self.item(index.row())
        if item is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and col == 0 and item.deletable:
            return Qt.CheckState.Checked if item.path in self._checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 1:
                return item.path
            if col == 2:
                return KIND_TEXT.get(item.kind, "Otro")
            if col == 3:
                return format_bytes(item.size_b) if item.kind == EntryKind.FILE else "—"
            if col == 4:
                return item.modified or "—"
            if col == 5:
                return "✔ Se puede borrar" if item.deletable else f"■ No se borra: {item.reason}"
        if role == Qt.ItemDataRole.TextAlignmentRole and col == 3:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def setData(self, index: QModelIndex, value, role: int = Qt.ItemDataRole.EditRole) -> bool:  # noqa: N802
        item = self.item(index.row())
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0 or item is None or not item.deletable:
            return False
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self._checked.add(item.path)
        else:
            self._checked.discard(item.path)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        return True


def summarize_cleanup(out: CleanupResult) -> tuple[str, str, str]:
    lines = [f"Se pidieron {out.requested} elemento(s): {len(out.deleted)} borrado(s), {len(out.failed)} con error, "
             f"{len(out.skipped)} omitido(s) porque ya no coincidían con el análisis."]
    lines.append(f"Espacio medido en Temporales: {format_bytes(out.bytes_before)} → {format_bytes(out.bytes_after)} "
                 f"(liberado: {format_bytes(out.freed_bytes)}).")
    for failure in out.failed[:6]:
        lines.append(f"✖ {failure.path}: {failure.reason}")
    for failure in out.skipped[:6]:
        lines.append(f"▲ {failure.path}: {failure.reason}")
    if out.all_ok:
        return "Limpieza verificada", "\n".join(lines), "success"
    return ("Limpieza parcial" if out.deleted else "No se borró nada"), "\n".join(lines), \
        "warning" if out.deleted else "error"


class MaintenancePanel(QWidget):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        self._on_connect = on_connect
        self._analysis: TempAnalysis | None = None
        self._analysis_device = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.analyze_btn = PrimaryPushButton(FluentIcon.SEARCH, "Analizar Temporales", self)
        self.all_btn = PushButton("Marcar todo lo borrable", self)
        self.none_btn = PushButton("Quitar marcas", self)
        self.clean_btn = PushButton(FluentIcon.DELETE, "Limpiar lo marcado", self)
        for w in (self.analyze_btn, self.all_btn, self.none_btn):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.clean_btn)
        root.addLayout(row)
        self.hint = CaptionLabel("", self)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        self.model = TempModel(self)
        self.table = TableView(self)
        self.table.setModel(self.model)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(260)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 36), (2, 80), (3, 90), (4, 140), (5, 260)):
            self.table.setColumnWidth(col, width)
        root.addWidget(self.table)
        self.summary = CaptionLabel("", self)
        root.addWidget(self.summary)
        self.result = ResultBox(self)
        root.addWidget(self.result)

        self.analyze_btn.clicked.connect(self._on_analyze)
        self.all_btn.clicked.connect(lambda: self._mark(True))
        self.none_btn.clicked.connect(lambda: self._mark(False))
        self.clean_btn.clicked.connect(self._on_clean)
        self.model.dataChanged.connect(lambda *_: self.update_buttons())
        self._state.activeDeviceChanged.connect(lambda _id: self.update_buttons())
        self._state.sessionChanged.connect(lambda _id: self.update_buttons())
        self._ctl.fileOpFinished.connect(self._on_finished)
        self._ctl.metricBusyChanged.connect(lambda *_: self.update_buttons())
        self.update_style()
        self.update_buttons()

    # ------------------------------------------------------------------ contexto

    def _device(self) -> Device | None:
        return self._state.active_device

    def _blocked(self) -> str:
        dev = self._device()
        if dev is None:
            return "Elige un equipo en «Equipos y conexiones»."
        if self._state.identity is None:
            return "Identifícate primero."
        if not self._state.is_authenticated(dev.id):
            return f"Conecta {dev.name} para analizar su carpeta Temporales."
        if self._ctl.is_files_busy(dev.id):
            return "Hay una operación de archivos en curso en este equipo."
        return ""

    @Slot()
    def update_buttons(self) -> None:
        reason = self._blocked()
        dev = self._device()
        ready = reason == ""
        fresh = self._analysis is not None and dev is not None and self._analysis_device == dev.id
        marked = len(self.model.selected()) if fresh else 0
        self.analyze_btn.setEnabled(ready)
        self.all_btn.setEnabled(ready and fresh)
        self.none_btn.setEnabled(ready and fresh and marked > 0)
        self.clean_btn.setEnabled(ready and fresh and marked > 0)
        self.clean_btn.setText(f"Limpiar lo marcado ({marked})" if marked else "Limpiar lo marcado")
        why = reason or ("Primero analiza Temporales y marca lo que quieras borrar." if marked == 0 else "")
        self.analyze_btn.setToolTip(reason)
        self.clean_btn.setToolTip(why if not self.clean_btn.isEnabled() else "")
        self.hint.setText(reason or "Analizar solo lee: no cambia nada. Se borra únicamente lo que marques y confirmes.")

    def _mark(self, checked: bool) -> None:
        self.model.set_all(checked)
        self.update_buttons()

    # ------------------------------------------------------------------ acciones

    def _on_analyze(self) -> None:
        dev = self._device()
        if dev is None:
            return
        self.result.clear()
        self._ctl.analyze_temp(dev.id)

    def _on_clean(self) -> None:
        dev, items = self._device(), self.model.selected()
        if dev is None or not items:
            return
        size = sum(i.size_b for i in items if i.kind == EntryKind.FILE)
        shown = "\n".join(f"  • {i.path}" for i in items[:8]) + (f"\n  … y {len(items) - 8} más" if len(items) > 8 else "")
        box = MessageBox(
            "¿Borrar los elementos marcados?",
            f"Equipo: {dev.name} · carpeta Temporales\n{len(items)} elemento(s), {format_bytes(size)}:\n{shown}\n\n"
            "Antes de borrar se vuelve a comprobar cada ruta. Se borran archivos y carpetas vacías, nunca enlaces "
            "ni nada fuera de Temporales. Esta acción no se puede deshacer.", self.window())
        box.yesButton.setText("Borrar")
        box.cancelButton.setText("Cancelar")
        if box.exec():
            self.result.clear()
            self._ctl.cleanup_temp(dev.id, items)

    @Slot(int, str, object)
    def _on_finished(self, action_id: int, device_id: str, res: OperationResult) -> None:
        if action_id == 27:
            out = res.result
            if isinstance(out, TempAnalysis) and res.status != Status.ERROR:
                self._analysis, self._analysis_device = out, device_id
                self.model.set_items(out.items)
                self.table.resizeRowsToContents()
                note = " · lista recortada" if out.truncated else ""
                self.summary.setText(f"{len(out.files)} archivo(s), {len(out.folders)} carpeta(s), "
                                     f"{format_bytes(out.total_bytes)} · leído a las {out.collected_at or '—'}{note}")
                if not out.items:
                    self.result.show_result("Temporales está vacía", "No hay nada que limpiar.", "info")
            elif res.error is not None:
                self.result.show_result("No se pudo analizar", f"{res.error.user_message}\n{res.error.next_step}", "error")
        elif action_id == 28:
            out = res.result
            if isinstance(out, CleanupResult):
                self.result.show_result(*summarize_cleanup(out))
            elif res.error is not None:
                self.result.show_result("No se pudo limpiar", f"{res.error.user_message}\n{res.error.next_step}", "error")
            dev = self._state.get_device(device_id)
            if dev is not None and res.status != Status.CANCELLED:
                self._ctl.analyze_temp(device_id)       # la tabla vuelve a reflejar lo que de verdad quedó
        self.update_buttons()

    def update_style(self) -> None:
        for label in (self.hint, self.summary):
            label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
