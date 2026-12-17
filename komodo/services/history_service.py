"""Acción 29: historial de operaciones en el equipo donde se actuó, con respaldo local y sincronización.

Dos copias del mismo registro:
  * LOCAL (`history.jsonl`): siempre se escribe, también para los intentos fallidos. Es el respaldo que permite
    recuperar el historial si el equipo no estaba accesible.
  * REMOTA (`actividad.csv` de la carpeta del estudiante en el equipo): una fila por operación.

Si el equipo no está accesible (sin sesión, sin `actividad.csv`, sin permiso…) la operación queda como
PENDIENTE en `history_pending.json` y se sincroniza después. La sincronización es idempotente: antes de añadir
filas lee los `id_operacion` que ya hay en el CSV remoto y solo añade los que faltan; después vuelve a leerlo y
solo entonces da la operación por sincronizada. Así nunca se duplican filas ni se afirma algo que no existe.
"""

from __future__ import annotations

import csv
import io
import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any

from komodo.adapters.base import EntryKind
from komodo.config.paths import get_history_pending_file
from komodo.core.models import Device
from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.services import activity_log
from komodo.services.evidence_details import details_text
from komodo.services.evidence_log import EvidenceLog
from komodo.services.file_explorer_service import remote_root
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    fail,
    translate_sftp_error,
)

ACTION_HISTORY = 29
MAX_CSV_BYTES = 4 * 1024 * 1024

# Operaciones que SÍ actúan sobre un equipo y por tanto se anotan allí. Quedan fuera las que ocurren solo en
# esta computadora (1–6, 14, 15), el propio historial (29) y el informe (30, que guarda sus copias aparte).
REMOTE_ACTIONS = frozenset({7, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 31})

SHORT_LABELS = {
    "Crear subcarpeta": 21, "Enviar archivo": 22, "Descargar archivo": 23, "Copiar archivo": 24, "Crear respaldo": 25,
    "Restaurar respaldo": 26, "Analizar temporales": 27, "Limpiar temporales": 28, "Recuperar desde ruta revelada": 31,
}
RESULT_KINDS = ("verificada", "ejecutada", "error", "advertencia", "cancelada", "no ejecutada")


def result_label(status: str, executed: bool, verified: bool) -> str:
    """Diferencia «ejecutada» de «verificada» (requisito del registro mínimo)."""
    if status == "cancelled":
        return "cancelada"
    if status == "error":
        return "error" if executed else "no ejecutada"
    if verified:
        return "verificada" if status == "ok" else "advertencia (verificada)"
    if not executed:
        return "no ejecutada"
    return "advertencia" if status == "warning" else "ejecutada (sin verificar)"


def action_id_of(label: str) -> int | None:
    head = label.strip().split(" ", 1)[0]
    if head.isdigit():
        return int(head)
    return SHORT_LABELS.get(label.strip())


@dataclass
class HistoryRecord:
    """Una operación tal como la ve el visor (venga del equipo local o del CSV remoto)."""

    operation_id: str
    session_id: str = ""
    student_id: str = ""
    device: str = ""
    timestamp: str = ""
    timezone: str = ""
    action: str = ""
    action_id: int | None = None
    source: str = ""
    destination: str = ""
    result: str = ""
    error: str = ""
    evidence: str = ""
    sync: str = ""            # pendiente · en el equipo · solo local (únicamente para el registro local)
    origin: str = "local"     # local · equipo

    def haystack(self) -> str:
        return " ".join([self.operation_id, self.session_id, self.student_id, self.device, self.action, self.source,
                         self.destination, self.result, self.error, self.evidence]).casefold()


@dataclass
class HistoryFilter:
    text: str = ""
    device: str = ""
    student: str = ""
    session: str = ""
    action_id: int | None = None
    result: str = ""             # una de RESULT_KINDS (vacío = todos)
    date_from: str = ""          # YYYY-MM-DD
    date_to: str = ""
    only_pending: bool = False


