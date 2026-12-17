"""Acción 30: informe de evaluación con copia local y copias verificadas en Informes, contra dev_lab."""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from pathlib import Path

import pytest

from komodo.config.paths import get_history_file, get_history_pending_file, get_reports_dir
from komodo.core.models import StudentIdentity
from komodo.core.results import OperationResult, Status
from komodo.services.evidence_log import EvidenceLog
from komodo.services.report_service import (
    COPY_ERROR,
    COPY_OK,
    COPY_PENDING,
    SCOPE_SESSION,
    SCOPE_STUDENT,
    DeviceTarget,
    ReportService,
    human_bytes,
    safe_report_name,
    select_entries,
)
from komodo.ui.theme import tokens
from tests.devlab_common import BASES, ID, PI1, PI2, WIN, sandbox, start_lab, stop_lab


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    manager = start_lab(tmp_path_factory, [PI1, WIN])
    yield manager
    stop_lab(manager)


@pytest.fixture()
def clean(lab):
    for path in (get_history_file(), get_history_pending_file()):
        path.unlink(missing_ok=True)
    for folder in (sandbox("raspi01") / "Informes", sandbox("bossgame") / "Informes"):
        for item in folder.glob("*"):
            item.unlink()
    for item in get_reports_dir().glob("*"):
        item.unlink()
    yield


def target(dev, connected=True) -> DeviceTarget:
    return DeviceTarget(dev, BASES[dev.id], connected)


