"""Acción 30: informe de evaluación en HTML con copia local y copias verificadas en `Informes` de los equipos.

El informe resume, a partir del historial local (`history.jsonl`): identidad del estudiante y de la sesión,
equipos, acciones (con «ejecutada» separada de «verificada»), errores, transferencias y evidencias. Es un único
archivo HTML autocontenido (sin scripts ni recursos externos) cuyos colores salen de los tokens de diseño.

Entrega:
  * copia LOCAL en la carpeta de informes de la aplicación (se relee y se compara su SHA-256);
  * copia en `<carpeta del estudiante>/Informes` de cada equipo que tenga sesión o sobre el que se actuó:
    se escribe en un temporal, se compara el SHA-256 en el equipo, se renombra y se vuelve a listar.
Un equipo sin sesión queda como PENDIENTE y el resultado lo dice; nunca se da por entregada una copia que no se
pudo comprobar. El informe no puede contener el resultado de su propia entrega (se escribe antes), por eso lista
los equipos «con intento de copia» y «sin sesión» y el estado verificado se muestra en la aplicación.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from komodo.config.constants import APP_NAME, APP_VERSION
from komodo.config.paths import get_reports_dir
from komodo.core.models import Device, StudentIdentity
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_student_id
from komodo.services import activity_log
from komodo.services.evidence_log import EvidenceLog
from komodo.services.file_explorer_service import remote_root
from komodo.services.history_service import PendingStore, result_label
from komodo.services.remote_files import (
    FileOpError,
    OpTimer,
    RemoteFiles,
    translate_sftp_error,
)
from komodo.services.remote_put import put_bytes
from komodo.ui.theme.tokens import LIGHT_PALETTE, ThemeColorPalette

ACTION_REPORT = 30
REPORT_FOLDER = "Informes"
SCOPE_SESSION = "sesion"
SCOPE_STUDENT = "estudiante"
MAX_ROWS = 2000

COPY_OK = "verificada"
COPY_PENDING = "pendiente"
COPY_ERROR = "error"


@dataclass
class DeviceTarget:
    """Equipo del inventario con su carpeta base y si hay sesión activa en este momento."""

    device: Device
    base_dir: str
    connected: bool


@dataclass
class ReportCopy:
    device: str
    state: str                      # verificada · pendiente · error
    path: str = ""
    sha256: str = ""
    message: str = ""


@dataclass
class ReportResult:
    file_name: str = ""
    local_path: str = ""
    size_b: int = 0
    sha256: str = ""
    generated_at: str = ""
    scope: str = SCOPE_SESSION
    actions: int = 0
    errors: int = 0
    transfers: int = 0
    local_verified: bool = False
    copies: list[ReportCopy] = field(default_factory=list)

    @property
    def pending(self) -> list[ReportCopy]:
        return [c for c in self.copies if c.state != COPY_OK]


@dataclass
class DeviceLine:
    name: str
    ip: str
    os_name: str
    connected: bool
    acted: bool


@dataclass
class ReportData:
    identity: StudentIdentity
    generated_at: str
    timezone: str
    scope: str
    devices: list[DeviceLine]
    entries: list[dict[str, Any]]
    pending_by_device: dict[str, int]
    file_name: str


# ---------------------------------------------------------------------------------------------
# Construcción del HTML (parte pura)
# ---------------------------------------------------------------------------------------------


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def human_bytes(n: object) -> str:
    try:
        value = float(n)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "—"


def entry_label(entry: dict[str, Any]) -> str:
    return result_label(str(entry.get("status", "")), bool(entry.get("executed")), bool(entry.get("verified")))


def select_entries(all_entries: list[dict[str, Any]], identity: StudentIdentity, scope: str) -> list[dict[str, Any]]:
    """Operaciones del estudiante (y de la sesión si el alcance es «sesion»), sin las del propio informe."""
    chosen = []
    for entry in all_entries:
        if entry.get("student_id") != identity.student_id or entry.get("action_id") == ACTION_REPORT:
            continue
        if scope == SCOPE_SESSION and entry.get("session_id") != identity.session_id:
            continue
        chosen.append(entry)
    return chosen[-MAX_ROWS:]


def _css(p: ThemeColorPalette) -> str:
    return (
        f"body{{font-family:'Segoe UI',Arial,sans-serif;background:{p.bg_window};color:{p.text_primary};"
        f"margin:0;padding:24px;}}"
        f"main{{max-width:1000px;margin:0 auto;}}"
        f"h1{{font-size:24px;margin:0 0 4px;color:{p.accent_text};}}"
        f"h2{{font-size:17px;margin:28px 0 8px;border-bottom:2px solid {p.border};padding-bottom:4px;}}"
        f".meta{{color:{p.text_secondary};font-size:13px;}}"
        f".card{{background:{p.bg_surface};border:1px solid {p.border};border-radius:8px;padding:12px 16px;}}"
        f"table{{width:100%;border-collapse:collapse;background:{p.bg_surface};font-size:13px;}}"
        f"th,td{{border:1px solid {p.border};padding:6px 8px;text-align:left;vertical-align:top;word-break:break-word;}}"
        f"th{{background:{p.bg_surface_alt};color:{p.text_secondary};}}"
        f".ok{{color:{p.success};font-weight:600;}} .warn{{color:{p.warning};font-weight:600;}}"
        f".err{{color:{p.error};font-weight:600;}} .muted{{color:{p.text_muted};}}"
        f"code{{font-family:Consolas,monospace;font-size:12px;}}"
    )


def _badge(label: str) -> str:
    """Estado con símbolo + texto + color (nunca solo color)."""
    if label.startswith("verificada") or label == "completada":
        return f'<span class="ok">✔ {esc(label)}</span>'
    if label in ("error", "no ejecutada"):
        return f'<span class="err">✖ {esc(label)}</span>'
    return f'<span class="warn">▲ {esc(label)}</span>'


def _table(headers: list[str], rows: list[list[str]], empty: str) -> str:
    if not rows:
        return f'<p class="muted">{esc(empty)}</p>'
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def build_report_html(data: ReportData, palette: ThemeColorPalette = LIGHT_PALETTE) -> str:
    """Documento HTML completo. Todo texto externo se escapa; no incluye contraseñas ni contenido de archivos."""
    ident = data.identity
    entries = data.entries
    errors = [e for e in entries if e.get("status") in ("error", "cancelled") or e.get("error")]
    transfers = [e for e in entries if (e.get("details") or {}).get("tipo") == "transferencia"]
    evidences = [e for e in entries if (e.get("details") or {}).get("tipo") not in (None, "transferencia")]
    counts: dict[str, int] = {}
    for entry in entries:
        label = entry_label(entry)
        counts[label] = counts.get(label, 0) + 1
    scope_text = "solo la sesión actual" if data.scope == SCOPE_SESSION else "todas las sesiones del estudiante"

    ident_rows = [
        ["Nombre", esc(ident.full_name)], ["Grupo", esc(ident.group)], ["Identificador", esc(ident.student_id)],
        ["Sesión", esc(ident.session_id or "—")],
        ["Identidad validada por el profesor", "sí" if ident.validated_by_teacher else "no"],
        ["Generado", esc(f"{data.generated_at} ({data.timezone})")], ["Alcance", esc(scope_text)],
        ["Aplicación", esc(f"{APP_NAME} {APP_VERSION}")], ["Archivo", esc(data.file_name)],
    ]
    device_rows = [
        [esc(d.name), esc(d.ip), esc(d.os_name), "con sesión" if d.connected else "sin sesión",
         "sí" if d.acted else "no",
         "se intenta copiar" if d.connected else
         ('<span class="warn">▲ pendiente: sin sesión</span>' if d.acted else "no aplica")]
        for d in data.devices
    ]
    summary = " · ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "sin operaciones"
    action_rows = [
        [esc(str(e.get("timestamp", ""))[:19].replace("T", " ")), esc(e.get("device", "")),
         esc(f"{e.get('action_id', '')} {e.get('action_name', '')}"), _badge(entry_label(e)),
         "sí" if e.get("executed") else "no", "sí" if e.get("verified") else "no",
         esc(e.get("source", "")), esc(e.get("destination", ""))]
        for e in entries
    ]
    error_rows = [
        [esc(str(e.get("timestamp", ""))[:19].replace("T", " ")), esc(e.get("device", "")),
         esc(e.get("action_name", "")), esc((e.get("error") or {}).get("code", "")),
         esc((e.get("error") or {}).get("message", "") or entry_label(e)), esc("; ".join(e.get("notes") or []))]
        for e in errors
    ]
    transfer_rows = []
    for e in transfers:
        d = e.get("details") or {}
        verified = d.get("verificado")
        transfer_rows.append([
            esc(d.get("archivo", "")), esc(d.get("direccion", "")), esc(e.get("device", "")),
            esc(human_bytes(d.get("tamano_bytes"))), esc(human_bytes(d.get("velocidad_promedio_Bps")) + "/s"),
            esc(f"{d.get('tiempo_conexion_s', '—')} / {d.get('tiempo_transferencia_s', '—')} / {d.get('tiempo_verificacion_s', '—')}"),
            f"<code>{esc(str(d.get('sha256_origen') or '—')[:16])}…</code>",
            _badge("verificada") if verified else _badge(str(d.get("resultado") or "sin verificar")),
        ])
    evidence_rows = []
    for e in evidences:
        d = e.get("details") or {}
        extra = "; ".join(f"{k}={v}" for k, v in d.items() if k != "tipo" and v not in (None, "", []))
        evidence_rows.append([esc(d.get("tipo", "")), esc(e.get("device", "")), esc(e.get("action_name", "")),
                              esc(extra), esc(e.get("evidence_ref", ""))])
    pending_rows = [[esc(dev), esc(str(n))] for dev, n in sorted(data.pending_by_device.items()) if n]

    parts = [
        "<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\">",
        f"<title>Informe de evaluación — {esc(ident.student_id)}</title>",
        f"<style>{_css(palette)}</style></head><body><main>",
        f"<h1>Informe de evaluación — {esc(APP_NAME)}</h1>",
        f'<p class="meta">{esc(ident.full_name)} · {esc(ident.group)} · generado {esc(data.generated_at)}</p>',
        "<h2>1. Identidad y sesión</h2>", _table(["Dato", "Valor"], ident_rows, ""),
        "<h2>2. Equipos del laboratorio</h2>",
        _table(["Equipo", "IP", "Sistema", "Sesión al generar", "Se actuó", "Copia del informe"], device_rows,
               "No hay equipos en el inventario."),
        f"<h2>3. Acciones realizadas ({len(entries)})</h2>", f'<p class="meta">{esc(summary)}</p>',
        _table(["Hora", "Equipo", "Acción", "Resultado", "Ejecutada", "Verificada", "Origen", "Destino"],
               action_rows, "No hay operaciones registradas en este alcance."),
        f"<h2>4. Errores y avisos ({len(error_rows)})</h2>",
        _table(["Hora", "Equipo", "Acción", "Código", "Mensaje", "Notas"], error_rows, "Sin errores registrados."),
        f"<h2>5. Transferencias ({len(transfer_rows)})</h2>",
        _table(["Archivo", "Sentido", "Equipo", "Tamaño", "Velocidad media", "Conexión / transferencia / verificación (s)",
                "SHA-256 origen", "Resultado"], transfer_rows, "Sin transferencias en este alcance."),
        f"<h2>6. Evidencias de respaldos, restauraciones y limpiezas ({len(evidence_rows)})</h2>",
        _table(["Tipo", "Equipo", "Acción", "Datos", "Referencia"], evidence_rows, "Sin otras evidencias."),
        "<h2>7. Pendientes de sincronizar</h2>",
        _table(["Equipo", "Operaciones sin anotar en el equipo"], pending_rows,
               "No hay operaciones pendientes de anotar en los equipos."),
        '<p class="meta">Este informe se generó a partir del historial local. El resultado verificado de cada copia '
        "en los equipos se muestra en la aplicación, porque no puede incluirse en el propio archivo que se copia. "
        "Probado en entorno local de pruebas.</p>",
        "</main></body></html>",
    ]
    return "".join(parts)


def safe_report_name(student_id: str, stamp: str) -> str:
    """`informe_<ID>_<fecha>.html` con solo caracteres seguros."""
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", student_id)
    return f"informe_{clean}_{stamp}.html"


# ---------------------------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------------------------


def _check(token: CancelToken | None) -> None:
    if token is not None and token.is_cancelled():
        raise InterruptedError("Operación cancelada por el usuario.")


class ReportService:
    """Genera el informe y lo entrega (acción 30)."""

    @classmethod
    def generate(
        cls,
        identity: StudentIdentity,
        targets: list[DeviceTarget],
        scope: str = SCOPE_SESSION,
        cancel_token: CancelToken | None = None,
    ) -> OperationResult:
        timer = OpTimer(ACTION_REPORT, "Informe")
        payload = ReportResult(scope=scope)
        ok, message = validate_student_id(identity.student_id)
        if not ok:
            return timer.invalid(message, "Identifica al estudiante antes de generar el informe.", payload)
        if scope not in (SCOPE_SESSION, SCOPE_STUDENT):
            return timer.invalid("El alcance del informe no es válido.", "Elige «sesión actual» o «todo el estudiante».", payload)
        try:
            _check(cancel_token)
            entries = select_entries(EvidenceLog.read_all(), identity, scope)
            payload.actions = len(entries)
            payload.errors = sum(1 for e in entries if e.get("status") in ("error", "cancelled") or e.get("error"))
            payload.transfers = sum(1 for e in entries if (e.get("details") or {}).get("tipo") == "transferencia")
            acted = {str(e.get("device_id") or "") for e in entries} | {str(e.get("device") or "") for e in entries}
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            payload.generated_at = now
            payload.file_name = safe_report_name(identity.student_id, time.strftime("%Y%m%d-%H%M%S"))
            lines = [DeviceLine(t.device.name, t.device.ip, t.device.os_kind.value, t.connected,
                                t.device.id in acted or t.device.name in acted) for t in targets]
            pending = {t.device.name: PendingStore.count(t.device.id) for t in targets}
            data = ReportData(identity, now, time.strftime("%z"), scope, lines, entries, pending, payload.file_name)
            document = build_report_html(data).encode("utf-8")
            payload.sha256 = hashlib.sha256(document).hexdigest()
            payload.size_b = len(document)

            payload.local_path = str(cls._write_local(payload.file_name, document, payload.sha256))
            payload.local_verified = True
            required = [t for t in targets if t.connected or t.device.id in acted or t.device.name in acted]
            for target in required:
                _check(cancel_token)
                if not target.connected:       # coherente con lo que dice el informe: sin sesión → pendiente
                    payload.copies.append(ReportCopy(target.device.name, COPY_PENDING,
                                                     message=f"No hay una sesión activa con {target.device.name}."))
                    continue
                payload.copies.append(cls.deliver(target, identity, payload.file_name, document, payload.sha256,
                                                  timer.operation_id))
        except InterruptedError as exc:
            return timer.done(payload, status=Status.CANCELLED, executed=bool(payload.local_path), verified=False,
                              notes=[str(exc)], error=ErrorInfo(ErrorCode.CANCELLED, str(exc), "Genera el informe de nuevo."))
        except FileOpError as exc:
            return timer.failed(exc, payload)
        except OSError as exc:
            return timer.done(payload, status=Status.ERROR, executed=False, verified=False,
                              error=ErrorInfo(ErrorCode.PERMISSION_DENIED, "No se pudo guardar la copia local del informe.",
                                              "Revisa el espacio y los permisos de la carpeta de informes.", str(exc)))
        notes = [f"Copia local: {payload.local_path}"]
        bad = payload.pending
        for copy in bad:
            notes.append(f"{copy.device}: {copy.state} — {copy.message}")
        if not required:
            notes.append("No hay equipos con sesión ni con acciones registradas: solo existe la copia local.")
        verified = payload.local_verified and not bad
        status = Status.OK if verified else Status.WARNING
        return timer.done(payload, status=status, executed=True, verified=verified, notes=notes)

    # ------------------------------------------------------------------ copia local

    @staticmethod
    def _write_local(name: str, document: bytes, digest: str) -> Path:
        folder = get_reports_dir()
        final = folder / name
        temp = folder / f".komodo-{uuid.uuid4().hex[:8]}.part"
        try:
            with open(temp, "wb") as handle:
                handle.write(document)
                handle.flush()
                os.fsync(handle.fileno())
            if hashlib.sha256(temp.read_bytes()).hexdigest() != digest:
                raise OSError("La copia local no coincide con el informe generado.")
            os.replace(temp, final)
        finally:
            temp.unlink(missing_ok=True)
        if hashlib.sha256(final.read_bytes()).hexdigest() != digest:
            raise OSError("La copia local final no coincide con el informe generado.")
        return final

    # ------------------------------------------------------------------ copia en el equipo

    @classmethod
    def deliver(cls, target: DeviceTarget, identity: StudentIdentity, file_name: str, document: bytes, digest: str,
                operation_id: str) -> ReportCopy:
        """Copia el informe en `Informes` del equipo y comprueba el SHA-256. Nunca lanza: devuelve el estado."""
        device = target.device
        try:
            rf = RemoteFiles.open(device)
        except FileOpError as exc:
            return ReportCopy(device.name, COPY_PENDING, message=exc.info.user_message)
        try:
            root = remote_root(target.base_dir, identity.student_id, device.os_kind)
            put = put_bytes(rf, root, REPORT_FOLDER, file_name, document, operation_id)
            row = activity_log.build_row(identity.session_id, operation_id, identity.student_id, device.name,
                                         "Generar informe", file_name, put.relative_path, "ok", "", f"sha256 {digest}")
            note = "" if activity_log.append_remote(rf, root, row) else "No se pudo anotar la copia en actividad.csv."
            return ReportCopy(device.name, COPY_OK, put.relative_path, put.sha256, note)
        except Exception as raw:  # noqa: BLE001
            exc = raw if isinstance(raw, FileOpError) else translate_sftp_error(raw, device.name)
            state = COPY_PENDING if exc.info.code == ErrorCode.NO_SESSION else COPY_ERROR
            extra = f" {exc.info.next_step}" if "temporal" in exc.info.next_step else ""
            return ReportCopy(device.name, state, message=exc.info.user_message + extra)
        finally:
            rf.close()

    @classmethod
    def resend(cls, identity: StudentIdentity, targets: list[DeviceTarget], local_path: str) -> OperationResult:
        """Reenvía un informe ya generado a los equipos indicados (los que quedaron pendientes)."""
        timer = OpTimer(ACTION_REPORT, "Informe")
        payload = ReportResult()
        path = Path(local_path)
        try:
            document = path.read_bytes()
        except OSError:
            return timer.invalid("No se encontró el informe local.", "Genera el informe de nuevo.", payload)
        payload.file_name, payload.local_path, payload.size_b = path.name, str(path), len(document)
        payload.sha256 = hashlib.sha256(document).hexdigest()
        payload.local_verified = True
        for target in targets:
            if not target.connected:
                payload.copies.append(ReportCopy(target.device.name, COPY_PENDING,
                                                 message=f"No hay una sesión activa con {target.device.name}."))
                continue
            payload.copies.append(cls.deliver(target, identity, path.name, document, payload.sha256, timer.operation_id))
        bad = payload.pending
        verified = not bad and bool(payload.copies)
        notes = [f"{c.device}: {c.state} — {c.message}" for c in bad]
        return timer.done(payload, status=Status.OK if verified else Status.WARNING, executed=bool(payload.copies),
                          verified=verified, notes=notes)