def apply_filter(records: list[HistoryRecord], flt: HistoryFilter) -> list[HistoryRecord]:
    text = flt.text.strip().casefold()
    out: list[HistoryRecord] = []
    for r in records:
        day = r.timestamp[:10]
        if flt.device and r.device.casefold() != flt.device.casefold():
            continue
        if flt.student and r.student_id.casefold() != flt.student.casefold():
            continue
        if flt.session and r.session_id != flt.session:
            continue
        if flt.action_id is not None and r.action_id != flt.action_id:
            continue
        if flt.result and not r.result.casefold().startswith(flt.result.casefold()):
            continue
        if flt.date_from and day and day < flt.date_from:
            continue
        if flt.date_to and day and day > flt.date_to:
            continue
        if flt.only_pending and r.sync != "pendiente":
            continue
        if text and text not in r.haystack():
            continue
        out.append(r)
    return out


# ---------------------------------------------------------------------------------------------
# Pendientes
# ---------------------------------------------------------------------------------------------


class PendingStore:
    """`history_pending.json`: operación → equipo, escrito de forma atómica y protegido por un cerrojo."""

    _lock = threading.Lock()

    @classmethod
    def _load(cls) -> dict[str, str]:
        try:
            with open(get_history_pending_file(), encoding="utf-8") as handle:
                data = json.load(handle)
            pending = data.get("pending") if isinstance(data, dict) else None
            return {str(k): str(v) for k, v in pending.items()} if isinstance(pending, dict) else {}
        except (OSError, ValueError):
            return {}

    @classmethod
    def _save(cls, pending: dict[str, str]) -> None:
        path = get_history_pending_file()
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"pending": pending}, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    @classmethod
    def add(cls, operation_id: str, device_id: str) -> None:
        with cls._lock:
            pending = cls._load()
            pending[operation_id] = device_id
            cls._save(pending)

    @classmethod
    def remove(cls, operation_ids: list[str]) -> None:
        with cls._lock:
            pending = cls._load()
            for op in operation_ids:
                pending.pop(op, None)
            cls._save(pending)

    @classmethod
    def all(cls) -> dict[str, str]:
        with cls._lock:
            return cls._load()

    @classmethod
    def for_device(cls, device_id: str) -> list[str]:
        return [op for op, dev in cls.all().items() if dev == device_id]

    @classmethod
    def count(cls, device_id: str | None = None) -> int:
        pending = cls.all()
        return len(pending) if device_id is None else sum(1 for d in pending.values() if d == device_id)


# ---------------------------------------------------------------------------------------------
# Conversión entre registro local, fila CSV y visor
# ---------------------------------------------------------------------------------------------


def _entry_result(entry: dict[str, Any]) -> str:
    return result_label(str(entry.get("status", "")), bool(entry.get("executed")), bool(entry.get("verified")))


def entry_to_row(entry: dict[str, Any]) -> str:
    """Fila de `actividad.csv` (12 columnas de la acción 7) a partir de una operación del registro local."""
    err = entry.get("error") or {}
    error = f"{err.get('code', '')}: {err.get('message', '')}".strip(": ") if isinstance(err, dict) and err else ""
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    evidence = details_text(details) or (entry.get("evidence_ref") or "")
    fields = [
        entry.get("session_id", ""), entry.get("operation_id", ""), entry.get("student_id", ""), entry.get("device", ""),
        str(entry.get("timestamp", ""))[:19], entry.get("timezone", ""),
        f"{entry.get('action_id')} {entry.get('action_name', '')}".strip(),
        entry.get("source", ""), entry.get("destination", ""), _entry_result(entry), error, evidence,
    ]
    return ",".join(activity_log.csv_field(f) for f in fields) + "\n"


