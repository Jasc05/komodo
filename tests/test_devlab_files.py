"""Acciones 21 a 25 de extremo a extremo: SSH + SFTP reales contra dev_lab, en Linux y en Windows simulados."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from komodo.config.constants import REMOTE_BASE_LINUX, REMOTE_BASE_WINDOWS
from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Credentials, Device, OSKind, StudentIdentity
from komodo.core.results import ErrorCode, Status
from komodo.core.tasks import CancelToken
from komodo.services.backup_service import BACKUP_FOLDER, BackupService
from komodo.services.file_models import Collision, FileOutcome
from komodo.services.file_ops_service import FileOpsService
from komodo.services.folder_service import FolderService
from komodo.services.host_keys import HostKeyManager
from komodo.services.session_manager import SessionManager
from komodo.services.transfer_metrics import TransferMonitor, TransferState
from komodo.services.transfer_service import TransferService
from tools.dev_lab.server import DEV_PASSWORD, SANDBOX_DIR, DevLabManager

WIN = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
PI1 = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)
PI2 = Device(id="raspi02", name="raspi02", ip="127.0.0.1", port=2203, os_kind=OSKind.LINUX)  # sin sesión
ID = StudentIdentity("Javier Sánchez", "2GS231", "JSanchez", True, "S-FILES-1")
BASES = {"raspi01": REMOTE_BASE_LINUX, "bossgame": REMOTE_BASE_WINDOWS}
BOTH = pytest.mark.parametrize("dev", [PI1, WIN], ids=["linux", "windows"])


def _connect(dev: Device) -> None:
    creds = Credentials("adminlab", DEV_PASSWORD)
    res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    if res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    assert res.status == Status.OK


def _sandbox(target: str) -> Path:
    base = SANDBOX_DIR / target
    return (base if base.exists() else Path(tempfile.gettempdir()) / "komodo_sandbox" / target) / "JSanchez"


@pytest.fixture(scope="module")
def lab(tmp_path_factory: pytest.TempPathFactory):
    set_custom_data_dir(tmp_path_factory.mktemp("devlab_files"))
    manager = DevLabManager()
    manager.start()
    time.sleep(0.5)
    for dev in (WIN, PI1):
        _connect(dev)
        assert FolderService.prepare_remote_device(dev, ID).status == Status.OK
        backups = _sandbox(dev.id) / BACKUP_FOLDER
        for old in backups.glob("*"):
            shutil.rmtree(old, ignore_errors=True)
    yield manager
    SessionManager.instance().disconnect_all()
    manager.stop()


@pytest.fixture()
def space(lab, request):
    """Subcarpeta propia de la prueba (nombre único) en el espacio del estudiante; se borra al terminar."""
    made: list[Path] = []

    def make(dev: Device) -> tuple[str, Path]:
        name = f"t{uuid.uuid4().hex[:8]}"
        res = FileOpsService.create_folder(dev, "JSanchez", BASES[dev.id], [], name)
        assert res.status == Status.OK, res.error
        path = _sandbox(dev.id) / name
        made.append(path)
        return name, path

    yield make
    for path in made:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture()
def local_file(tmp_path: Path):
    def make(content: bytes, name: str = "datos de prueba.bin") -> Path:
        path = tmp_path / name
        path.write_bytes(content)
        return path

    return make


@pytest.fixture()
def local_base(tmp_path: Path) -> Path:
    base = tmp_path / "local"
    (base / "JSanchez").mkdir(parents=True)
    return base


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def leftovers(folder: Path) -> list[str]:
    return [p.name for p in folder.rglob(".komodo-*")]


# ----------------------------------------------------------------------------- 21


@BOTH
def test_create_folder_creates_confirms_and_reports_existing(lab, dev) -> None:
    name = f"c{uuid.uuid4().hex[:8]}"
    path = _sandbox(dev.id) / name
    try:
        res = FileOpsService.create_folder(dev, "JSanchez", BASES[dev.id], [], name)
        assert res.status == Status.OK and res.executed and res.verified
        assert res.result.created and res.result.confirmed and path.is_dir()
        (path / "dato.txt").write_text("no borrar")
        again = FileOpsService.create_folder(dev, "JSanchez", BASES[dev.id], [], name)
        assert again.status == Status.WARNING and again.result.existed and not again.result.created
        assert (path / "dato.txt").read_text() == "no borrar"       # no se borró contenido
        nested = FileOpsService.create_folder(dev, "JSanchez", BASES[dev.id], [name], "interna")
        assert nested.status == Status.OK and (path / "interna").is_dir()
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.mark.parametrize("bad", ["", "..", ".", "a/b", "a\\b", "CON", "x:y", "fin."])
def test_create_folder_rejects_invalid_names_before_any_command(lab, bad: str) -> None:
    res = FileOpsService.create_folder(PI1, "JSanchez", REMOTE_BASE_LINUX, [], bad)
    assert res.status == Status.ERROR and not res.executed
    assert res.error.code == ErrorCode.INVALID_INPUT


def test_create_folder_refuses_when_a_file_has_that_name(lab, space) -> None:
    folder, path = space(PI1)
    (path / "ocupado").write_text("soy un archivo")
    res = FileOpsService.create_folder(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "ocupado")
    assert res.status == Status.ERROR and "archivo" in res.error.user_message
    assert (path / "ocupado").read_text() == "soy un archivo"


def test_create_folder_cannot_escape_through_a_link(lab, space, tmp_path: Path) -> None:
    folder, path = space(PI1)
    (path / "salida").symlink_to(tmp_path)
    res = FileOpsService.create_folder(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder, "salida"], "dentro")
    assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT
    assert not (tmp_path / "dentro").exists()


def test_create_folder_permission_denied_is_reported(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVLAB_FAULT_FILES_DENIED", "1")
    res = FileOpsService.create_folder(PI1, "JSanchez", REMOTE_BASE_LINUX, [], f"d{uuid.uuid4().hex[:6]}")
    assert res.status == Status.ERROR and res.error.code == ErrorCode.PERMISSION_DENIED and not res.verified


def test_file_actions_without_session_fail_honestly(lab, local_file) -> None:
    res = FileOpsService.create_folder(PI2, "JSanchez", REMOTE_BASE_LINUX, [], "x")
    assert res.error.code == ErrorCode.NO_SESSION and not res.executed
    res = TransferService.send_file(PI2, "JSanchez", REMOTE_BASE_LINUX, [], str(local_file(b"abc")))
    assert res.error.code == ErrorCode.NO_SESSION and not res.executed


# ----------------------------------------------------------------------------- 22


@BOTH
def test_send_file_verifies_sha256_and_reports_indicators(lab, space, local_file, dev) -> None:
    folder, path = space(dev)
    data = b"KOMODO" * 200_000
    src = local_file(data)
    monitor = TransferMonitor()
    res = TransferService.send_file(dev, "JSanchez", BASES[dev.id], [folder], str(src), monitor=monitor,
                                    session_id="S-FILES-1")
    assert res.status == Status.OK and res.executed and res.verified, res.error
    out = res.result
    assert out.outcome == FileOutcome.COMPLETED and out.verified
    assert out.sha_source == out.sha_destination == sha(data)
    assert (path / src.name).read_bytes() == data and not leftovers(path)
    assert out.size_b == out.bytes_done == len(data)
    assert out.speed_avg_bps and out.transfer_s > 0 and out.verify_s >= 0
    snap = monitor.snapshot()
    assert snap.state == TransferState.COMPLETED and snap.percent == 100.0 and snap.eta_s == 0.0
    assert out.remote_logged
    csv = (_sandbox(dev.id) / "actividad.csv").read_text(encoding="utf-8")
    assert res.operation_id in csv and "Enviar archivo" in csv and sha(data) in csv


def test_send_empty_file_does_not_divide_by_zero(lab, space, local_file) -> None:
    folder, path = space(PI1)
    monitor = TransferMonitor()
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(local_file(b"", "vacio.txt")),
                                    monitor=monitor)
    assert res.status == Status.OK and res.verified
    assert (path / "vacio.txt").read_bytes() == b""
    assert monitor.snapshot().percent == 100.0


def test_send_existing_name_asks_then_renames_or_overwrites(lab, space, local_file) -> None:
    folder, path = space(PI1)
    src = local_file(b"version uno", "informe.txt")
    assert TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(src)).verified
    src.write_bytes(b"version dos")
    ask = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(src))
    assert ask.result.outcome == FileOutcome.NEEDS_DECISION and not ask.executed
    assert ask.result.suggested_name == "informe (1).txt" and ask.result.existing.size_b == len(b"version uno")
    assert (path / "informe.txt").read_bytes() == b"version uno"               # nada cambió
    renamed = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(src),
                                        collision=Collision.RENAME)
    assert renamed.verified and renamed.result.final_name == "informe (1).txt" and renamed.result.renamed
    assert (path / "informe.txt").read_bytes() == b"version uno"
    assert (path / "informe (1).txt").read_bytes() == b"version dos"
    src.write_bytes(b"version tres")
    over = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(src),
                                     collision=Collision.OVERWRITE)
    assert over.verified and over.result.overwritten
    assert (path / "informe.txt").read_bytes() == b"version tres" and not leftovers(path)


def test_send_detects_corruption_and_leaves_nothing(lab, space, local_file, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_CORRUPT", "1")
    monitor = TransferMonitor()
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(local_file(b"importante" * 1000)),
                                    monitor=monitor)
    assert res.status == Status.ERROR and not res.verified
    assert res.result.outcome == FileOutcome.INTEGRITY_FAILED and "no coincide" in res.error.user_message
    assert res.result.sha_source != res.result.sha_destination
    assert not list(path.iterdir())                       # ni archivo final ni temporal
    assert monitor.snapshot().state == TransferState.ERROR


def test_send_reports_permission_denied_and_full_disk(lab, space, local_file, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_DENIED", "1")
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(local_file(b"abc")))
    assert res.status == Status.ERROR and res.error.code == ErrorCode.PERMISSION_DENIED
    monkeypatch.delenv("DEVLAB_FAULT_SFTP_DENIED")
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_FULL", "1")
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(local_file(b"z" * 500_000)))
    assert res.status == Status.ERROR and not res.verified and res.result.outcome == FileOutcome.FAILED
    assert not list(path.iterdir())


def test_send_can_be_cancelled_and_cleans_up(lab, space, local_file, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    monkeypatch.setenv("DEVLAB_SFTP_DELAY", "0.02")
    token = CancelToken()
    monitor = TransferMonitor()
    threading.Timer(0.6, token.cancel).start()
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], str(local_file(b"c" * 4_000_000)),
                                    monitor=monitor, cancel_token=token)
    assert res.status == Status.CANCELLED and res.result.outcome == FileOutcome.CANCELLED
    assert monitor.snapshot().state == TransferState.CANCELLED
    assert 0 < res.result.bytes_done < 4_000_000 and not list(path.iterdir())


def test_send_validates_the_local_file(lab, tmp_path: Path) -> None:
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [], str(tmp_path / "no_existe.bin"))
    assert res.status == Status.ERROR and not res.executed and "no existe" in res.error.user_message
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [], str(tmp_path))
    assert res.status == Status.ERROR and not res.executed


def test_send_does_not_follow_a_link_out_of_the_space(lab, space, local_file, tmp_path: Path) -> None:
    folder, path = space(PI1)
    outside = tmp_path / "fuera"
    outside.mkdir()
    (path / "salida").symlink_to(outside)
    res = TransferService.send_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder, "salida"], str(local_file(b"hola")))
    assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT
    assert not list(outside.iterdir())


# ----------------------------------------------------------------------------- 23


@BOTH
def test_receive_file_verifies_and_never_leaves_partial_files(lab, space, local_base, dev) -> None:
    folder, path = space(dev)
    data = b"descarga" * 50_000
    (path / "grande.bin").write_bytes(data)
    monitor = TransferMonitor()
    res = TransferService.receive_file(dev, "JSanchez", BASES[dev.id], [folder], "grande.bin", str(local_base),
                                       monitor=monitor)
    assert res.status == Status.OK and res.verified, res.error
    out = res.result
    dest = local_base / "JSanchez" / "Recuperados" / "grande.bin"
    assert dest.read_bytes() == data and out.sha_source == out.sha_destination == sha(data)
    assert not list((local_base / "JSanchez" / "Recuperados").glob(".komodo-*"))
    assert monitor.snapshot().state == TransferState.COMPLETED and out.remote_logged
    assert "Descargar archivo" in (_sandbox(dev.id) / "actividad.csv").read_text(encoding="utf-8")


def test_receive_collision_flow(lab, space, local_base) -> None:
    folder, path = space(PI1)
    (path / "nota.txt").write_bytes(b"remota")
    rec = local_base / "JSanchez" / "Recuperados"
    rec.mkdir()
    (rec / "nota.txt").write_bytes(b"local previa")
    ask = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "nota.txt", str(local_base))
    assert ask.result.outcome == FileOutcome.NEEDS_DECISION and (rec / "nota.txt").read_bytes() == b"local previa"
    ren = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "nota.txt", str(local_base),
                                       collision=Collision.RENAME)
    assert ren.verified and (rec / "nota (1).txt").read_bytes() == b"remota"
    ovw = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "nota.txt", str(local_base),
                                       collision=Collision.OVERWRITE)
    assert ovw.verified and (rec / "nota.txt").read_bytes() == b"remota"


def test_receive_corruption_discards_the_partial_file(lab, space, local_base, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    (path / "dato.bin").write_bytes(b"integro" * 1000)
    monkeypatch.setenv("DEVLAB_FAULT_SFTP_CORRUPT", "1")
    res = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "dato.bin", str(local_base))
    assert res.status == Status.ERROR and res.result.outcome == FileOutcome.INTEGRITY_FAILED and not res.verified
    assert not any((local_base / "JSanchez" / "Recuperados").glob("*"))      # ni final ni .part


def test_receive_cancel_leaves_no_incomplete_file(lab, space, local_base, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    (path / "lento.bin").write_bytes(b"s" * 4_000_000)
    monkeypatch.setenv("DEVLAB_SFTP_DELAY", "0.02")
    token = CancelToken()
    threading.Timer(0.6, token.cancel).start()
    res = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "lento.bin", str(local_base),
                                       cancel_token=token)
    assert res.status == Status.CANCELLED and not any((local_base / "JSanchez" / "Recuperados").glob("*"))


def test_receive_rejects_links_folders_missing_files_and_missing_local_folder(lab, space, local_base, tmp_path) -> None:
    folder, path = space(PI1)
    (tmp_path / "secreto.txt").write_text("fuera")
    (path / "enlace.txt").symlink_to(tmp_path / "secreto.txt")
    (path / "carpeta").mkdir()
    for name in ("enlace.txt", "carpeta", "no_existe.txt"):
        res = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], name, str(local_base))
        assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT, name
    res = TransferService.receive_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "enlace.txt",
                                       str(tmp_path / "sin_carpeta"))
    assert res.status == Status.ERROR and not res.executed
    assert not any((local_base / "JSanchez" / "Recuperados").glob("*"))


# ----------------------------------------------------------------------------- 24


@BOTH
def test_copy_file_keeps_original_and_verifies_copy(lab, space, dev) -> None:
    folder, path = space(dev)
    (path / "original.txt").write_bytes(b"contenido original")
    res = FileOpsService.copy_file(dev, "JSanchez", BASES[dev.id], [folder], "original.txt")
    assert res.status == Status.OK and res.verified, res.error
    out = res.result
    assert out.outcome == FileOutcome.COMPLETED and out.final_name == "original - copia.txt"
    assert out.original_kept and out.sha_source_before == out.sha_source_after == out.sha_copy
    assert (path / "original.txt").read_bytes() == (path / "original - copia.txt").read_bytes() == b"contenido original"
    assert not leftovers(path)
    assert "Copiar archivo" in (_sandbox(dev.id) / "actividad.csv").read_text(encoding="utf-8")


def test_copy_collisions_ask_rename_overwrite_and_same_file(lab, space) -> None:
    folder, path = space(PI1)
    (path / "a.txt").write_bytes(b"AAA")
    (path / "b.txt").write_bytes(b"BBB")
    same = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "a.txt", dest_name="a.txt")
    assert same.status == Status.ERROR and "mismo archivo" in same.error.user_message
    ask = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "a.txt", dest_name="b.txt")
    assert ask.result.outcome == FileOutcome.NEEDS_DECISION and not ask.executed
    assert ask.result.suggested_name == "b (1).txt" and (path / "b.txt").read_bytes() == b"BBB"
    ren = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "a.txt", dest_name="b.txt",
                                   collision=Collision.RENAME)
    assert ren.verified and (path / "b (1).txt").read_bytes() == b"AAA" and (path / "b.txt").read_bytes() == b"BBB"
    ovw = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "a.txt", dest_name="b.txt",
                                   collision=Collision.OVERWRITE)
    assert ovw.verified and ovw.result.overwritten and (path / "b.txt").read_bytes() == b"AAA"
    assert (path / "a.txt").read_bytes() == b"AAA" and not leftovers(path)


def test_copy_to_another_folder_and_invalid_sources(lab, space, tmp_path) -> None:
    folder, path = space(PI1)
    (path / "dest").mkdir()
    (path / "uno.txt").write_bytes(b"1")
    (path / "carpeta").mkdir()
    (tmp_path / "x").write_text("fuera")
    (path / "enlace").symlink_to(tmp_path / "x")
    ok = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "uno.txt",
                                  dest_relative=[folder, "dest"], dest_name="uno.txt")
    assert ok.verified and (path / "dest" / "uno.txt").read_bytes() == b"1"
    for name in ("carpeta", "enlace", "no_existe"):
        res = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], name)
        assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT, name
    bad = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "uno.txt", dest_name="../fuera.txt")
    assert bad.status == Status.ERROR and not bad.executed
    assert not (path.parent / "fuera.txt").exists()


def test_copy_detects_a_bad_copy_and_removes_it(lab, space, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    (path / "x.bin").write_bytes(b"datos importantes")
    monkeypatch.setenv("DEVLAB_FAULT_COPY_CORRUPT", "1")
    res = FileOpsService.copy_file(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], "x.bin")
    assert res.status == Status.ERROR and res.result.outcome == FileOutcome.INTEGRITY_FAILED and not res.verified
    assert (path / "x.bin").read_bytes() == b"datos importantes"
    assert res.result.original_kept
    assert sorted(p.name for p in path.iterdir()) == ["x.bin"]       # la copia dañada no se deja


# ----------------------------------------------------------------------------- 25


def _make_tree(path: Path) -> None:
    (path / "sub" / "hondo").mkdir(parents=True)
    (path / "a.txt").write_bytes(b"AAAA")
    (path / "sub" / "b.txt").write_bytes(b"BB")
    (path / "sub" / "hondo" / "c con espacio.txt").write_bytes(b"C" * 1000)
    (path / "vacio.txt").write_bytes(b"")


@BOTH
def test_backup_copies_with_manifest_and_matching_hashes(lab, space, dev) -> None:
    folder, path = space(dev)
    _make_tree(path)
    res = BackupService.create_backup(dev, "JSanchez", BASES[dev.id], [folder], session_id="S-FILES-1")
    assert res.status == Status.OK and res.executed and res.verified, res.error
    out = res.result
    assert out.outcome == FileOutcome.COMPLETED and out.manifest_written
    assert sorted(i.path for i in out.items) == ["a.txt", "sub/b.txt", "sub/hondo/c con espacio.txt", "vacio.txt"]
    assert all(i.matches for i in out.items) and out.total_bytes == 1006
    backup = _sandbox(dev.id) / BACKUP_FOLDER / out.backup_name
    assert out.backup_name.startswith(folder + "_")
    assert (backup / "datos" / "sub" / "hondo" / "c con espacio.txt").read_bytes() == b"C" * 1000
    assert (backup / "datos" / "vacio.txt").read_bytes() == b""
    manifest = (backup / "MANIFIESTO.csv").read_text(encoding="utf-8")
    assert "# fecha:" in manifest and "# archivos: 4" in manifest and sha(b"AAAA") in manifest
    assert "ruta,tamano_bytes,sha256_origen,sha256_respaldo,coincide" in manifest
    assert (path / "a.txt").read_bytes() == b"AAAA"                  # el origen no cambia
    assert "Crear respaldo" in (_sandbox(dev.id) / "actividad.csv").read_text(encoding="utf-8")


def test_backup_never_includes_itself_or_links(lab, space, tmp_path) -> None:
    folder, path = space(PI1)
    (path / "dato.txt").write_bytes(b"x")
    (tmp_path / "ajeno.txt").write_text("fuera")
    (path / "enlace.txt").symlink_to(tmp_path / "ajeno.txt")
    first = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [])        # espacio completo
    assert first.status == Status.OK and first.verified
    assert not any(i.path.startswith(BACKUP_FOLDER) for i in first.result.items)
    assert any("Respaldos" in s for s in first.result.skipped)
    second = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [])
    assert not any(BACKUP_FOLDER in i.path for i in second.result.items)               # no incluye al primero
    assert any(f"{folder}/enlace.txt" in s and "enlace" in s for s in second.result.skipped)
    assert not any("ajeno" in i.path for i in second.result.items)
    refused = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [BACKUP_FOLDER])
    assert refused.status == Status.ERROR and not refused.executed


def test_backup_empty_or_missing_folder_creates_nothing(lab, space) -> None:
    folder, path = space(PI1)
    before = sorted(p.name for p in (_sandbox("raspi01") / BACKUP_FOLDER).iterdir())
    empty = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder])
    assert empty.status == Status.ERROR and "no tiene archivos" in empty.error.user_message
    missing = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder, "nada"])
    assert missing.status == Status.ERROR
    assert sorted(p.name for p in (_sandbox("raspi01") / BACKUP_FOLDER).iterdir()) == before


def test_backup_flags_files_that_do_not_match(lab, space, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, path = space(PI1)
    _make_tree(path)
    monkeypatch.setenv("DEVLAB_FAULT_COPY_CORRUPT", "1")
    res = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder])
    assert res.status == Status.ERROR and not res.verified and res.result.outcome == FileOutcome.INTEGRITY_FAILED
    bad = res.result.mismatches
    assert {i.path for i in bad} == {"a.txt", "sub/b.txt", "sub/hondo/c con espacio.txt"}   # el vacío coincide
    assert any("no lo uses" in n or "no coinciden" in n for n in res.notes)


def test_backup_reports_progress_and_respects_cancel(lab, space) -> None:
    folder, path = space(PI1)
    _make_tree(path)
    seen: list[int] = []
    res = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder],
                                      progress_cb=lambda pct, _m: seen.append(pct))
    assert res.verified and seen == sorted(seen) and seen[-1] == 100
    token = CancelToken()
    token.cancel()
    cancelled = BackupService.create_backup(PI1, "JSanchez", REMOTE_BASE_LINUX, [folder], cancel_token=token)
    assert cancelled.status == Status.CANCELLED
