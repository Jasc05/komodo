"""Pruebas unitarias para el servicio de preparación de carpetas (Acción 7)."""

from __future__ import annotations

from pathlib import Path

from komodo.core.models import StudentIdentity
from komodo.core.results import Status
from komodo.services.folder_service import FolderService


def test_prepare_local_folder_success(tmp_path: Path) -> None:
    identity = StudentIdentity(
        full_name="Javier Sánchez",
        group="2GS231",
        student_id="JSanchez",
        validated_by_teacher=True,
        session_id="S-1234",
    )
    res = FolderService.prepare_local_folder(identity, local_base=str(tmp_path))

    assert res.status == Status.OK
    assert res.verified is True

    # Verificar existencia física en disco
    expected_folder = tmp_path / "JSanchez" / "Recuperados"
    assert expected_folder.exists()
    assert expected_folder.is_dir()


def test_prepare_local_folder_invalid_student_id(tmp_path: Path) -> None:
    identity = StudentIdentity(
        full_name="Javier Sánchez",
        group="2GS231",
        student_id="CON",  # Nombre reservado
        validated_by_teacher=True,
    )
    res = FolderService.prepare_local_folder(identity, local_base=str(tmp_path))

    assert res.status == Status.ERROR
    assert res.verified is False
    assert "inválido" in (res.error.user_message if res.error else "")