def record_from_entry(entry: dict[str, Any], pending: dict[str, str]) -> HistoryRecord:
    err = entry.get("error") or {}
    error = f"{err.get('code', '')}: {err.get('message', '')}".strip(": ") if isinstance(err, dict) and err else ""
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    op = str(entry.get("operation_id", ""))
    action_id = entry.get("action_id") if isinstance(entry.get("action_id"), int) else None
    if op in pending:
        sync = "pendiente"
    elif action_id in REMOTE_ACTIONS and entry.get("device_id"):
        sync = "en el equipo"
    else:
        sync = "solo local"
    return HistoryRecord(
        operation_id=op, session_id=str(entry.get("session_id", "")), student_id=str(entry.get("student_id", "")),
        device=str(entry.get("device", "")), timestamp=str(entry.get("timestamp", "")), timezone=str(entry.get("timezone", "")),
        action=f"{action_id} {entry.get('action_name', '')}".strip(), action_id=action_id,
        source=str(entry.get("source", "")), destination=str(entry.get("destination", "")), result=_entry_result(entry),
        error=error, evidence=details_text(details) or str(entry.get("evidence_ref", "")), sync=sync, origin="local",
    )


def parse_remote_csv(text: str) -> list[HistoryRecord]:
    """Filas del `actividad.csv` remoto. Las filas dañadas se omiten; el orden es el del archivo."""
    rows: list[HistoryRecord] = []
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    for fields in reader:
        if len(fields) < 12 or fields[0] == "id_sesion" or not fields[1]:
            continue
        rows.append(HistoryRecord(
            session_id=fields[0], operation_id=fields[1], student_id=fields[2], device=fields[3], timestamp=fields[4],
            timezone=fields[5], action=fields[6], action_id=action_id_of(fields[6]), source=fields[7],
            destination=fields[8], result=fields[9], error=fields[10], evidence=fields[11], origin="equipo"))
    return rows


@dataclass
class SyncResult:
    device: str
    appended: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    remaining: int = 0
    reason: str = ""             # por qué quedó algo pendiente (vacío si todo se sincronizó)


