"""Acción 29: historial remoto con pendientes y sincronización sin duplicar, contra dev_lab (SSH + SFTP reales)."""

from __future__ import annotations

import shutil
import time

import pytest

from komodo.core.results import ErrorCode, OperationResult, Status
from komodo.services import activity_log
from komodo.services.evidence_details import details_of
from komodo.services.evidence_log import EvidenceLog
from komodo.services.file_ops_service import FileOpsService
from komodo.services.folder_service import FolderService
from komodo.services.history_service import (
    HistoryFilter,
    HistoryRecord,
    HistoryService,
    PendingStore,
    SyncResult,
    action_id_of,
    apply_filter,
    entry_to_row,
    parse_remote_csv,
    result_label,
)
from komodo.services.session_manager import SessionManager
from tests.devlab_common import (
    BASES,
    ID,
    PI1,
    PI2,
    WIN,
    Space,
    connect,
    sandbox,
    start_lab,
    stop_lab,
)


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    manager = start_lab(tmp_path_factory, [PI1, WIN])
    yield manager
    stop_lab(manager)


@pytest.fixture()
def clean(lab):
    """Historial local y pendientes vacíos; actividad.csv remoto con solo la cabecera."""
    from komodo.config.paths import get_history_file, get_history_pending_file

    for path in (get_history_file(), get_history_pending_file()):
        path.unlink(missing_ok=True)
    header = (sandbox("raspi01") / "actividad.csv").read_text(encoding="utf-8").splitlines()[0] + "\n"
    for dev in ("raspi01", "bossgame"):
        (sandbox(dev) / "actividad.csv").write_text(header, encoding="utf-8")
    yield
    for path in (get_history_file(), get_history_pending_file()):
        path.unlink(missing_ok=True)


def remote_ids(dev: str) -> list[str]:
    return [r.operation_id for r in parse_remote_csv((sandbox(dev) / "actividad.csv").read_text(encoding="utf-8"))]


