"""Acción 31 (ruta revelada en BOSGAME) de extremo a extremo contra dev_lab + validador de rutas."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading

import pytest

from komodo.core.results import ErrorCode, Status
from komodo.core.tasks import CancelToken
from komodo.core.validators import validate_reveal_path
from komodo.services.file_models import Collision, FileOutcome
from komodo.services.reveal_service import RevealService
from komodo.services.transfer_metrics import TransferMonitor, TransferState
from tests.devlab_common import BASES, ID, PI1, WIN, populate, sandbox, start_lab, stop_lab
from tools.dev_lab.server import SANDBOX_DIR

FOLDER = r"D:\Entrega docente\Prueba final"


def reveal_root():
    return SANDBOX_DIR / "bossgame" / "_reveal"


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    manager = start_lab(tmp_path_factory, [PI1, WIN])
    yield manager
    stop_lab(manager)


@pytest.fixture()
def revealed(lab):
    base = reveal_root() / "D" / "Entrega docente" / "Prueba final"
    shutil.rmtree(reveal_root(), ignore_errors=True)
    populate(base, {"examen resuelto.txt": b"respuesta " * 5000, "datos.bin": bytes(range(256)) * 400, "vacio.txt": b""})
    (base / "subcarpeta").mkdir()
    yield base
    shutil.rmtree(reveal_root(), ignore_errors=True)
    shutil.rmtree(sandbox("bossgame") / "actividad_prueba", ignore_errors=True)


@pytest.fixture()
def local_base(tmp_path):
    (tmp_path / "local" / ID.student_id).mkdir(parents=True)
    return str(tmp_path / "local")


def download(name, local_base, **kw):
    return RevealService.download(WIN, ID.student_id, BASES["bossgame"], kw.pop("folder", FOLDER), name, local_base, **kw)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------- validador


@pytest.mark.parametrize("text, expected", [
    (r"D:\Entrega docente\Prueba final", r"D:\Entrega docente\Prueba final"),
    ("d:/Entrega docente/Prueba final/", r"D:\Entrega docente\Prueba final"),
    (r'"E:\Con  dos espacios\x"', r"E:\Con  dos espacios\x"),
    ("  D:\\  ", "D:\\"),
])
def test_reveal_path_accepts_and_normalizes(text, expected) -> None:
    ok, msg, path = validate_reveal_path(text)
    assert ok, msg
    assert path == expected


@pytest.mark.parametrize("text", [
    "", "   ", r"\\servidor\recurso", r"\\?\C:\x", "//servidor/x", "relativa\\ruta", "D:sin-barra", r"D:\a\..\b",
    r"D:\a\b*", r"D:\a?b", "D:\\a\nb", r"D:\a\b:flujo", r"D:\termina \x", "C:\\" + "x" * 300,
])
def test_reveal_path_rejects_dangerous_or_malformed(text) -> None:
    ok, msg, path = validate_reveal_path(text)
    assert not ok and msg and path == ""


# ---------------------------------------------------------------------------- listar


def test_listing_is_read_only_and_accepts_spaces(revealed) -> None:
    before = sorted(str(p.relative_to(revealed)) for p in revealed.rglob("*"))
    res = RevealService.list_folder(WIN, FOLDER)
    assert res.status == Status.OK and res.verified
    names = {e.name: e for e in res.result.entries}
    assert set(names) == {"examen resuelto.txt", "datos.bin", "vacio.txt", "subcarpeta"}
    assert names["datos.bin"].size_b == 256 * 400 and names["subcarpeta"].kind.value == "folder"
    assert sorted(str(p.relative_to(revealed)) for p in revealed.rglob("*")) == before


def test_nonexistent_not_a_folder_and_no_permission_have_clear_messages(revealed) -> None:
    missing = RevealService.list_folder(WIN, r"D:\No existe\aqui")
    assert missing.error.code == ErrorCode.INVALID_INPUT and "no existe" in missing.error.user_message
    file_path = RevealService.list_folder(WIN, FOLDER + r"\datos.bin")
    assert file_path.error.code == ErrorCode.INVALID_INPUT and "archivo, no una carpeta" in file_path.error.user_message
    (reveal_root() / "D" / "Privado SinPermiso").mkdir(parents=True)
    denied = RevealService.list_folder(WIN, r"D:\Privado SinPermiso")
    assert denied.error.code == ErrorCode.PERMISSION_DENIED and "negó el permiso" in denied.error.user_message
    assert denied.error.next_step


def test_only_the_authorized_device_can_use_the_reveal_exception(revealed) -> None:
    res = RevealService.list_folder(PI1, FOLDER)
    assert res.status == Status.ERROR and not res.executed and "autorizado" in res.error.user_message
    dl = RevealService.download(PI1, ID.student_id, BASES["raspi01"], FOLDER, "datos.bin", "/tmp")
    assert dl.status == Status.ERROR and not dl.executed


def test_invalid_syntax_is_rejected_before_touching_the_device() -> None:
    res = RevealService.list_folder(WIN, r"\\atacante\share")
    assert res.error.code == ErrorCode.INVALID_INPUT and not res.executed


# ---------------------------------------------------------------------------- descargar


def test_download_verifies_hash_keeps_original_and_records_everything(revealed, local_base) -> None:
    data = (revealed / "examen resuelto.txt").read_bytes()
    monitor = TransferMonitor()
    res = download("examen resuelto.txt", local_base, monitor=monitor, session_id=ID.session_id)
    out = res.result
    assert res.status == Status.OK and res.executed and res.verified, res.error
    got = os.path.join(local_base, ID.student_id, "Recuperados", "examen resuelto.txt")
    assert open(got, "rb").read() == data
    assert out.direction == "reveal" and out.verified and out.original_kept is True
    assert out.sha_source == out.sha_destination == sha(data) and out.size_b == len(data) == out.bytes_done
    assert out.origin_folder == FOLDER and out.source.endswith(r"Prueba final\examen resuelto.txt")
    assert (revealed / "examen resuelto.txt").read_bytes() == data                       # original conservado
    assert out.transfer_s > 0 and out.verify_s >= 0 and out.connect_s >= 0 and out.speed_avg_bps
    assert monitor.snapshot().state == TransferState.COMPLETED
    assert not [p for p in os.listdir(os.path.dirname(got)) if p.startswith(".komodo-")]
    log = (sandbox("bossgame") / "actividad.csv").read_text(encoding="utf-8")
    assert "Recuperar desde ruta revelada" in log and sha(data) in log and str(len(data)) in log


def test_empty_file_is_downloaded_without_dividing_by_zero(revealed, local_base) -> None:
    res = download("vacio.txt", local_base)
    assert res.status == Status.OK and res.result.size_b == 0 and res.result.verified
    assert res.result.sha_destination == sha(b"")


def test_collision_asks_then_renames_or_overwrites(revealed, local_base) -> None:
    assert download("datos.bin", local_base).status == Status.OK
    ask = download("datos.bin", local_base)
    assert ask.result.outcome == FileOutcome.NEEDS_DECISION and not ask.executed
    renamed = download("datos.bin", local_base, collision=Collision.RENAME)
    assert renamed.result.final_name == "datos (1).bin" and renamed.result.verified
    over = download("datos.bin", local_base, collision=Collision.OVERWRITE)
    assert over.result.overwritten and over.result.verified


def test_links_and_folders_are_not_downloaded(revealed, local_base, tmp_path) -> None:
    secret = tmp_path / "secreto.txt"
    secret.write_text("fuera de la ruta revelada")
    (revealed / "atajo.txt").symlink_to(secret)
    link = download("atajo.txt", local_base)
    assert link.status == Status.ERROR and "enlace" in link.error.user_message and not link.executed
    folder = download("subcarpeta", local_base)
    assert folder.status == Status.ERROR and "carpeta" in folder.error.user_message
    assert not os.listdir(os.path.join(local_base, ID.student_id, "Recuperados")) if os.path.isdir(
        os.path.join(local_base, ID.student_id, "Recuperados")) else True


def test_missing_file_and_missing_folder_and_no_permission_on_download(revealed, local_base) -> None:
    assert "no está en esa carpeta" in download("fantasma.txt", local_base).error.user_message
    assert "no existe" in download("datos.bin", local_base, folder=r"D:\Otra\carpeta").error.user_message
    (reveal_root() / "D" / "Cerrada SinPermiso").mkdir(parents=True)
    res = download("x.txt", local_base, folder=r"D:\Cerrada SinPermiso")
    assert res.error.code == ErrorCode.PERMISSION_DENIED


def test_corruption_in_transit_is_detected_and_leaves_nothing(revealed, local_base, monkeypatch) -> None:
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_CORRUPT", "1")
    res = download("datos.bin", local_base)
    assert res.status == Status.ERROR and res.result.outcome == FileOutcome.INTEGRITY_FAILED and not res.verified
    rec = os.path.join(local_base, ID.student_id, "Recuperados")
    assert not os.path.exists(os.path.join(rec, "datos.bin")) and not [p for p in os.listdir(rec) if p.startswith(".komodo-")]


def test_cancel_discards_the_partial_file(revealed, local_base, monkeypatch) -> None:
    monkeypatch.setenv("DEVLAB_SFTP_DELAY", "0.02")
    token = CancelToken()
    (revealed / "grande.bin").write_bytes(os.urandom(3_000_000))
    timer = threading.Timer(0.6, token.cancel)
    timer.start()
    res = download("grande.bin", local_base, cancel_token=token)
    timer.cancel()
    assert res.status == Status.CANCELLED
    rec = os.path.join(local_base, ID.student_id, "Recuperados")
    assert os.listdir(rec) == []


def test_missing_local_student_folder_is_explained(revealed, tmp_path) -> None:
    res = download("datos.bin", str(tmp_path / "no-hay"))
    assert res.status == Status.ERROR and "carpeta local" in res.error.user_message and not res.executed
