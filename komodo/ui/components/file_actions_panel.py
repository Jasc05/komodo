"""Acciones 21 a 25: crear subcarpeta, enviar, descargar, copiar y respaldar archivos del estudiante.

Trabaja sobre lo que muestra el explorador (acción 20): el equipo remoto activo, la carpeta actual y el
archivo seleccionado. Todo lo que pide un cambio muestra primero qué se hará y dónde; nada se simula:
el resultado que se enseña es el que el servicio comprobó en el equipo (listado, sumas SHA-256).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    MessageBox,
    ProgressBar,
    PushButton,
    StrongBodyLabel,
)

from komodo.adapters.base import EntryKind
from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.core.results import OperationResult, Status
from komodo.services.backup_service import BACKUP_FOLDER, MANIFEST_NAME
from komodo.services.file_models import (
    BackupResult,
    Collision,
    CopyResult,
    FileOutcome,
    FolderCreation,
    RestoreResult,
    TransferResult,
)
from komodo.services.remote_files import copy_name
from komodo.services.transfer_metrics import format_bytes
from komodo.ui.components.file_dialogs import CollisionDialog, NameDialog
from komodo.ui.components.file_explorer_panel import FileExplorerPanel
from komodo.ui.components.transfer_card import TransferCard
from komodo.ui.theme import tokens

LOCAL_FOLDER = "Recuperados"


def summarize(action_id: int, res: OperationResult) -> tuple[str, str, str]:
    """(título, texto, variante) del resultado, solo con lo que el servicio comprobó."""
    out = res.result
    lines: list[str] = []
    if res.error is not None and res.status != Status.OK:
        title = "Operación cancelada" if res.status == Status.CANCELLED else "No se pudo completar"
        lines.append(res.error.user_message)
        if res.error.next_step:
            lines.append(res.error.next_step)
        lines.extend(res.notes)
        return title, "\n".join(lines), "error" if res.status != Status.CANCELLED else "warning"
    if isinstance(out, FolderCreation):
        if out.existed:
            return "La carpeta ya existía", f"«{out.name}» ya estaba en {out.path}. No se modificó nada.", "warning"
        return ("Carpeta creada y confirmada",
                f"«{out.name}» → {out.path}\nSe volvió a listar el equipo y la carpeta aparece.", "success")
    if isinstance(out, TransferResult):
        if out.outcome == FileOutcome.NEEDS_DECISION:
            return "Falta decidir", "El nombre ya existe en el destino. No se transfirió nada.", "warning"
        verb = "enviado" if out.direction == "send" else "descargado"
        lines.append(f"«{out.final_name}» {verb}: {format_bytes(out.size_b)} → {out.destination}")
        lines.append("Las sumas SHA-256 del origen y del destino coinciden." if out.verified
                     else "No se pudo verificar la integridad.")
        if out.overwritten:
            lines.append("Se reemplazó el archivo existente.")
        if out.renamed:
            lines.append("Se conservaron ambos: el nuevo lleva otro nombre.")
        if out.direction == "send" or out.remote_logged:
            lines.append("Anotado en actividad.csv del equipo." if out.remote_logged
                         else "No se pudo anotar en actividad.csv del equipo.")
        return "Transferencia verificada", "\n".join(lines), "success"
    if isinstance(out, CopyResult):
        if out.outcome == FileOutcome.NEEDS_DECISION:
            return "Falta decidir", "El nombre ya existe en el destino. No se copió nada.", "warning"
        lines.append(f"«{out.final_name}» creada a partir de «{out.source}» ({format_bytes(out.size_b)}).")
        lines.append("Original conservado: sí. Las sumas SHA-256 del original y de la copia coinciden.")
        return "Copia creada y verificada", "\n".join(lines), "success"
    if isinstance(out, BackupResult):
        lines.append(f"«{out.backup_name}»: {len(out.items)} archivo(s), {format_bytes(out.total_bytes)}.")
        lines.append(f"Ruta: {BACKUP_FOLDER}/{out.backup_name} · manifiesto: {MANIFEST_NAME}"
                     f" ({'escrito' if out.manifest_written else 'NO se pudo escribir'}).")
        lines.append("Todas las sumas SHA-256 del respaldo coinciden con el origen." if out.verified
                     else "No se pudo confirmar todo el respaldo.")
        if out.skipped:
            lines.append(f"Omitidos ({len(out.skipped)}): " + "; ".join(out.skipped[:5])
                         + ("…" if len(out.skipped) > 5 else ""))
        lines.extend(out.notes)
        return ("Respaldo creado y verificado" if out.verified else "Respaldo con advertencias"), \
            "\n".join(lines), "success" if out.verified else "warning"
    if isinstance(out, RestoreResult):
        lines.append(f"«{out.backup_name}» restaurado en {out.restore_rel}: {len(out.items)} archivo(s), "
                     f"{format_bytes(out.total_bytes)}.")
        ok = len(out.items) - len(out.mismatches)
        lines.append(f"Integridad: {ok} de {len(out.items)} archivo(s) coinciden con el respaldo y con el manifiesto.")
        if out.mismatches:
            lines.append("NO coinciden: " + "; ".join(i.path for i in out.mismatches[:5]))
        if out.missing:
            lines.append(f"Faltan en el respaldo ({len(out.missing)}): " + "; ".join(out.missing[:5]))
        if out.changed_originals:
            lines.append(f"{len(out.changed_originals)} original(es) cambiaron o ya no existen desde el respaldo; "
                         "no se tocaron.")
        else:
            lines.append("Los originales siguen igual que en el respaldo.")
        lines.append("Se conservaron el respaldo y los originales. COMPARACION.csv "
                     + ("escrito en la carpeta restaurada." if out.comparison_written else "NO se pudo escribir."))
        lines.extend(out.notes)
        return ("Restauración verificada" if out.verified else "Restauración con advertencias"), \
            "\n".join(lines), "success" if out.verified else "warning"
    return "Operación terminada", "\n".join(res.notes), "success"


class FileActionsPanel(QWidget):
    def __init__(self, controller: AppController, explorer: FileExplorerPanel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        self._explorer = explorer
        self._relaunch: dict[str, object] | None = None   # operación pendiente de decisión por nombre repetido

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.new_btn = PushButton(FluentIcon.FOLDER_ADD, "Nueva subcarpeta", self)
        self.send_btn = PushButton(FluentIcon.SEND, "Enviar archivo…", self)
        self.receive_btn = PushButton(FluentIcon.DOWNLOAD, "Descargar", self)
        self.copy_btn = PushButton(FluentIcon.COPY, "Copiar", self)
        self.backup_btn = PushButton(FluentIcon.SAVE, "Respaldar carpeta", self)
        self.restore_btn = PushButton(FluentIcon.CLOUD_DOWNLOAD, "Restaurar respaldo", self)
        for btn in (self.new_btn, self.send_btn, self.receive_btn, self.copy_btn, self.backup_btn, self.restore_btn):
            row.addWidget(btn)
        row.addStretch(1)
        root.addLayout(row)
        self.hint = CaptionLabel("", self)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        self.transfer = TransferCard(self)
        root.addWidget(self.transfer)
        self.op_bar = ProgressBar(self)
        self.op_bar.setRange(0, 100)
        self.op_msg = CaptionLabel("", self)
        self.op_bar.hide()
        self.op_msg.hide()
        root.addWidget(self.op_bar)
        root.addWidget(self.op_msg)
        self.result_title = StrongBodyLabel("", self)
        self.result_body = BodyLabel("", self)
        self.result_body.setWordWrap(True)
        self.result_body.setTextInteractionFlags(self.result_body.textInteractionFlags().TextSelectableByMouse)
        self.result_title.hide()
        self.result_body.hide()
        root.addWidget(self.result_title)
        root.addWidget(self.result_body)

        self.new_btn.clicked.connect(self._on_new_folder)
        self.send_btn.clicked.connect(self._on_send)
        self.receive_btn.clicked.connect(self._on_receive)
        self.copy_btn.clicked.connect(self._on_copy)
        self.backup_btn.clicked.connect(self._on_backup)
        self.restore_btn.clicked.connect(self._on_restore)
        self.transfer.cancelRequested.connect(self._on_cancel)
        explorer.contextChanged.connect(self.update_buttons)
        self._ctl.metricBusyChanged.connect(self._on_busy)
        self._ctl.fileOpFinished.connect(self._on_finished)
        self._ctl.transferStarted.connect(self._on_transfer_started)
        self._ctl.fileOpProgress.connect(self._on_progress)
        self.update_style()
        self.update_buttons()

    # ------------------------------------------------------------------ contexto y botones

    def _device(self) -> Device | None:
        dev_id = self._explorer.device_id()
        return self._state.get_device(dev_id) if dev_id else None

    @staticmethod
    def _route_label(dev) -> str:  # noqa: ANN001
        return "SMB (TCP 445) con respaldo PSRP/WinRM" if dev.uses_psrp else "SFTP sobre la sesión SSH"

    def _where(self) -> str:
        ident = self._state.identity
        rel = "/".join(self._explorer.current_relative())
        return f"{ident.student_id if ident else '—'}{('/' + rel) if rel else ''}"

    def _blocked_reason(self) -> str:
        dev = self._device()
        if dev is None:
            return "Elige un equipo remoto en «Ubicación» para operar con sus archivos (no aplica a esta computadora)."
        if self._state.identity is None:
            return "Identifícate primero para operar con archivos."
        if not self._state.is_authenticated(dev.id):
            return f"Conecta {dev.name} para operar con sus archivos."
        if self._ctl.is_files_busy(dev.id):
            return "Hay una operación de archivos en curso en este equipo."
        if self._ctl.is_metric_busy(20, dev.id):
            return "Espera a que termine la consulta de la carpeta."
        if not self._explorer.has_listing():
            return "Pulsa «Consultar» para listar la carpeta antes de operar."
        return ""

    @Slot()
    def update_buttons(self) -> None:
        reason = self._blocked_reason()
        entry = self._explorer.selected_entry()
        is_file = entry is not None and entry.kind == EntryKind.FILE
        rel = self._explorer.current_relative()
        in_backups = bool(rel) and rel[0] == BACKUP_FOLDER
        ready = reason == ""
        states = {
            self.new_btn: (ready, ""),
            self.send_btn: (ready, ""),
            self.receive_btn: (ready and is_file, "Selecciona un archivo de la lista (no una carpeta ni un enlace)."),
            self.copy_btn: (ready and is_file, "Selecciona un archivo de la lista (no una carpeta ni un enlace)."),
            self.backup_btn: (ready and not in_backups, "Un respaldo no puede incluir la carpeta «Respaldos»."),
            self.restore_btn: (ready and self._backup_to_restore() is not None,
                               "Entra a «Respaldos» y selecciona (o abre) la carpeta de un respaldo."),
        }
        for btn, (enabled, why) in states.items():
            btn.setEnabled(enabled)
            btn.setToolTip(reason if reason else ("" if enabled else why))
        dev = self._device()
        if reason:
            self.hint.setText(reason)
        else:
            sel = f" · seleccionado: {entry.name}" if entry is not None else ""
            self.hint.setText(f"Carpeta actual: {self._where()} en {dev.name if dev else '—'}{sel}")

    def _backup_to_restore(self) -> str | None:
        """Nombre del respaldo elegido: la carpeta seleccionada dentro de «Respaldos», o aquella en la que se está."""
        rel = self._explorer.current_relative()
        if rel[:1] != [BACKUP_FOLDER]:
            return None
        if len(rel) >= 2:
            return rel[1]
        entry = self._explorer.selected_entry()
        if entry is not None and entry.kind == EntryKind.FOLDER:
            return entry.name
        return None

    @Slot(int, str, bool)
    def _on_busy(self, action_id: int, _device_id: str, _busy: bool) -> None:
        if action_id == 20:
            self.update_buttons()

    # ------------------------------------------------------------------ acciones

    def _confirm(self, title: str, text: str, accept: str) -> bool:
        box = MessageBox(title, text, self.window())
        box.yesButton.setText(accept)
        box.cancelButton.setText("Cancelar")
        return bool(box.exec())

    def _on_new_folder(self) -> None:
        dev = self._device()
        if dev is None:
            return
        dlg = NameDialog(
            "Nueva subcarpeta",
            f"Se creará dentro de {self._where()} en {dev.name}. Si ya existe, no se modifica ni se borra nada.",
            "", "Crear", self.window())
        if dlg.exec():
            self._clear_result()
            self._relaunch = None
            self._ctl.create_folder(dev.id, self._explorer.current_relative(), dlg.value())

    def _on_send(self) -> None:
        dev = self._device()
        if dev is None:
            return
        path, _ = QFileDialog.getOpenFileName(self.window(), "Elegir el archivo que se enviará", str(Path.home()))
        if not path:
            return
        self._start_send(dev, path, Collision.ASK, confirm=True)

    def _start_send(self, dev: Device, path: str, collision: Collision, confirm: bool) -> None:
        try:
            size: int | None = Path(path).stat().st_size
        except OSError:
            size = None
        if confirm and not self._confirm(
            "¿Enviar este archivo?",
            f"Destino: {dev.name} ({dev.ip}) · carpeta {self._where()}\n"
            f"Archivo local: {path}\nTamaño: {format_bytes(size)}\n\n"
            f"Método: {self._route_label(dev)}, ya autenticado. Se calculará SHA-256 en ambos lados y el archivo "
            "solo aparecerá con su nombre final si las sumas coinciden.", "Enviar"):
            return
        self._clear_result()
        self._relaunch = {"action": 22, "device": dev.id, "path": path, "rel": self._explorer.current_relative()}
        self._ctl.send_file(dev.id, self._explorer.current_relative(), path, collision)

    def _on_receive(self) -> None:
        dev, entry = self._device(), self._explorer.selected_entry()
        if dev is None or entry is None or entry.kind != EntryKind.FILE:
            return
        self._start_receive(dev, entry.name, Collision.ASK, confirm=True)

    def _start_receive(self, dev: Device, name: str, collision: Collision, confirm: bool) -> None:
        ident = self._state.identity
        local = Path(self._ctl.settings.local_base_folder).expanduser() / (ident.student_id if ident else "") / LOCAL_FOLDER
        if confirm and not self._confirm(
            "¿Descargar este archivo?",
            f"Origen: {dev.name}:{self._where()}/{name}\nDestino en esta computadora: {local / name}\n\n"
            "Se calculará SHA-256 en el equipo antes de transferir y se comparará con el archivo recibido. "
            "Si falla o se cancela, no queda ningún archivo incompleto.", "Descargar"):
            return
        self._clear_result()
        self._relaunch = {"action": 23, "device": dev.id, "name": name, "rel": self._explorer.current_relative()}
        self._ctl.receive_file(dev.id, self._explorer.current_relative(), name, collision)

    def _on_copy(self) -> None:
        dev, entry = self._device(), self._explorer.selected_entry()
        if dev is None or entry is None or entry.kind != EntryKind.FILE:
            return
        dlg = NameDialog(
            "Copiar archivo",
            f"Se copiará «{entry.name}» dentro de {self._where()} en {dev.name}. El original no se toca.",
            copy_name(entry.name), "Copiar", self.window())
        if dlg.exec():
            self._start_copy(dev, entry.name, dlg.value(), Collision.ASK)

    def _start_copy(self, dev: Device, source: str, target: str, collision: Collision) -> None:
        self._clear_result()
        rel = self._explorer.current_relative()
        self._relaunch = {"action": 24, "device": dev.id, "source": source, "target": target, "rel": rel}
        self._ctl.copy_file(dev.id, rel, source, None, target, collision)

    def _on_backup(self) -> None:
        dev = self._device()
        if dev is None:
            return
        if not self._confirm(
            "¿Crear un respaldo de esta carpeta?",
            f"Equipo: {dev.name} · carpeta {self._where()}\n"
            f"Se copiará a {BACKUP_FOLDER}/<carpeta>_<fecha-hora>/datos con un manifiesto {MANIFEST_NAME} "
            "(ruta, tamaño y SHA-256 de cada archivo). Los enlaces se omiten y la carpeta «Respaldos» "
            "nunca se incluye a sí misma.", "Respaldar"):
            return
        self._clear_result()
        self._relaunch = None
        self.op_msg.setText("Preparando el respaldo…")
        self._ctl.create_backup(dev.id, self._explorer.current_relative())

    def _on_restore(self) -> None:
        dev, name = self._device(), self._backup_to_restore()
        if dev is None or name is None:
            return
        if not self._confirm(
            "¿Restaurar este respaldo?",
            f"Equipo: {dev.name} · respaldo «{name}»\n"
            "Se copiará a una carpeta NUEVA dentro de Archivos/Restauraciones (nunca sobre los originales) y se "
            "comparará cada archivo con el respaldo, con el manifiesto y con el original actual mediante SHA-256. "
            "El respaldo y los originales se conservan.", "Restaurar"):
            return
        self._clear_result()
        self._relaunch = None
        self.op_msg.setText("Preparando la restauración…")
        self._ctl.restore_backup(dev.id, name)

    def _on_cancel(self) -> None:
        dev = self._device()
        if dev is not None:
            self._ctl.cancel_files(dev.id)
            self.transfer.cancel_btn.setEnabled(False)

    # ------------------------------------------------------------------ eventos del controlador

    @Slot(str, object)
    def _on_transfer_started(self, device_id: str, monitor: object) -> None:
        if self._ctl.is_metric_busy(31, device_id):
            return                                   # la transferencia de la ruta revelada tiene su propia tarjeta
        action = 22 if self._relaunch and self._relaunch.get("action") == 22 else 23
        self.transfer.attach(monitor, "send" if action == 22 else "receive")  # type: ignore[arg-type]

    @Slot(int, str, int, str)
    def _on_progress(self, action_id: int, device_id: str, percent: int, message: str) -> None:
        if action_id not in (25, 26) or device_id != self._explorer.device_id():
            return
        self.op_bar.show()
        self.op_msg.show()
        self.op_bar.setValue(percent)
        self.op_msg.setText(message)

    @Slot(int, str, object)
    def _on_finished(self, action_id: int, device_id: str, res: OperationResult) -> None:
        if action_id not in (21, 22, 23, 24, 25, 26):
            return                                   # 27, 28 y 31 los muestran sus propios paneles
        self.op_bar.hide()
        self.op_msg.hide()
        out = res.result
        if action_id in (22, 23):
            self.transfer.finish(out if isinstance(out, TransferResult) else None)
            if isinstance(out, TransferResult) and out.outcome == FileOutcome.NEEDS_DECISION:
                self.transfer.hide()
        if getattr(out, "outcome", None) == FileOutcome.NEEDS_DECISION:
            self._ask_collision(action_id, device_id, out)
        else:
            title, body, variant = summarize(action_id, res)
            self._show_result(title, body, variant)
            if res.status in (Status.OK, Status.WARNING) and device_id == self._explorer.device_id() \
                    and action_id in (21, 22, 24, 25):
                self._ctl.list_folder(device_id, self._explorer.current_relative())
        self.update_buttons()

    def _ask_collision(self, action_id: int, device_id: str, out: object) -> None:
        dev = self._state.get_device(device_id)
        pending = self._relaunch
        if dev is None or pending is None or pending.get("action") != action_id:
            return
        existing = getattr(out, "existing", None)
        suggested = getattr(out, "suggested_name", "")
        name = existing.name if existing is not None else str(pending.get("name", ""))
        dialog = CollisionDialog(name, existing, getattr(out, "size_b", None), suggested, self.window())
        if not dialog.exec() or dialog.choice is None:
            self._show_result("Operación cancelada", "El nombre ya existía y no se cambió nada.", "warning")
            return
        choice = dialog.choice
        if action_id == 22:
            self._start_send(dev, str(pending["path"]), choice, confirm=False)
        elif action_id == 23:
            self._start_receive(dev, str(pending["name"]), choice, confirm=False)
        elif action_id == 24:
            self._clear_result()
            self._ctl.copy_file(dev.id, list(pending["rel"]), str(pending["source"]), None,  # type: ignore[arg-type]
                                str(pending["target"]), choice)

    # ------------------------------------------------------------------ resultado

    def _clear_result(self) -> None:
        self.result_title.hide()
        self.result_body.hide()

    def _show_result(self, title: str, body: str, variant: str) -> None:
        light, dark = tokens.LIGHT_PALETTE, tokens.DARK_PALETTE
        glyph = {"success": "✔ ", "warning": "▲ ", "error": "✖ "}.get(variant, "")
        self.result_title.setText(glyph + title)
        self.result_body.setText(body)
        colors = {"success": (light.success, dark.success), "warning": (light.warning, dark.warning),
                  "error": (light.error, dark.error)}
        self.result_title.setTextColor(*colors.get(variant, (light.text_primary, dark.text_primary)))
        self.result_title.show()
        self.result_body.show()

    def update_style(self) -> None:
        self.hint.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.op_msg.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
