"""Pruebas unitarias de las acciones 16 a 20: validadores, política, intérpretes y guiones."""

from __future__ import annotations

import base64
import json

import pytest

from komodo.adapters.base import EntryKind, ServiceState
from komodo.adapters.linux import (
    linux_control_text,
    linux_list_command,
    linux_service_status_command,
    parse_linux_listing,
    parse_linux_services,
)
from komodo.adapters.windows import (
    MAX_COMMAND_CHARS,
    parse_windows_listing,
    parse_windows_services,
    ps_command,
    windows_control_script,
    windows_list_script,
    windows_service_status_script,
)
from komodo.config.constants import SERVICE_CATALOG_LINUX, SERVICE_CATALOG_WINDOWS
from komodo.core.models import OSKind
from komodo.core.validators import (
    validate_path_segment,
    validate_relative_parts,
    validate_service_name,
)
from komodo.services import service_policy as policy

# --- Validadores ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["semestral-tcp", "SemestralTCP", "getty@tty1", "a.b_c-d"])
def test_service_name_valid(name: str) -> None:
    assert validate_service_name(name)[0]


@pytest.mark.parametrize("name", ["", " ", "a b", "a;b", "$(x)", "-rf", "a/b", "x" * 64, " svc"])
def test_service_name_invalid(name: str) -> None:
    assert not validate_service_name(name)[0]


@pytest.mark.parametrize("seg", ["Archivos", "informe 1.txt", "carpeta-ñ"])
def test_segment_valid(seg: str) -> None:
    assert validate_path_segment(seg)[0]


@pytest.mark.parametrize(
    "seg", ["", ".", "..", "a/b", "a\\b", "C:", "a:b", "CON", "nul.txt", "x\ny", "fin.", "fin ", "x" * 101]
)
def test_segment_invalid(seg: str) -> None:
    assert not validate_path_segment(seg)[0]


def test_relative_parts_depth_and_content() -> None:
    assert validate_relative_parts(["a", "b"])[0]
    assert not validate_relative_parts(["a"] * 7)[0]
    assert not validate_relative_parts(["a", ".."])[0]


# --- Política de autorización -----------------------------------------------------------------


def test_policy_protected_and_authorized() -> None:
    assert policy.is_protected("ssh", OSKind.LINUX)
    assert policy.is_protected("sshd.service", OSKind.LINUX)
    assert policy.is_protected("systemd-logind", OSKind.LINUX)
    assert policy.is_protected("SSHD", OSKind.WINDOWS)
    assert not policy.is_protected("semestral-tcp", OSKind.LINUX)
    ok, _ = policy.authorize("semestral-tcp", OSKind.LINUX, ["semestral-tcp"])
    assert ok
    ok, msg = policy.authorize("otro-servicio", OSKind.LINUX, ["semestral-tcp"])
    assert not ok and "autorizados" in msg
    ok, msg = policy.authorize("ssh", OSKind.LINUX, ["ssh"])
    assert not ok and "protegido" in msg  # estar en la lista no basta si es protegido
    assert not policy.authorize("a;b", OSKind.LINUX, ["a;b"])[0]


def test_policy_parse_authorized_filters_and_dedups() -> None:
    names = policy.parse_authorized("semestral-tcp, ssh, a;b, Semestral-TCP.service, ,otro", OSKind.LINUX)
    assert names == ["semestral-tcp", "otro"]


def test_policy_names_to_query_adds_practice_once() -> None:
    names = policy.names_to_query(OSKind.LINUX, ["semestral-tcp", SERVICE_CATALOG_LINUX[0]])
    assert names.count(SERVICE_CATALOG_LINUX[0]) == 1
    assert names[-1] == "semestral-tcp"
    assert len(SERVICE_CATALOG_LINUX) == 10 and len(SERVICE_CATALOG_WINDOWS) == 10


# --- Linux: systemctl -------------------------------------------------------------------------

SYSTEMCTL = """##SVC ssh
Id=ssh.service
Description=OpenBSD Secure Shell server
LoadState=loaded
ActiveState=active
SubState=running
UnitFileState=enabled
MainPID=812
ActiveEnterTimestampMonotonic=5100200
##SVC falso
Id=falso.service
LoadState=not-found
ActiveState=inactive
SubState=dead
MainPID=0
##SVC roto
Id=roto.service
LoadState=loaded
ActiveState=failed
SubState=failed
MainPID=0
##SVC sinrespuesta
Failed to connect to bus
"""


def test_parse_linux_services_states() -> None:
    items = {i.name: i for i in parse_linux_services(SYSTEMCTL, ["ssh", "falso", "roto", "sinrespuesta", "ausente"])}
    assert items["ssh"].state == ServiceState.ACTIVE and items["ssh"].pid == 812
    assert items["ssh"].since_token == "5100200" and items["ssh"].start_mode == "enabled"
    assert items["falso"].state == ServiceState.NOT_FOUND
    assert items["roto"].state == ServiceState.FAILED
    assert items["sinrespuesta"].state == ServiceState.UNKNOWN
    assert items["ausente"].state == ServiceState.UNKNOWN


def test_parse_linux_services_without_systemd() -> None:
    items = parse_linux_services("##NOSYSTEMD\n", ["ssh"])
    assert items[0].state == ServiceState.UNKNOWN