class HistoryService:
    # ------------------------------------------------------------------ local

    @classmethod
    def queue(cls, entry: dict[str, Any], device_id: str) -> bool:
        """Marca la operación como pendiente de escribirse en el equipo (si corresponde). True si quedó en cola."""
        action_id = entry.get("action_id")
        if not device_id or action_id not in REMOTE_ACTIONS or not entry.get("operation_id"):
            return False
        PendingStore.add(str(entry["operation_id"]), device_id)
        return True

    @classmethod
    def query_local(cls, flt: HistoryFilter | None = None, limit: int = 500) -> list[HistoryRecord]:
        pending = PendingStore.all()
        records = [record_from_entry(e, pending) for e in reversed(EvidenceLog.read_all())]
        if flt is not None:
            records = apply_filter(records, flt)
        return records[:limit]

    # ------------------------------------------------------------------ remoto

    @classmethod
    def _read_remote(cls, rf: RemoteFiles, root: str) -> tuple[str, str, int]:
        """(ruta real del CSV, texto, tamaño). Lanza FileOpError si no existe o no es un archivo normal."""
        directory = rf.resolve_dir(root, [])
        entry = directory.find(activity_log.CSV_FILE)
        if entry is None:
            raise fail(ErrorCode.INVALID_INPUT, "No existe actividad.csv en la carpeta del estudiante de ese equipo.",
                       "Prepara la carpeta del estudiante (acción 7); mientras tanto la operación queda pendiente.",
                       executed=False)
        if entry.kind != EntryKind.FILE:
            raise fail(ErrorCode.INVALID_INPUT, "actividad.csv no es un archivo normal (enlace o carpeta).",
                       "No se escribe a través de enlaces; corrige el archivo en el equipo.", executed=False)
        if (entry.size_b or 0) > MAX_CSV_BYTES:
            raise fail(ErrorCode.INVALID_INPUT, "actividad.csv es demasiado grande para comprobar duplicados.",
                       "Archívalo desde el equipo y vuelve a sincronizar.", executed=False)
        path = rf.join(directory.real, activity_log.CSV_FILE)
        with rf.sftp().open(rf.sftp_path(path), "rb") as handle:
            data = handle.read(MAX_CSV_BYTES + 1)
        return path, data.decode("utf-8", errors="replace"), len(data)

    @classmethod
    def read_remote(cls, device: Device, student_id: str, base_dir: str, flt: HistoryFilter | None = None,
                    limit: int = 500) -> OperationResult:
        """Consulta el historial guardado EN el equipo (acción 29, visor remoto)."""
        timer = OpTimer(ACTION_HISTORY, device.name)
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return timer.failed(exc, [])
        try:
            _path, text, _size = cls._read_remote(rf, root)
            records = list(reversed(parse_remote_csv(text)))
            if flt is not None:
                records = apply_filter(records, flt)
            return timer.done(records[:limit], executed=True, verified=True,
                              notes=[f"{len(records)} fila(s) leídas de actividad.csv en {device.name}."])
        except FileOpError as exc:
            return timer.failed(exc, [])
        except Exception as raw:  # noqa: BLE001
            return timer.failed(translate_sftp_error(raw, device.name), [])
        finally:
            rf.close()

    @classmethod
    def sync_device(cls, device: Device, student_id: str, base_dir: str) -> OperationResult:
        """Escribe en el equipo las operaciones pendientes que le faltan, sin duplicar ninguna."""
        timer = OpTimer(ACTION_HISTORY, device.name)
        payload = SyncResult(device=device.name)
        todo = PendingStore.for_device(device.id)
        if not todo:
            return timer.done(payload, executed=False, verified=True, notes=["No hay operaciones pendientes."])
        entries = {str(e.get("operation_id")): e for e in EvidenceLog.read_all()}
        mine = [op for op in todo if op in entries and entries[op].get("student_id") == student_id]
        foreign = [op for op in todo if op in entries and entries[op].get("student_id") != student_id]
        orphan = [op for op in todo if op not in entries]
        if orphan:                          # no hay registro local que escribir: no se puede sincronizar nada inventado
            PendingStore.remove(orphan)
        payload.remaining = len(foreign)
        if foreign:
            payload.reason = "Hay operaciones de otro estudiante: se sincronizan cuando ese estudiante se identifique."
        if not mine:
            return timer.done(payload, executed=False, verified=not foreign, notes=[payload.reason or "Nada que sincronizar."])
        root = remote_root(base_dir, student_id, device.os_kind)
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            payload.remaining = len(mine) + len(foreign)
            payload.reason = exc.info.user_message
            return timer.failed(exc, payload)
        try:
            path, text, _ = cls._read_remote(rf, root)
            present = {r.operation_id for r in parse_remote_csv(text)}
            missing = [op for op in mine if op not in present]
            payload.already = [op for op in mine if op in present]
            if missing:
                block = "".join(entry_to_row(entries[op]) for op in missing)
                if text and not text.endswith("\n"):
                    block = "\n" + block
                with rf.sftp().open(rf.sftp_path(path), "ab") as handle:
                    handle.write(block.encode("utf-8"))
            # confirmación independiente: se lee otra vez
            _p, again, _s = cls._read_remote(rf, root)
            confirmed = {r.operation_id for r in parse_remote_csv(again)}
            ok_ops = [op for op in mine if op in confirmed]
            payload.appended = [op for op in missing if op in confirmed]
            PendingStore.remove(ok_ops)
            lost = [op for op in mine if op not in confirmed]
            payload.remaining = len(lost) + len(foreign)
            if lost:
                payload.reason = f"{len(lost)} fila(s) no aparecen en actividad.csv después de escribirlas."
                raise fail(ErrorCode.COMMAND_FAILED, payload.reason, "Se reintentará en la próxima sincronización.")
            notes = [f"{len(payload.appended)} operación(es) escritas y confirmadas en {device.name}; "
                     f"{len(payload.already)} ya estaban (no se duplicaron)."]
            return timer.done(payload, status=Status.OK, executed=True, verified=True, notes=notes)
        except FileOpError as exc:
            payload.remaining = max(payload.remaining, len(mine) + len(foreign) if not payload.appended else payload.remaining)
            payload.reason = payload.reason or exc.info.user_message
            return timer.failed(exc, payload)
        except Exception as raw:  # noqa: BLE001
            exc = translate_sftp_error(raw, device.name)
            payload.remaining = len(mine) + len(foreign)
            payload.reason = exc.info.user_message
            return timer.failed(exc, payload)
        finally:
            rf.close()
