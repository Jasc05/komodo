"""Pruebas unitarias para el servicio de identidad del estudiante (Acción 6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from komodo.config.paths import set_custom_data_dir
from komodo.core.models import StudentIdentity
from komodo.services.identity_service import IdentityService


@pytest.fixture
def temp_data_dir(tmp_path: Path) -> Path:
    set_custom_data_dir(tmp_path)
    return tmp_path


def test_session_id_format() -> None:
    session_id = IdentityService.generate_session_id()
    assert session_id.startswith("S-")
    parts = session_id.split("-")
    assert len(parts) == 4  # S, YYYYMMDD, HHMMSS, xxxx
    assert len(parts[1]) == 8  # fecha
    assert len(parts[2]) == 6  # hora
    assert len(parts[3]) == 4  # 4 hex


def test_create_identity_success(temp_data_dir: Path) -> None:
    identity, err = IdentityService.create_identity(
        full_name="Javier Sánchez",
        group="2GS231",
        student_id="JSanchez",
        validated_by_teacher=True,
    )
    assert err == ""
    assert identity is not None
    assert identity.full_name == "Javier Sánchez"
    assert identity.group == "2GS231"
    assert identity.student_id == "JSanchez"
    assert identity.session_id.startswith("S-")


def test_create_identity_validation_failures(temp_data_dir: Path) -> None:
    # Sin nombre
    ident, err = IdentityService.create_identity("", "2GS231", "JSanchez", True)
    assert ident is None
    assert "nombre completo" in err.lower()

    # Sin grupo
    ident, err = IdentityService.create_identity("Javier Sánchez", "", "JSanchez", True)
    assert ident is None
    assert "grupo" in err.lower()

    # Identificador inválido
    ident, err = IdentityService.create_identity("Javier Sánchez", "2GS231", "CON", True)
    assert ident is None
    assert "reservado" in err.lower()

    # Casilla del docente desmarcada
    ident, err = IdentityService.create_identity("Javier Sánchez", "2GS231", "JSanchez", False)
    assert ident is None
    assert "docente" in err.lower()


def test_build_identificacion_txt() -> None:
    identity = StudentIdentity(
        full_name="Javier Sánchez",
        group="2GS231",
        student_id="JSanchez",
        validated_by_teacher=True,
        session_id="S-20261115-180000-abcd",
    )
    text = IdentityService.build_identificacion_txt(
        identity=identity,
        device_name="raspi01",
        device_ip="192.168.0.11",
    )

    assert "KOMODO - Identificacion del estudiante" in text
    assert "Estudiante: Javier Sánchez" in text
    assert "Grupo: 2GS231" in text
    assert "Identificador: JSanchez" in text
    assert "Sesion: S-20261115-180000-abcd" in text
    assert "Equipo: raspi01 (192.168.0.11)" in text
    assert "Fecha:" in text
    assert "Version de KOMODO: 1.1.0" in text