def test_linux_commands_quote_and_reject() -> None:
    assert "systemctl show" in linux_service_status_command(["ssh", "cron"])
    with pytest.raises(ValueError):
        linux_service_status_command(["ssh; reboot"])
    assert linux_control_text("start", "x", False) == "systemctl start -- x"
    assert linux_control_text("restart", "x", True).startswith("sudo -n systemctl restart")


# --- Windows: CIM y guiones -------------------------------------------------------------------


def test_parse_windows_services() -> None:
    raw = json.dumps({"services": [
        {"n": "Spooler", "d": "Cola", "s": "Running", "m": "Auto", "p": 1234},
        {"n": "Fax", "d": "Fax", "s": "Stopped", "m": "Manual", "p": 0},
        {"n": "Raro", "d": "", "s": "Start Pending", "m": "Auto", "p": 0},
    ]})
    items = {i.name: i for i in parse_windows_services(raw, ["spooler", "Fax", "Raro", "NoExiste"])}
    assert items["Spooler"].state == ServiceState.ACTIVE and items["Spooler"].pid == 1234
    assert items["Fax"].state == ServiceState.INACTIVE and items["Fax"].pid is None
    assert items["Raro"].state == ServiceState.TRANSITION
    assert items["NoExiste"].state == ServiceState.NOT_FOUND
    assert parse_windows_services("basura", ["a"])[0].state == ServiceState.UNKNOWN


def test_windows_scripts_fit_in_command_line() -> None:
    names = [*SERVICE_CATALOG_WINDOWS, "SemestralTCP"]
    for script in (
        windows_service_status_script(names),
        windows_control_script("restart", "SemestralTCP"),
        windows_list_script(r"C:\Laboratorio\JSanchez", ["a"] * 6),
    ):
        assert len(ps_command(script)) <= MAX_COMMAND_CHARS
        assert "-EncodedCommand" in ps_command(script)
    with pytest.raises(ValueError):
        windows_service_status_script(["a'; calc; '"])


def test_windows_quotes_are_doubled() -> None:
    script = windows_list_script(r"C:\Lab\O'Brien", ["x'y"])
    assert "'C:\\Lab\\O''Brien'" in script and "'x''y'" in script
    payload = ps_command("'hola'").split("-EncodedCommand ")[-1]
    assert base64.b64decode(payload).decode("utf-16-le").endswith("'hola'")


# --- Explorador: listados ---------------------------------------------------------------------


def test_parse_linux_listing_entries_and_truncation() -> None:
    raw = (
        "##ROOT /srv/lab/JSanchez\n##REAL /srv/lab/JSanchez\n##LIST\n"
        "d\t4096\t2026-11-30 10:00\t\tArchivos\0"
        "f\t120\t2026-11-30 10:01\t\tinforme con espacios.txt\0"
        "l\t9\t2026-11-30 10:02\t/etc\tenlace\0"
        "\n##END\n"
    )
    lst = parse_linux_listing(raw, [])
    assert not lst.blocked_code and not lst.truncated
    kinds = {e.name: e for e in lst.entries}
    assert kinds["Archivos"].kind == EntryKind.FOLDER and kinds["Archivos"].size_b is None
    assert kinds["informe con espacios.txt"].size_b == 120
    assert kinds["enlace"].kind == EntryKind.SYMLINK and kinds["enlace"].link_target == "/etc"
    cut = parse_linux_listing(raw.replace("\n##END\n", ""), [])
    assert cut.truncated


@pytest.mark.parametrize("code", ["outside", "not-found", "no-root", "not-dir"])
def test_parse_linux_listing_blocked(code: str) -> None:
    lst = parse_linux_listing(f"##ERR {code}\n##ROOT /r\n", ["x"])
    assert lst.blocked_code == code and lst.blocked and not lst.entries
    if code == "outside":
        assert "fuera" in lst.blocked


def test_linux_list_command_checks_containment() -> None:
    cmd = linux_list_command("/srv/lab/JSanchez", ["a b", "c"])
    assert "realpath -e" in cmd and 'case "$t/" in "$r"/*' in cmd
    assert "'/srv/lab/JSanchez/a b/c'" in cmd


def test_parse_windows_listing() -> None:
    raw = json.dumps({"err": None, "root": r"C:\Lab\J", "real": r"C:\Lab\J", "entries": [
        {"n": "Docs", "d": True, "s": None, "m": "2026-11-30 10:00", "l": False, "t": ""},
        {"n": "a.txt", "d": False, "s": 15, "m": "2026-11-30 10:01", "l": False, "t": ""},
        {"n": "salida", "d": True, "s": None, "m": "2026-11-30 10:02", "l": True, "t": "C:\\Windows"},
    ]})
    lst = parse_windows_listing(raw, [])
    kinds = {e.name: e for e in lst.entries}
    assert kinds["Docs"].kind == EntryKind.FOLDER and kinds["a.txt"].size_b == 15
    assert kinds["salida"].kind == EntryKind.SYMLINK and kinds["salida"].link_target == "C:\\Windows"
    blocked = parse_windows_listing(json.dumps({"err": "outside", "root": "C:\\Lab\\J", "entries": []}), ["salida"])
    assert blocked.blocked_code == "outside" and "fuera" in blocked.blocked
    assert parse_windows_listing("nada", []).blocked_code == "error"