def op(action_id=22, device="raspi01", status=Status.OK, executed=True, verified=True, student=ID.student_id,
       source="a,b.txt", details=None) -> OperationResult:
    res = OperationResult(operation_id=f"OP-{time.time_ns()}", action_id=action_id, target=device, status=status,
                          executed=executed, verified=verified, started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    EvidenceLog.record_operation(res, ID.session_id, student, source, f"Archivos/{device}", device_id=device,
                                 details=details or {"tipo": "transferencia", "archivo": "a,b.txt", "verificado": verified})
    return res


def queue(res: OperationResult, device_id: str = "raspi01") -> None:
    entry = [e for e in EvidenceLog.read_all() if e["operation_id"] == res.operation_id][0]
    assert HistoryService.queue(entry, device_id)


def sync(dev=PI1):
    return HistoryService.sync_device(dev, ID.student_id, BASES[dev.id])


def test_result_labels_separate_executed_from_verified() -> None:
    assert result_label("ok", True, True) == "verificada"
    assert result_label("ok", True, False) == "ejecutada (sin verificar)"
    assert result_label("error", True, False) == "error" and result_label("error", False, False) == "no ejecutada"
    assert result_label("cancelled", True, False) == "cancelada" and result_label("warning", True, False) == "advertencia"
    assert action_id_of("22 Enviar archivo") == 22 and action_id_of("Crear subcarpeta") == 21 and action_id_of("raro") is None


@pytest.mark.parametrize("kind", ["local", "remote"])
def test_only_actions_that_act_on_a_device_are_queued(clean, kind) -> None:
    local_only = op(action_id=14)
    entry = [e for e in EvidenceLog.read_all() if e["operation_id"] == local_only.operation_id][0]
    assert not HistoryService.queue(entry, "raspi01") and PendingStore.count() == 0
    assert not HistoryService.queue({**entry, "action_id": 22}, "")          # sin equipo no hay dónde anotar
    queue(op(action_id=22))
    assert PendingStore.count("raspi01") == 1


def test_sync_writes_pending_operations_and_confirms_them(clean) -> None:
    a, b = op(action_id=22), op(action_id=23, status=Status.ERROR, verified=False)
    queue(a)
    queue(b)
    res = sync()
    assert res.status == Status.OK and res.verified and set(res.result.appended) == {a.operation_id, b.operation_id}
    assert set(remote_ids("raspi01")) == {a.operation_id, b.operation_id} and PendingStore.count() == 0
    text = (sandbox("raspi01") / "actividad.csv").read_text(encoding="utf-8")
    assert "verificada" in text and '"a,b.txt"' in text and "error" in text and ID.session_id in text


def test_sync_is_idempotent_and_never_duplicates(clean) -> None:
    a = op()
    queue(a)
    assert sync().status == Status.OK
    queue(a)                                         # se vuelve a marcar pendiente por error
    again = sync()
    assert again.result.appended == [] and again.result.already == [a.operation_id]
    assert remote_ids("raspi01").count(a.operation_id) == 1 and PendingStore.count() == 0
    assert sync().executed is False                  # sin pendientes no se toca el equipo


def test_a_row_the_service_already_wrote_is_not_duplicated(clean) -> None:
    space = Space()
    try:
        name, _path = space.make(PI1)
        res = FileOpsService.create_folder(PI1, ID.student_id, BASES["raspi01"], [], name + "-b", ID.session_id)
        assert res.status == Status.OK and res.operation_id in remote_ids("raspi01")   # la acción 21 ya anota su fila
        EvidenceLog.record_operation(res, ID.session_id, ID.student_id, "cliente", "x", device_id="raspi01",
                                     details=details_of(res.result))
        queue(res)
        out = sync()
        assert out.result.already == [res.operation_id] and out.result.appended == []
        assert remote_ids("raspi01").count(res.operation_id) == 1
    finally:
        space.cleanup()
        shutil.rmtree(sandbox("raspi01") / (name + "-b"), ignore_errors=True)


def test_unreachable_device_keeps_pending_and_syncs_later(clean) -> None:
    pending = op(device="raspi02")
    queue(pending, "raspi02")
    first = sync(PI2)                                  # raspi02 no tiene sesión
    assert first.status == Status.ERROR and first.error.code == ErrorCode.NO_SESSION
    assert first.result.remaining == 1 and PendingStore.for_device("raspi02") == [pending.operation_id]
    connect(PI2)
    assert FolderService.prepare_remote_device(PI2, ID).status == Status.OK
    try:
        second = sync(PI2)
        assert second.status == Status.OK and second.result.appended == [pending.operation_id]
        assert PendingStore.count("raspi02") == 0 and pending.operation_id in remote_ids("raspi02")
    finally:
        SessionManager.instance().disconnect("raspi02")
        shutil.rmtree(sandbox("raspi02"), ignore_errors=True)


def test_missing_or_unsafe_csv_leaves_the_operation_pending(clean, tmp_path) -> None:
    csv_path = sandbox("raspi01") / "actividad.csv"
    saved = csv_path.read_text(encoding="utf-8")
    pending = op()
    queue(pending)
    try:
        csv_path.unlink()
        missing = sync()
        assert missing.status == Status.ERROR and "actividad.csv" in missing.error.user_message
        assert PendingStore.count("raspi01") == 1
        outside = tmp_path / "fuera.csv"
        outside.write_text("no tocar\n")
        csv_path.symlink_to(outside)
        link = sync()
        assert link.status == Status.ERROR and outside.read_text() == "no tocar\n"       # no escribe a través de enlaces
        assert PendingStore.count("raspi01") == 1
    finally:
        csv_path.unlink(missing_ok=True)
        csv_path.write_text(saved, encoding="utf-8")
    assert sync().status == Status.OK and pending.operation_id in remote_ids("raspi01")


def test_other_students_operations_are_not_written_into_this_students_folder(clean) -> None:
    mine, other = op(), op(student="OtroEstudiante")
    queue(mine)
    queue(other)
    res = sync()
    assert res.result.appended == [mine.operation_id] and res.result.remaining == 1
    assert other.operation_id not in remote_ids("raspi01") and PendingStore.count("raspi01") == 1


def test_csv_without_trailing_newline_is_repaired_before_appending(clean) -> None:
    path = sandbox("raspi01") / "actividad.csv"
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
    res = op()
    queue(res)
    assert sync().status == Status.OK and res.operation_id in remote_ids("raspi01")


def test_windows_device_history(clean) -> None:
    res = op(device="bossgame", action_id=31)
    queue(res, "bossgame")
    out = sync(WIN)
    assert out.status == Status.OK and res.operation_id in remote_ids("bossgame")


def test_remote_history_can_be_read_and_filtered(clean) -> None:
    ok, bad = op(action_id=22), op(action_id=28, status=Status.ERROR, verified=False)
    queue(ok)
    queue(bad)
    sync()
    out = HistoryService.read_remote(PI1, ID.student_id, BASES["raspi01"], HistoryFilter(result="error"))
    assert out.status == Status.OK and [r.operation_id for r in out.result] == [bad.operation_id]
    only22 = HistoryService.read_remote(PI1, ID.student_id, BASES["raspi01"], HistoryFilter(action_id=22))
    assert [r.operation_id for r in only22.result] == [ok.operation_id] and only22.result[0].origin == "equipo"


def test_local_query_filters_and_pending_state(clean) -> None:
    a, b = op(action_id=22), op(action_id=14, device="bossgame")
    queue(a)
    rows = HistoryService.query_local()
    states = {r.operation_id: r.sync for r in rows}
    assert states[a.operation_id] == "pendiente" and states[b.operation_id] == "solo local"
    assert [r.operation_id for r in HistoryService.query_local(HistoryFilter(only_pending=True))] == [a.operation_id]
    assert [r.operation_id for r in HistoryService.query_local(HistoryFilter(device="BOSSGAME"))] == [b.operation_id]
    assert HistoryService.query_local(HistoryFilter(text="no-existe")) == []
    today = time.strftime("%Y-%m-%d")
    assert len(HistoryService.query_local(HistoryFilter(date_from=today, date_to=today))) == 2
    assert HistoryService.query_local(HistoryFilter(date_from="2999-01-01")) == []
    sync()
    assert {r.operation_id: r.sync for r in HistoryService.query_local()}[a.operation_id] == "en el equipo"


def test_apply_filter_is_pure_and_case_insensitive() -> None:
    rows = [HistoryRecord("1", device="Raspi01", result="verificada", action="22 Enviar", timestamp="2026-12-01T10:00:00"),
            HistoryRecord("2", device="bossgame", result="error", action="23 Descargar", timestamp="2026-12-02T10:00:00")]
    assert [r.operation_id for r in apply_filter(rows, HistoryFilter(device="raspi01"))] == ["1"]
    assert [r.operation_id for r in apply_filter(rows, HistoryFilter(text="DESCARGAR"))] == ["2"]
    assert [r.operation_id for r in apply_filter(rows, HistoryFilter(date_from="2026-12-02"))] == ["2"]
    assert apply_filter(rows, HistoryFilter()) == rows


def test_row_roundtrip_escapes_commas_quotes_and_hides_secrets() -> None:
    entry = {"session_id": "S", "operation_id": "OP-1", "student_id": "J", "device": "raspi01",
             "timestamp": "2026-12-01T10:00:00-0500", "timezone": "-0500", "action_id": 22, "action_name": "Enviar archivo",
             "source": 'a,"b".txt', "destination": "d", "status": "ok", "executed": True, "verified": True,
             "error": None, "details": {"archivo": "x,y", "password": "secreta"}, "evidence_ref": ""}
    row = entry_to_row(entry)
    assert row.count("\n") == 1 and "secreta" not in row
    parsed = parse_remote_csv("id_sesion,id_operacion,estudiante,equipo,fecha_hora,zona_horaria,accion,origen,destino,resultado,error,evidencia\n" + row)
    assert len(parsed) == 1 and parsed[0].source == 'a,"b".txt' and parsed[0].result == "verificada" and parsed[0].action_id == 22


def test_sync_result_type() -> None:
    assert SyncResult(device="x").remaining == 0 and activity_log.CSV_FILE == "actividad.csv"
