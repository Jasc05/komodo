"""Acción 12: lista de procesos con PID, nombre y consumo de recursos disponible."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import QHeaderView, QWidget
from qfluentwidgets import CaptionLabel, SearchLineEdit, TableView

from komodo.adapters.base import ProcessInfo, ProcessSnapshot
from komodo.core.controller import AppController
from komodo.core.models import Device, OSKind
from komodo.ui.components.formatting import exact_bytes, fmt_bytes
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.theme import tokens

COLUMNS = ["PID", "Proceso", "CPU %", "Memoria", "Hilos", "CPU acumulada"]
SORT_ROLE = Qt.ItemDataRole.UserRole


class ProcessModel(QAbstractTableModel):
    """Modelo de solo lectura: la tabla no crea un widget por fila (cientos de procesos)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[ProcessInfo] = []
        self._memory_label = "Memoria"

    def set_items(self, items: list[ProcessInfo], memory_label: str) -> None:
        self.beginResetModel()
        self._items = list(items)
        self._memory_label = memory_label
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._memory_label if section == 3 else COLUMNS[section]
        return None

    @staticmethod
    def _values(p: ProcessInfo, col: int):
        """(texto mostrado, valor para ordenar, ayuda) de una celda."""
        if col == 0:
            return str(p.pid), p.pid, ""
        if col == 1:
            return p.name, p.name.lower(), ""
        if col == 2:
            if p.cpu_percent is None:
                return "—", -1.0, "No disponible: el proceso apareció durante la medición."
            return f"{p.cpu_percent:.1f}", p.cpu_percent, ""
        if col == 3:
            if p.memory_b is None:
                return "—", -1, "No disponible"
            return fmt_bytes(p.memory_b), p.memory_b, exact_bytes(p.memory_b)
        if col == 4:
            return ("—", -1, "No disponible") if p.threads is None else (str(p.threads), p.threads, "")
        if p.cpu_time_s is None:
            return "—", -1.0, "No disponible"
        return f"{p.cpu_time_s:,.1f} s".replace(",", " "), p.cpu_time_s, "CPU total consumida desde que inició el proceso."

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        text, key, tip = self._values(self._items[index.row()], index.column())
        if role == Qt.ItemDataRole.DisplayRole:
            return text
        if role == SORT_ROLE:
            return key
        if role == Qt.ItemDataRole.ToolTipRole:
            return tip or None
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() != 1:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class ProcessFilter(QSortFilterProxyModel):
    """Filtra por nombre o por PID y ordena con el valor numérico real (no con el texto)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""
        self.setSortRole(SORT_ROLE)

    def set_text(self, text: str) -> None:
        # Qt 6.10+ sustituye invalidateFilter() por begin/endFilterChange (el antiguo da aviso)
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self._text = text.strip().lower()
            self.endFilterChange()
        else:
            self._text = text.strip().lower()
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        if not self._text:
            return True
        model = self.sourceModel()
        name = str(model.index(row, 1, parent).data(SORT_ROLE))
        pid = str(model.index(row, 0, parent).data(Qt.ItemDataRole.DisplayRole))
        return self._text in name or pid.startswith(self._text)


class ProcessPanel(MetricPanel):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 12, on_connect, "Conecta {name} para listar sus procesos.", parent)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("Filtrar por nombre o PID")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(260)
        self.toolbar.addWidget(self.search)
        self.toolbar.addStretch(1)
        self.count_label = CaptionLabel("", self)
        self.toolbar.addWidget(self.count_label)

        self.model = ProcessModel(self)
        self.proxy = ProcessFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = TableView(self.body)
        self.table.setModel(self.proxy)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(340)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)  # el nombre ocupa el espacio libre
        for col, width in ((0, 80), (2, 90), (3, 150), (4, 80), (5, 140)):
            self.table.setColumnWidth(col, width)
        self.body_layout.addWidget(self.table)
        self.notes_label = CaptionLabel("", self.body)
        self.notes_label.setWordWrap(True)
        self.body_layout.addWidget(self.notes_label)
        self._sorted_once = False
        self.search.textChanged.connect(self._on_filter)
        self.refresh()

    def run_query(self, device_id: str) -> None:
        self._ctl.query_processes(device_id)

    def _on_filter(self, text: str) -> None:
        self.proxy.set_text(text)
        self._update_count()

    def _update_count(self) -> None:
        total, shown = self.model.rowCount(), self.proxy.rowCount()
        self.count_label.setText(f"{shown} de {total} procesos" if shown != total else f"{total} procesos")

    def render(self, device: Device, data: ProcessSnapshot) -> None:
        label = "Memoria (RSS)" if device.os_kind == OSKind.LINUX else "Memoria (conj. trabajo)"
        self.model.set_items(data.items, label)
        if not self._sorted_once:
            self.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
            self._sorted_once = True
        self._update_count()
        notes = list(data.notes)
        if data.window_s and data.logical_cores:
            notes.insert(0, f"CPU % relativo al total del equipo ({data.logical_cores} núcleos lógicos), medido en {data.window_s:g} s.")
        self.notes_label.setText(" ".join(notes))

    def interpretation(self, device: Device) -> str:
        data = self._state.get_metric(12, device.id)
        source = f"Fuente: {data.source}. " if data is not None and data.source else ""
        if device.os_kind == OSKind.WINDOWS:
            how = "Cómo contrastarlo: `Get-Process | Sort CPU -Desc | Select -First 10` o el Administrador de tareas. Para la prueba, abre `notepad` y búscalo por nombre."
        else:
            how = "Cómo contrastarlo: `ps aux --sort=-%cpu | head` o `top`. Para la prueba, ejecuta `sleep 600 &` y búscalo por nombre o PID (`echo $!`)."
        return source + how

    def update_style(self) -> None:
        super().update_style()
        self.count_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.notes_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
