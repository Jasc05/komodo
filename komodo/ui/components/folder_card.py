"""Preparación de la carpeta del estudiante (Acción 7)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    IndeterminateProgressRing,
    PrimaryPushButton,
    StrongBodyLabel,
    SubtitleLabel,
)

from komodo.core.controller import AppController
from komodo.core.results import OperationResult, Status
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens

MONO = "font-family: 'Cascadia Mono','JetBrains Mono','DejaVu Sans Mono',monospace;"


def _clear(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.deleteLater()


class FolderCard(CardWidget):
    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        self._checks: dict[str, CheckBox] = {}
        self._known_auth: set[str] = set()
        self._running = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        root.addWidget(SubtitleLabel("Carpeta del estudiante", self))
        hint = CaptionLabel(
            "Crea Archivos, Respaldos, Evidencias, Informes y Temporales, más identificacion.txt y "
            "actividad.csv. Lo que ya existe se conserva.",
            self,
        )
        hint.setWordWrap(True)
        hint.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        root.addWidget(hint)

        self.paths_label = CaptionLabel("", self)
        self.paths_label.setWordWrap(True)
        self.paths_label.setStyleSheet(MONO)
        root.addWidget(self.paths_label)

        root.addWidget(StrongBodyLabel("Equipos destino", self))
        self.checks_box = QVBoxLayout()
        self.checks_box.setSpacing(4)
        root.addLayout(self.checks_box)
        self.local_check = CheckBox("Esta computadora (carpeta Recuperados)", self)
        self.local_check.setChecked(True)
        root.addWidget(self.local_check)

        row = QHBoxLayout()
        self.prepare_btn = PrimaryPushButton("Preparar carpeta", self)
        self.prepare_btn.clicked.connect(self._on_prepare)
        self.ring = IndeterminateProgressRing(self, start=False)
        self.ring.setFixedSize(24, 24)
        self.ring.hide()
        row.addWidget(self.prepare_btn)
        row.addWidget(self.ring)
        row.addStretch(1)
        root.addLayout(row)

        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(10)
        root.addLayout(self.results_box)

        self._state.devicesChanged.connect(self._rebuild_checks)
        self._state.sessionChanged.connect(self._on_session)
        self._state.identityChanged.connect(self._refresh)
        self._ctl.settingsChanged.connect(self._refresh)
        self._ctl.folderPrepResult.connect(self._on_result)
        self._ctl.folderPrepFinished.connect(self._on_finished)
        self._rebuild_checks()

    # ------------------------------------------------------------------ lista de destinos

    @Slot()
    def _rebuild_checks(self) -> None:
        _clear(self.checks_box)
        self._checks = {}
        for dev in self._state.devices:
            cb = CheckBox(dev.name, self)
            self._checks[dev.id] = cb
            self.checks_box.addWidget(cb)
        self._refresh()

    @Slot(str)
    def _on_session(self, device_id: str) -> None:
        cb = self._checks.get(device_id)
        if cb is not None:
            authenticated = self._state.is_authenticated(device_id)
            if authenticated and device_id not in self._known_auth:
                cb.setChecked(True)  # por defecto, los equipos recién conectados
            if authenticated:
                self._known_auth.add(device_id)
            else:
                self._known_auth.discard(device_id)
        self._refresh()

    @Slot()
    def _refresh(self) -> None:
        ident = self._state.identity
        sid = ident.student_id if ident else "<ID>"
        cfg = self._ctl.settings
        local = Path.home() / cfg.local_base_folder / sid / "Recuperados"
        self.paths_label.setText(
            f"Windows: {cfg.remote_base_windows.rstrip(chr(92))}\\{sid}\n"
            f"Linux:   {cfg.remote_base_linux.rstrip('/')}/{sid}\nLocal:   {local}"
        )
        for dev in self._state.devices:
            cb = self._checks.get(dev.id)
            if cb is None:
                continue
            ok = self._state.is_authenticated(dev.id)
            cb.setEnabled(ok and not self._running)
            if not ok:
                cb.setChecked(False)
                cb.setText(f"{dev.name} — sin sesión")
                cb.setToolTip("Conecta este equipo para poder preparar su carpeta.")
            else:
                cb.setText(dev.name)
                cb.setToolTip("")
        self.prepare_btn.setEnabled(ident is not None and not self._running)
        self.prepare_btn.setToolTip("" if ident else "Identifícate primero.")

    # ------------------------------------------------------------------ ejecución

    def _on_prepare(self) -> None:
        ids = [did for did, cb in self._checks.items() if cb.isChecked() and cb.isEnabled()]
        include_local = self.local_check.isChecked()
        if not ids and not include_local:
            self._ctl.notify.emit("info", "Nada que preparar", "Selecciona al menos un destino.", "")
            return
        _clear(self.results_box)
        self._running = True
        self.ring.show()
        self.ring.start()
        self._refresh()
        self._ctl.prepare_folders(ids, include_local)

    @Slot(str, object)
    def _on_result(self, key: str, res: OperationResult) -> None:
        card = CardWidget(self)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(StrongBodyLabel("Esta computadora" if key == "local" else res.target, card))
        head.addStretch(1)
        verified = res.verified and res.status == Status.OK
        if res.status == Status.ERROR:
            head.addWidget(StatusPill("Error", "error", card))
        elif verified:
            head.addWidget(StatusPill(f"Verificada · {res.elapsed_ms} ms", "success", card))
        else:
            head.addWidget(StatusPill("Ejecutada, sin verificar", "warning", card))
        lay.addLayout(head)

        if res.status == Status.ERROR and res.error is not None:
            msg = CaptionLabel(f"{res.error.user_message} {res.error.next_step}", card)
            msg.setWordWrap(True)
            lay.addWidget(msg)
        elif key == "local" and isinstance(res.result, dict):
            lay.addWidget(self._line(f"Creada o ya existente: {res.result.get('path', '')}", card))
        else:
            items = getattr(res.result, "items", []) or []
            for it in items:
                name = str(it.get("path", "")).replace("\\", "/").rstrip("/").split("/")[-1]
                kind = "carpeta" if it.get("type") == "dir" else "archivo"
                if not it.get("verified", False):
                    state = "No verificada"
                elif it.get("existed"):
                    state = "Ya existía" if it.get("type") == "dir" else "Ya existía (se añadió bloque)" if name == "identificacion.txt" else "Ya existía"
                else:
                    state = "Creada"
                lay.addWidget(self._line(f"{state} · {kind} {name}", card))
        self.results_box.addWidget(card)

    def _line(self, text: str, parent: QWidget) -> BodyLabel:
        lbl = BodyLabel(text, parent)
        lbl.setStyleSheet(f"{MONO} font-size: 12px;")
        lbl.setWordWrap(True)
        return lbl

    @Slot()
    def _on_finished(self) -> None:
        self._running = False
        self.ring.stop()
        self.ring.hide()
        self._refresh()
        self._ctl.notify.emit("success", "Preparación terminada", "Revisa el resultado de cada destino.", "")


