"""Piezas compartidas por las acciones 14 y 15: selector de destino e historial de pruebas."""

from __future__ import annotations

import ipaddress
import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QTableWidgetItem, QWidget
from qfluentwidgets import CaptionLabel, ComboBox, LineEdit, TableWidget

from komodo.core.models import Device
from komodo.core.state import AppState
from komodo.core.validators import validate_ip_or_host

OTHER = "__other__"


def is_public_ip_literal(host: str) -> bool:
    """True si `host` es una IP escrita a mano y es pública (fuera del laboratorio)."""
    try:
        return ipaddress.ip_address(host.strip()).is_global
    except ValueError:
        return False


class DestinationPicker(QWidget):
    """Elige un equipo registrado o escribe otra dirección (IP o nombre)."""

    changed = Signal()

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.combo = ComboBox(self)
        self.combo.setMinimumWidth(230)
        self.edit = LineEdit(self)
        self.edit.setPlaceholderText("IP o nombre, p. ej. 192.168.1.10")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumWidth(200)
        lay.addWidget(self.combo)
        lay.addWidget(self.edit, 1)
        self._keys: list[str] = []
        self.combo.currentIndexChanged.connect(self._on_combo)
        self.edit.textChanged.connect(lambda _t: self.changed.emit())
        state.devicesChanged.connect(self.reload)
        self.reload()

    def reload(self) -> None:
        """Rellena la lista con los equipos que tienen IP, conservando la selección."""
        previous = self.current_key()
        self.combo.blockSignals(True)
        self.combo.clear()
        self._keys = []
        for dev in self._state.devices:
            if dev.ip.strip():
                self.combo.addItem(f"{dev.name} · {dev.ip}")
                self._keys.append(dev.id)
        self.combo.addItem("Otra dirección…")
        self._keys.append(OTHER)
        index = self._keys.index(previous) if previous in self._keys else 0
        self.combo.setCurrentIndex(index)
        self.combo.blockSignals(False)
        self._on_combo(index)

    def current_key(self) -> str | None:
        index = self.combo.currentIndex()
        return self._keys[index] if 0 <= index < len(self._keys) else None

    def _on_combo(self, _index: int) -> None:
        self.edit.setVisible(self.current_key() == OTHER)
        self.changed.emit()

    def host(self) -> str:
        key = self.current_key()
        if key == OTHER:
            return self.edit.text().strip()
        dev = self._state.get_device(key) if key else None
        return dev.ip.strip() if isinstance(dev, Device) else ""

    def validation_error(self) -> str:
        """Texto de error si el destino no es válido; cadena vacía si lo es."""
        host = self.host()
        if not host:
            return "Escribe la dirección de destino." if self.current_key() == OTHER else "El equipo no tiene IP registrada."
        ok, msg = validate_ip_or_host(host)
        return "" if ok else msg


class HistoryTable(TableWidget):
    """Pruebas de esta ejecución (más reciente primero). Se vacía al cerrar la aplicación."""

    def __init__(
        self, headers: list[str], widths: dict[int, int], stretch_col: int, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
        self.setBorderVisible(True)
        self.setBorderRadius(8)
        self.setMinimumHeight(170)
        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(stretch_col, QHeaderView.ResizeMode.Stretch)  # la columna larga se adapta
        for col, width in widths.items():
            self.setColumnWidth(col, width)

    def set_rows(self, rows: list[list[str]]) -> None:
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                self.setItem(r, c, QTableWidgetItem(text))


def clock(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def history_caption(parent: QWidget) -> CaptionLabel:
    label = CaptionLabel("Historial de esta ejecución (no se guarda al cerrar la aplicación).", parent)
    return label