def log(action_id=22, device="raspi01", status=Status.OK, verified=True, session=ID.session_id, student=ID.student_id,
        source="origen.txt", details=None, error=None) -> str:
    res = OperationResult(operation_id=f"OP-{time.time_ns()}", action_id=action_id, target=device, status=status,
                          executed=True, verified=verified, started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    if error:
        from komodo.core.results import ErrorCode, ErrorInfo
        res.error = ErrorInfo(ErrorCode.PERMISSION_DENIED, error, "Revisa permisos")
    EvidenceLog.record_operation(res, session, student, source, "destino", device_id=device, details=details or {})
    return res.operation_id


def informes(dev: str) -> list[Path]:
    return sorted((sandbox(dev) / "Informes").glob("*"))


def test_report_is_delivered_locally_and_to_each_connected_device(clean) -> None:
    log(details={"tipo": "transferencia", "archivo": "a.txt", "direccion": "send", "tamano_bytes": 2048,
                 "sha256_origen": "ab" * 32, "verificado": True, "velocidad_promedio_Bps": 1024})
    log(action_id=23, status=Status.ERROR, verified=False, error="Permiso denegado")
    res = ReportService.generate(ID, [target(PI1), target(WIN)])
    assert res.status == Status.OK and res.executed and res.verified, res.notes
    rep = res.result
    assert rep.local_verified and Path(rep.local_path).exists() and rep.actions == 2 and rep.errors == 1 and rep.transfers == 1
    local = Path(rep.local_path).read_bytes()
    assert hashlib.sha256(local).hexdigest() == rep.sha256
    assert [c.state for c in rep.copies] == [COPY_OK, COPY_OK] and not rep.pending
    for dev in ("raspi01", "bossgame"):
        files = informes(dev)
        assert [f.name for f in files] == [rep.file_name] and files[0].read_bytes() == local   # sin temporales
        assert rep.file_name in (sandbox(dev) / "actividad.csv").read_text(encoding="utf-8") or "Generar informe" in (sandbox(dev) / "actividad.csv").read_text(encoding="utf-8")
    text = local.decode("utf-8")
    for expected in ("Javier Sánchez", "2GS231", "JSanchez", ID.session_id, "Permiso denegado", "a.txt", "Probado en entorno local"):
        assert expected in text


def test_unreachable_device_is_listed_as_pending_and_resend_completes_it(clean) -> None:
    log(device="raspi02")                      # se actuó sobre raspi02, pero no tiene sesión
    res = ReportService.generate(ID, [target(PI1), target(PI2, connected=False)])
    assert res.status == Status.WARNING and not res.verified and res.executed
    copies = {c.device: c for c in res.result.copies}
    assert copies["raspi01"].state == COPY_OK and copies["raspi02"].state == COPY_PENDING
    assert any("raspi02" in n and "pendiente" in n for n in res.notes)
    assert res.result.local_verified and Path(res.result.local_path).exists()
    assert "pendiente: sin sesión" in Path(res.result.local_path).read_text(encoding="utf-8")


def test_device_without_session_and_without_actions_is_not_required(clean) -> None:
    res = ReportService.generate(ID, [target(PI1), target(PI2, connected=False)])
    assert res.status == Status.OK and [c.device for c in res.result.copies] == ["raspi01"]


def test_no_devices_only_local_copy_is_said_honestly(clean) -> None:
    res = ReportService.generate(ID, [target(PI2, connected=False)])
    assert res.status == Status.OK and res.result.copies == [] and any("solo existe la copia local" in n for n in res.notes)


def test_same_name_is_never_overwritten_on_the_device(clean) -> None:
    first = ReportService.generate(ID, [target(PI1)])
    (sandbox("raspi01") / "Informes" / first.result.file_name).write_text("anterior", encoding="utf-8")
    copy = ReportService.deliver(target(PI1), ID, first.result.file_name, b"<html>nuevo</html>",
                                 hashlib.sha256(b"<html>nuevo</html>").hexdigest(), "OP-test")
    assert copy.state == COPY_OK and copy.path.split("/")[-1] != first.result.file_name
    assert (sandbox("raspi01") / "Informes" / first.result.file_name).read_text(encoding="utf-8") == "anterior"


def test_missing_informes_folder_is_an_error_not_a_silent_success(clean) -> None:
    folder = sandbox("raspi01") / "Informes"
    shutil.rmtree(folder)
    try:
        res = ReportService.generate(ID, [target(PI1)])
        assert res.status == Status.WARNING and res.result.copies[0].state == COPY_ERROR and not res.verified
        assert Path(res.result.local_path).exists()
    finally:
        folder.mkdir()


def test_corrupted_copy_is_rejected_and_leaves_nothing(clean, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_CORRUPT", "1")
    res = ReportService.generate(ID, [target(PI1)])
    copy = res.result.copies[0]
    assert res.status == Status.WARNING and copy.state == COPY_ERROR and "no coincide" in copy.message
    assert informes("raspi01") == []                                   # ni final ni .part


def test_resend_delivers_an_existing_report_to_a_device_that_was_pending(clean) -> None:
    log(device="raspi01")
    first = ReportService.generate(ID, [target(PI1, connected=False)])
    assert first.status == Status.WARNING and first.result.copies[0].state == COPY_PENDING
    again = ReportService.resend(ID, [target(PI1)], first.result.local_path)
    assert again.status == Status.OK and again.verified and again.result.copies[0].state == COPY_OK
    assert [f.name for f in informes("raspi01")] == [first.result.file_name]
    missing = ReportService.resend(ID, [target(PI1)], str(get_reports_dir() / "no-existe.html"))
    assert missing.status == Status.ERROR and not missing.executed


def test_scope_session_versus_student_and_other_students(clean) -> None:
    mine = log()
    old = log(session="S-OTRA")
    other = log(student="Otro")
    entries = [e["operation_id"] for e in select_entries(EvidenceLog.read_all(), ID, SCOPE_SESSION)]
    assert entries == [mine]
    both = [e["operation_id"] for e in select_entries(EvidenceLog.read_all(), ID, SCOPE_STUDENT)]
    assert both == [mine, old] and other not in both
    log(action_id=30)                                                  # el propio informe no se cuenta a sí mismo
    assert len(select_entries(EvidenceLog.read_all(), ID, SCOPE_STUDENT)) == 2


def test_invalid_identity_and_scope(clean) -> None:
    bad = StudentIdentity("X", "G", "../mal", True, "S")
    assert ReportService.generate(bad, [target(PI1)]).executed is False
    res = ReportService.generate(ID, [target(PI1)], scope="otro")
    assert res.status == Status.ERROR and not res.executed


def test_html_escapes_untrusted_text_and_uses_only_token_colors(clean) -> None:
    log(source='<script>alert("x")</script>', details={"tipo": "respaldo", "respaldo": "<b>r</b>", "archivos": 3})
    res = ReportService.generate(ID, [])
    text = Path(res.result.local_path).read_text(encoding="utf-8")
    assert "<script" not in text.lower().replace("<script>alert", "X") or "&lt;script&gt;" in text
    assert "&lt;script&gt;" in text and "<b>r</b>" not in text and "&lt;b&gt;r&lt;/b&gt;" in text
    allowed = {c.lower() for p in (tokens.LIGHT_PALETTE, tokens.DARK_PALETTE) for c in vars(p).values()}
    used = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b", text)}
    assert used and used <= allowed
    assert "password" not in text.lower() and "http://" not in text and "https://" not in text and "<script" not in text.replace("&lt;script&gt;", "")


def test_state_is_never_color_only() -> None:
    from komodo.services.report_service import _badge
    assert "✔" in _badge("verificada") and "✖" in _badge("error") and "▲" in _badge("ejecutada (sin verificar)")


def test_small_helpers() -> None:
    assert human_bytes(512) == "512 B" and human_bytes(2048) == "2.0 KB" and human_bytes(None) == "—"
    assert safe_report_name("J/../S 1", "20261203-101500") == "informe_J____S_1_20261203-101500.html"
