"""Selector de segundos basado en un desplegable (más fiable y táctil que un SpinBox)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ComboBox


class SecondsPicker(ComboBox):
    """Lista de valores predefinidos en segundos con la misma API básica que un SpinBox."""

    valueChanged = Signal(int)

    def __init__(self, options: list[int], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._options = sorted(set(options))
        self.setFixedWidth(130)
        self._fill()
        self.currentIndexChanged.connect(self._on_index)

    def _fill(self) -> None:
        self.blockSignals(True)
        self.clear()
        for v in self._options:
            self.addItem(f"{v} s", userData=v)
        self.blockSignals(False)

    def setValue(self, value: int) -> None:
        """Selecciona el valor; si no es una opción predefinida se añade (p. ej. ajustes antiguos)."""
        if value not in self._options:
            self._options = sorted({*self._options, int(value)})
            self._fill()
        self.blockSignals(True)
        self.setCurrentIndex(self._options.index(int(value)))
        self.blockSignals(False)

    def value(self) -> int:
        idx = self.currentIndex()
        return self._options[idx] if 0 <= idx < len(self._options) else self._options[0]

    def _on_index(self, _index: int) -> None:
        self.valueChanged.emit(self.value())
