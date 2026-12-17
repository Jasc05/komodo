"""Acción 26 de extremo a extremo (SSH real contra dev_lab) en Linux y Windows simulados + analizador del manifiesto."""

from __future__ import annotations

import hashlib
import shutil

import pytest

from komodo.core.results import ErrorCode, Status
from komodo.core.tasks import CancelToken
from komodo.services.backup_service import BACKUP_FOLDER, BackupService
from komodo.services.file_models import BackupItem, BackupResult, FileOutcome
from komodo.services.restore_service import COMPARISON_NAME, RestoreService, parse_manifest
from tests.devlab_common import (
    BASES,
    BOTH,
    ID,
    PI1,
    WIN,
    Space,
    populate,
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
def space(lab):
    holder = Space()
    yield holder
    holder.cleanup()
    for dev in (PI1, WIN):
        shutil.rmtree(sandbox(dev.id) / "Archivos" / "Restauraciones", ignore_errors=True)
        for old in (sandbox(dev.id) / BACKUP_FOLDER).glob("*"):
            shutil.rmtree(old, ignore_errors=True)


def make_backup(dev, space, files):
    name, folder = space.make(dev)
    populate(folder, files)
    res = BackupService.create_backup(dev, ID.student_id, BASES[dev.id], [name])
    assert res.status == Status.OK, res.error
    return name, folder, res.result.backup_name


def restore(dev, backup):
    return RestoreService.restore(dev, ID.student_id, BASES[dev.id], backup)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@BOTH
def test_restore_recovers_into_a_separate_folder_and_compares(dev, space) -> None:
    files = {"uno.txt": b"contenido uno", "sub/dos.bin": bytes(range(200)) * 50, "vacio.txt": b""}
    name, folder, backup = make_backup(dev, space, files)
    res = restore(dev, backup)
    assert res.status == Status.OK and res.executed and res.verified, res.error
    out = res.result
    assert out.restore_rel.startswith("Archivos/Restauraciones/") and out.origin_label == name
    target = sandbox(dev.id).joinpath(*out.restore_rel.split("/"))
    for rel, data in files.items():
        assert (target / rel).read_bytes() == data                     # recuperado igual
        assert (folder / rel).read_bytes() == data                     # original intacto
    assert {i.path for i in out.items} == set(files)
    assert all(i.integrity_ok and i.original == "igual" and i.sha_restored == i.sha_manifest for i in out.items)
    assert out.comparison_written and (target / COMPARISON_NAME).is_file()
    text = (target / COMPARISON_NAME).read_text(encoding="utf-8")
    assert "uno.txt" in text and sha(files["uno.txt"]) in text and "# respaldo: Respaldos/" in text
    backed = sandbox(dev.id) / BACKUP_FOLDER / backup / "datos"
    assert (backed / "uno.txt").read_bytes() == files["uno.txt"]       # el respaldo sigue igual


@BOTH
def test_restore_reports_originals_changed_or_gone_but_keeps_them(dev, space) -> None:
    files = {"cambia.txt": b"antes", "borrado.txt": b"se va", "igual.txt": b"igual"}
    _name, folder, backup = make_backup(dev, space, files)
    (folder / "cambia.txt").write_bytes(b"despues, otro contenido")
    (folder / "borrado.txt").unlink()
    res = restore(dev, backup)
    assert res.status == Status.OK and res.verified                     # la integridad del respaldo es lo que se verifica
    states = {i.path: i.original for i in res.result.items}
    assert states == {"cambia.txt": "modificado", "borrado.txt": "no existe", "igual.txt": "igual"}
    assert {i.path for i in res.result.changed_originals} == {"cambia.txt", "borrado.txt"}
    assert (folder / "cambia.txt").read_bytes() == b"despues, otro contenido"       # no se pisó el original
    assert not (folder / "borrado.txt").exists()                                    # ni se recreó
    target = sandbox(dev.id).joinpath(*res.result.restore_rel.split("/"))
    assert (target / "cambia.txt").read_bytes() == b"antes" and (target / "borrado.txt").read_bytes() == b"se va"


@BOTH
def test_restore_detects_a_damaged_backup(dev, space) -> None:
    _name, _folder, backup = make_backup(dev, space, {"a.txt": b"original", "b.txt": b"otro"})
    damaged = sandbox(dev.id) / BACKUP_FOLDER / backup / "datos" / "a.txt"
    damaged.write_bytes(b"alterado en el respaldo")
    res = restore(dev, backup)
    assert res.status == Status.ERROR and res.result.outcome == FileOutcome.INTEGRITY_FAILED and not res.verified
    assert [m.path for m in res.result.mismatches] == ["a.txt"]
    assert any("incompleta" in n or "no la uses" in n for n in res.result.notes) or res.error.next_step


def test_restore_twice_never_overwrites_the_first_restoration(space) -> None:
    _name, _folder, backup = make_backup(PI1, space, {"a.txt": b"1"})
    first, second = restore(PI1, backup).result, restore(PI1, backup).result
    assert first.restore_rel != second.restore_rel
    assert sandbox(PI1.id).joinpath(*first.restore_rel.split("/"), "a.txt").is_file()


def test_restore_reports_files_missing_from_the_backup_and_extras(space) -> None:
    _name, _folder, backup = make_backup(PI1, space, {"a.txt": b"1", "b.txt": b"2"})
    data = sandbox(PI1.id) / BACKUP_FOLDER / backup / "datos"
    (data / "b.txt").unlink()
    (data / "intruso.txt").write_text("no estaba en el manifiesto")
    res = restore(PI1, backup)
    assert res.result.missing == ["b.txt"] and res.result.extras == ["intruso.txt"]
    assert res.status == Status.WARNING and not res.verified
    assert any("faltan" in n for n in res.notes)


def test_restore_rejects_what_is_not_a_backup(space) -> None:
    name, _folder = space.make(PI1)
    shutil.move(sandbox(PI1.id) / name, sandbox(PI1.id) / BACKUP_FOLDER / name)
    space.made.append(sandbox(PI1.id) / BACKUP_FOLDER / name)
    res = restore(PI1, name)
    assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT and not res.result.items
    for bad in ("../Archivos", "a/b", ""):
        r = restore(PI1, bad)
        assert r.error.code == ErrorCode.INVALID_INPUT and not r.executed
    assert restore(PI1, "no-existe").error.code == ErrorCode.INVALID_INPUT


def test_restore_can_be_cancelled(space) -> None:
    _name, _folder, backup = make_backup(PI1, space, {"a.txt": b"1"})
    token = CancelToken()
    token.cancel()
    res = RestoreService.restore(PI1, ID.student_id, BASES[PI1.id], backup, cancel_token=token)
    assert res.status == Status.CANCELLED


def test_restore_reports_progress(space) -> None:
    _name, _folder, backup = make_backup(PI1, space, {"a.txt": b"1"})
    seen: list[int] = []
    res = RestoreService.restore(PI1, ID.student_id, BASES[PI1.id], backup, progress_cb=lambda p, _m: seen.append(p))
    assert res.status == Status.OK and seen == sorted(seen) and seen[-1] == 100


def test_manifest_parser_handles_quotes_and_rejects_garbage() -> None:
    result = BackupResult("pi", "Archivos", "b", created_at="2026-01-01T00:00:00", total_bytes=3,
                          items=[BackupItem('a,"b".txt', 3, "a" * 64, "a" * 64)])
    from komodo.services.backup_service import build_manifest

    parsed = parse_manifest(build_manifest(result, "JSanchez"))
    assert parsed.origin == "Archivos" and parsed.rows == {'a,"b".txt': (3, "a" * 64)}
    with pytest.raises(ValueError):
        parse_manifest("esto no es un manifiesto\n")
    with pytest.raises(ValueError):
        parse_manifest("ruta,tamano_bytes,sha256_origen,sha256_respaldo,coincide\nsolo,dos\n")
    with pytest.raises(ValueError):
        parse_manifest("ruta,tamano_bytes,sha256_origen,sha256_respaldo,coincide\nx,no-numero,aa,aa,si\n")
