"""Acciones 27 y 28 de extremo a extremo (SSH real contra dev_lab) en Linux y Windows simulados."""

from __future__ import annotations

import os

import pytest

from komodo.adapters.base import EntryKind
from komodo.core.results import ErrorCode, Status
from komodo.core.tasks import CancelToken
from komodo.services.file_models import TempItem
from komodo.services.temp_service import TEMP_FOLDER, TempService
from tests.devlab_common import (
    BASES,
    BOTH,
    ID,
    PI1,
    WIN,
    clear_folder,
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
def temp(lab, request):
    """Carpeta Temporales vacía y lista para cada prueba."""
    dev = request.getfixturevalue("dev") if "dev" in request.fixturenames else PI1
    folder = sandbox(dev.id) / TEMP_FOLDER
    folder.mkdir(exist_ok=True)
    clear_folder(folder)
    yield folder
    clear_folder(folder)
    os.environ.pop("DEVLAB_FAULT_DELETE_NAME", None)


def analyze(dev):
    return TempService.analyze(dev, ID.student_id, BASES[dev.id])


def pick(analysis, *paths) -> list[TempItem]:
    return [i for i in analysis.items if i.path in paths]


@BOTH
def test_analysis_lists_candidates_without_changing_anything(dev, temp) -> None:
    populate(temp, {"a.tmp": b"x" * 1000, "sub/b.log": b"y" * 2500, "sub/profunda/c.dat": b""})
    before = sorted(str(p.relative_to(temp)) for p in temp.rglob("*"))
    res = analyze(dev)
    assert res.status == Status.OK and res.executed and res.verified
    data = res.result
    assert {i.path for i in data.files} == {"a.tmp", "sub/b.log", "sub/profunda/c.dat"}
    assert {i.path for i in data.folders} == {"sub", "sub/profunda"}
    assert data.total_bytes == 3500 and all(i.deletable for i in data.items)
    assert any("solo lectura" in n for n in res.notes)
    assert sorted(str(p.relative_to(temp)) for p in temp.rglob("*")) == before   # nada se tocó
    assert (temp / "sub" / "b.log").read_bytes() == b"y" * 2500


@BOTH
def test_analysis_of_empty_folder_is_valid(dev, temp) -> None:
    res = analyze(dev)
    assert res.status == Status.OK and res.result.items == [] and res.result.total_bytes == 0


def test_analysis_marks_links_as_not_deletable_and_never_follows_them(temp, tmp_path) -> None:
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "secreto.txt").write_text("no tocar")
    (temp / "enlace").symlink_to(outside)
    populate(temp, {"normal.tmp": b"1"})
    res = analyze(PI1)
    items = {i.path: i for i in res.result.items}
    assert "enlace" in items and not items["enlace"].deletable and "enlace" in items["enlace"].reason
    assert not any(p.startswith("enlace/") for p in items)
    assert items["normal.tmp"].deletable


@BOTH
def test_cleanup_deletes_only_selected_and_measures_freed_space(dev, temp) -> None:
    populate(temp, {"a.tmp": b"x" * 1000, "b.tmp": b"y" * 2000, "sub/c.tmp": b"z" * 4000})
    analysis = analyze(dev).result
    res = TempService.cleanup(dev, ID.student_id, BASES[dev.id], pick(analysis, "a.tmp", "sub/c.tmp"))
    assert res.status == Status.OK and res.verified and res.executed
    out = res.result
    assert sorted(out.deleted) == ["a.tmp", "sub/c.tmp"] and not out.failed and not out.skipped
    assert out.bytes_before == 7000 and out.bytes_after == 2000 and out.freed_bytes == 5000
    assert out.reported_deleted_bytes == 5000 and out.files_before == 3 and out.files_after == 1
    assert not (temp / "a.tmp").exists() and (temp / "b.tmp").exists() and (temp / "sub").is_dir()


@BOTH
def test_cleanup_removes_empty_folders_but_never_recursively(dev, temp) -> None:
    populate(temp, {"vieja/uno.tmp": b"1", "llena/dos.tmp": b"2"})
    items = pick(analyze(dev).result, "vieja/uno.tmp", "vieja", "llena")   # «llena» se marca pero conserva dos.tmp
    res = TempService.cleanup(dev, ID.student_id, BASES[dev.id], items)
    out = res.result
    assert res.status == Status.WARNING and not res.verified
    assert "vieja" in out.deleted and "vieja/uno.tmp" in out.deleted
    assert [f.path for f in out.failed] == ["llena"] and "no está vacía" in out.failed[0].reason
    assert (temp / "llena" / "dos.tmp").exists() and not (temp / "vieja").exists()


