"""Pruebas unitarias para validadores de entrada y seguridad en nombres."""

from __future__ import annotations

from komodo.core.validators import (
    validate_device_name,
    validate_ip_or_host,
    validate_port,
    validate_student_id,
    validate_username,
)


def test_validate_student_id_valid() -> None:
    ok, err = validate_student_id("AMartinez")
    assert ok is True
    assert err == ""

    ok, err = validate_student_id("jsanchez_01")
    assert ok is True

    ok, err = validate_student_id("User-23")
    assert ok is True


def test_validate_student_id_invalid() -> None:
    # Vacío
    ok, err = validate_student_id("")
    assert ok is False

    # Muy corto (menos de 3 caracteres)
    ok, err = validate_student_id("ab")
    assert ok is False

    # Inicia con número
    ok, err = validate_student_id("1usuario")
    assert ok is False

    # Separadores de ruta y traversal
    for bad in ["..", "a/b", r"a\b", "a:b", "a..b"]:
        ok, err = validate_student_id(bad)
        assert ok is False, f"Debería rechazar: {bad}"

    # Nombres reservados de Windows
    for reserved in ["CON", "con", "prn", "AUX", "NUL", "COM1", "lpt3"]:
        ok, err = validate_student_id(reserved)
        assert ok is False, f"Debería rechazar reservado: {reserved}"

    # Termina en punto o espacio
    ok, err = validate_student_id("AMartinez.")
    assert ok is False

    ok, err = validate_student_id("AMartinez ")
    assert ok is False

    # Espacios internos
    ok, err = validate_student_id("Alonso Martinez")
    assert ok is False


def test_validate_device_name() -> None:
    assert validate_device_name("bossgame")[0] is True
    assert validate_device_name("raspi01")[0] is True
    assert validate_device_name("server.local")[0] is True
    assert validate_device_name("dev-box_1")[0] is True

    assert validate_device_name("")[0] is False
    assert validate_device_name("   ")[0] is False
    assert validate_device_name("a" * 65)[0] is False


def test_validate_ip_or_host() -> None:
    # IPv4 válidas
    assert validate_ip_or_host("192.168.0.10")[0] is True
    assert validate_ip_or_host("127.0.0.1")[0] is True

    # IPv6 válidas
    assert validate_ip_or_host("::1")[0] is True

    # Nombres DNS válidos
    assert validate_ip_or_host("bossgame")[0] is True
    assert validate_ip_or_host("raspi01.local")[0] is True
    assert validate_ip_or_host("server-lab.dominio.com")[0] is True

    # Inválidos
    assert validate_ip_or_host("")[0] is False
    assert validate_ip_or_host("192.168.0.999")[0] is False
    assert validate_ip_or_host("host..name")[0] is False


def test_validate_port() -> None:
    assert validate_port(22)[0] is True
    assert validate_port("22")[0] is True
    assert validate_port(1)[0] is True
    assert validate_port(65535)[0] is True

    assert validate_port(0)[0] is False
    assert validate_port(65536)[0] is False
    assert validate_port(-1)[0] is False
    assert validate_port("puerto")[0] is False


def test_validate_username() -> None:
    assert validate_username("adminlab")[0] is True
    assert validate_username("root")[0] is True
    assert validate_username("")[0] is False
    assert validate_username("user\x00bad")[0] is False


def test_validate_remote_base() -> None:
    from komodo.core.validators import validate_remote_base

    assert validate_remote_base(r"C:\Laboratorio", True)[0]
    assert validate_remote_base("/srv/laboratorio", False)[0]
    assert not validate_remote_base("", True)[0]
    assert not validate_remote_base("Laboratorio", True)[0]
    assert not validate_remote_base(r"C:\Lab'; calc", True)[0]
    assert not validate_remote_base("/srv/../etc", False)[0]
    assert not validate_remote_base("srv/lab", False)[0]
