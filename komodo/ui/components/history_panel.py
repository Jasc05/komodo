"""Acción 29: visor del historial (esta computadora o el `actividad.csv` de un equipo) con filtros y sincronización."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer, Slot
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CheckBox,
    ComboBox,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    TableView,
)

from komodo.core.lab_controller import LOCAL_KEY, LabController
from komodo.core.results import OperationResult, Status
from komodo.services.evidence_log import ACTION_NAMES
from komodo.services.history_service import RESULT_KINDS, HistoryFilter, HistoryRecord, SyncResult
from komodo.ui.theme import tokens

COLUMNS = ["Fecha y hora", "Equipo", "Acción", "Resultado", "En el equipo", "Origen → destino", "Error"]
RESULT_GLYPH = {"verificada": "✔", "ejecutada (sin verificar)": "▲", "ejecutada": "▲", "advertencia": "▲",
                "error": "✖", "cancelada": "■", "no ejecutada": "✖"}
SYNC_TEXT = {"pendiente": "▲ pendiente", "en el equipo": "✔ anotada", "solo local": "— solo local", "": "—"}
LOCAL_LABEL = "Esta computadora"


class HistoryModel(QAbstractTableModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[HistoryRecord] = []

    def set_rows(self, rows: list[HistoryRecord]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row: int) -> HistoryRecord | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        rec = self.row_at(index.row())
        if rec is None or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        col = index.column()
        if col == 0:
            return rec.timestamp[:19].replace("T", " ")
        if col == 1:
            return rec.device
        if col == 2:
            return rec.action
        if col == 3:
            return f"{RESULT_GLYPH.get(rec.result, '')} {rec.result}".strip()
        if col == 4:
            return SYNC_TEXT.get(rec.sync, rec.sync) if rec.origin == "local" else "✔ leída del equipo"
        if col == 5:
            return f"{rec.source} → {rec.destination}" if rec.destination else rec.source
        return rec.error


class HistoryPanel(QWidget):
    def __init__(self, controller: LabController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lab = controller
        self._app = controller.app
        self._state = controller.app.state
        self._source_ids: list[str] = [LOCAL_KEY]

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(CaptionLabel("Ver historial de", self))
        self.source_combo = ComboBox(self)
        self.source_combo.setMinimumWidth(190)
        self.refresh_btn = PrimaryPushButton(FluentIcon.SYNC, "Actualizar", self)
        self.sync_btn = PushButton(FluentIcon.SEND, "Sincronizar pendientes", self)
        row1.addWidget(self.source_combo)
        row1.addStretch(1)
        row1.addWidget(self.sync_btn)
        row1.addWidget(self.refresh_btn)
        root.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.text_edit = LineEdit(self)
        self.text_edit.setPlaceholderText("Buscar texto (acción, archivo, error…)")
        self.text_edit.setClearButtonEnabled(True)
        self.result_combo = ComboBox(self)
        self.result_combo.addItem("Todos los resultados")
        for kind in RESULT_KINDS:
            self.result_combo.addItem(kind)
        self.action_combo = ComboBox(self)
        self.action_combo.addItem("Todas las acciones")
        for number, name in ACTION_NAMES.items():
            self.action_combo.addItem(f"{number}. {name}")
        self.from_edit = LineEdit(self)
        self.from_edit.setPlaceholderText("Desde AAAA-MM-DD")
        self.from_edit.setFixedWidth(175)
        self.to_edit = LineEdit(self)
        self.to_edit.setPlaceholderText("Hasta AAAA-MM-DD")
        self.to_edit.setFixedWidth(175)
        self.pending_check = CheckBox("Solo pendientes", self)
        row2.addWidget(self.text_edit, 1)
        row2.addWidget(self.result_combo)
        row2.addWidget(self.action_combo)
        row2.addWidget(self.from_edit)
        row2.addWidget(self.to_edit)
        row2.addWidget(self.pending_check)
        root.addLayout(row2)

        self.model = HistoryModel(self)
        self.table = TableView(self)
        self.table.setModel(self.model)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(320)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 150), (1, 90), (2, 200), (3, 190), (4, 120), (6, 220)):
            self.table.setColumnWidth(col, width)
        root.addWidget(self.table)
        self.summary = CaptionLabel("", self)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(self.refresh)
        for combo in (self.result_combo, self.action_combo):
            combo.currentIndexChanged.connect(lambda _i: self._debounce.start())
        for edit in (self.text_edit, self.from_edit, self.to_edit):
            edit.textChanged.connect(lambda _t: self._debounce.start())
        self.pending_check.stateChanged.connect(lambda _s: self._debounce.start())
        self.source_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        self.refresh_btn.clicked.connect(self.refresh)
        self.sync_btn.clicked.connect(self._on_sync)
        self._lab.historyRead.connect(self._on_read)
        self._app.historySynced.connect(self._on_synced)
        self._state.sessionChanged.connect(lambda _id: self._rebuild_sources())
        self._state.devicesChanged.connect(self._rebuild_sources)
        self._app.activityLogged.connect(self._on_activity)
        self.update_style()
        self._rebuild_sources()

    # ------------------------------------------------------------------ origen y filtros

    def _rebuild_sources(self) -> None:
        current = self.current_source()
        ids = [LOCAL_KEY] + [d.id for d in self._state.devices if self._state.is_authenticated(d.id)]
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem(LOCAL_LABEL)
        for dev_id in ids[1:]:
            dev = self._state.get_device(dev_id)
            self.source_combo.addItem(f"En {dev.name if dev else dev_id}")
        self._source_ids = ids
        self.source_combo.setCurrentIndex(ids.index(current) if current in ids else 0)
        self.source_combo.blockSignals(False)
        self.update_buttons()

    def current_source(self) -> str:
        idx = self.source_combo.currentIndex() if hasattr(self, "source_combo") else 0
        return self._source_ids[idx] if 0 <= idx < len(self._source_ids) else LOCAL_KEY

    def current_filter(self) -> HistoryFilter:
        ident = self._state.identity
        action = self.action_combo.currentIndex()
        result = self.result_combo.currentIndex()
        return HistoryFilter(
            text=self.text_edit.text(),
            student=ident.student_id if ident is not None else "",
            action_id=action if action > 0 else None,
            result=RESULT_KINDS[result - 1] if result > 0 else "",
            date_from=self.from_edit.text().strip(),
            date_to=self.to_edit.text().strip(),
            only_pending=self.pending_check.isChecked(),
        )

    def update_buttons(self) -> None:
        pending = self._lab.pending_history()
        self.sync_btn.setEnabled(pending > 0 and any(self._state.is_authenticated(d.id) for d in self._state.devices))
        self.sync_btn.setText(f"Sincronizar pendientes ({pending})" if pending else "Sincronizar pendientes")
        self.sync_btn.setToolTip("" if self.sync_btn.isEnabled() else
                                 ("No hay operaciones pendientes." if not pending else "Conecta un equipo para sincronizar."))

    # ------------------------------------------------------------------ lectura

    @Slot()
    def refresh(self) -> None:
        self.update_buttons()
        flt = self.current_filter()
        if flt.date_from and not _is_date(flt.date_from) or flt.date_to and not _is_date(flt.date_to):
            self.summary.setText("▲ Las fechas deben escribirse AAAA-MM-DD, por ejemplo 2026-12-03.")
            return
        self._lab.read_history(self.current_source(), flt)

    @Slot(str, object)
    def _on_read(self, source: str, res: OperationResult) -> None:
        if source != self.current_source():
            return
        if res.status == Status.ERROR or not isinstance(res.result, list):
            self.model.set_rows([])
            why = res.error.user_message if res.error else "No se pudo leer el historial."
            step = res.error.next_step if res.error else ""
            self.summary.setText(f"✖ {why} {step}".strip())
            return
        rows: list[HistoryRecord] = res.result
        self.model.set_rows(rows)
        where = "esta computadora" if source == LOCAL_KEY else "el equipo"
        pending = sum(1 for r in rows if r.sync == "pendiente")
        extra = f" · {pending} pendiente(s) de anotar en el equipo" if pending else ""
        self.summary.setText(f"{len(rows)} operación(es) leídas de {where}{extra}. "
                             "«Ejecutada» no es «verificada»: solo la segunda comprobó el resultado.")
        self.update_buttons()

    @Slot()
    def _on_sync(self) -> None:
        self._lab.sync_pending()

    @Slot(str, object)
    def _on_synced(self, device_id: str, res: OperationResult) -> None:
        out = res.result
        if isinstance(out, SyncResult):
            if out.appended:
                self.summary.setText(f"✔ {len(out.appended)} operación(es) anotadas en {out.device} y comprobadas.")
            elif res.error is not None:
                self.summary.setText(f"▲ {out.device}: {res.error.user_message} Quedan {out.remaining} pendiente(s).")
        self.update_buttons()
        self._debounce.start()

    @Slot()
    def _on_activity(self) -> None:
        if self.current_source() == LOCAL_KEY and self.isVisible():
            self._debounce.start()

    def update_style(self) -> None:
        self.summary.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)


def _is_date(text: str) -> bool:
    import re
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text))