@BOTH
def test_cleanup_revalidates_and_skips_what_changed_since_the_analysis(dev, temp) -> None:
    populate(temp, {"cambia.tmp": b"a" * 10, "desaparece.tmp": b"b", "igual.tmp": b"c"})
    items = pick(analyze(dev).result, "cambia.tmp", "desaparece.tmp", "igual.tmp")
    (temp / "cambia.tmp").write_bytes(b"a" * 99)       # ahora pesa otra cosa
    (temp / "desaparece.tmp").unlink()
    res = TempService.cleanup(dev, ID.student_id, BASES[dev.id], items)
    out = res.result
    assert out.deleted == ["igual.tmp"]
    reasons = {s.path: s.reason for s in out.skipped}
    assert "tamaño" in reasons["cambia.tmp"] and "ya no existe" in reasons["desaparece.tmp"]
    assert (temp / "cambia.tmp").exists()                  # lo que cambió NO se borra
    assert res.status == Status.WARNING and not res.verified


def test_cleanup_never_follows_a_link_swapped_in_after_the_analysis(temp, tmp_path) -> None:
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "dato.txt").write_text("importante")
    populate(temp, {"carpeta/archivo.tmp": b"1"})
    items = pick(analyze(PI1).result, "carpeta", "carpeta/archivo.tmp")
    (temp / "carpeta" / "archivo.tmp").unlink()
    (temp / "carpeta").rmdir()
    (temp / "carpeta").symlink_to(outside)          # el estudiante (o alguien) cambia la carpeta por un enlace
    res = TempService.cleanup(PI1, ID.student_id, BASES[PI1.id], items)
    assert (outside / "dato.txt").read_text() == "importante" and outside.is_dir()
    assert res.status == Status.ERROR and not res.result.deleted
    assert all(s.path in ("carpeta", "carpeta/archivo.tmp") for s in res.result.skipped)


@BOTH
def test_cleanup_reports_each_failure_and_what_was_really_freed(dev, temp) -> None:
    populate(temp, {"libre.tmp": b"x" * 500, "bloqueado.tmp": b"y" * 700})
    items = pick(analyze(dev).result, "libre.tmp", "bloqueado.tmp")
    os.environ["DEVLAB_FAULT_DELETE_NAME"] = "bloqueado"
    res = TempService.cleanup(dev, ID.student_id, BASES[dev.id], items)
    out = res.result
    assert res.status == Status.WARNING and out.deleted == ["libre.tmp"]
    assert out.failed[0].path == "bloqueado.tmp" and "permiso" in out.failed[0].reason
    assert out.freed_bytes == 500 and (temp / "bloqueado.tmp").exists()


@BOTH
def test_cleanup_with_nothing_deletable_is_an_error(dev, temp) -> None:
    populate(temp, {"x.tmp": b"1"})
    items = pick(analyze(dev).result, "x.tmp")
    os.environ["DEVLAB_FAULT_DELETE_NAME"] = "x.tmp"
    res = TempService.cleanup(dev, ID.student_id, BASES[dev.id], items)
    assert res.status == Status.ERROR and res.error is not None and not res.verified
    assert res.result.failed and (temp / "x.tmp").exists()


def test_cleanup_rejects_empty_selection_and_bad_paths(temp) -> None:
    assert TempService.cleanup(PI1, ID.student_id, BASES[PI1.id], []).error.code == ErrorCode.INVALID_INPUT
    bad = [TempItem("../fuera.txt", EntryKind.FILE, 1)]
    res = TempService.cleanup(PI1, ID.student_id, BASES[PI1.id], bad)
    assert res.error.code == ErrorCode.INVALID_INPUT and not res.executed


def test_cleanup_can_be_cancelled_before_deleting(temp) -> None:
    populate(temp, {f"f{i}.tmp": b"1" for i in range(3)})
    items = analyze(PI1).result.files
    token = CancelToken()
    token.cancel()
    res = TempService.cleanup(PI1, ID.student_id, BASES[PI1.id], items, cancel_token=token)
    assert res.status == Status.CANCELLED and len(list(temp.iterdir())) == 3


def test_missing_temp_folder_gives_a_clear_message(lab) -> None:
    folder = sandbox(PI1.id) / TEMP_FOLDER
    backup = folder.with_name("Temporales_guardada")
    folder.rename(backup)
    try:
        res = analyze(PI1)
        assert res.status == Status.ERROR and res.error.code == ErrorCode.INVALID_INPUT
    finally:
        backup.rename(folder)
