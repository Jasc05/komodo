"""Pruebas unitarias de las partes puras de las acciones 26 a 31 (sin red ni SSH)."""

from __future__ import annotations

import json
import subprocess

import pytest

from komodo.adapters.linux_files import linux_delete_command, parse_deletes
from komodo.adapters.windows import MAX_COMMAND_CHARS, parse_reveal_listing, windows_reveal_script
from komodo.adapters.windows_files import parse_windows_deletes, windows_delete_script

# ---------------------------------------------------------------- borrado (28)

def test_linux_delete_command_runs_with_real_sh(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / "vacia").mkdir()
    (tmp_path / "llena").mkdir()
    (tmp_path / "llena" / "b.txt").write_text("y", encoding="utf-8")
    (tmp_path / "enlace").symlink_to(tmp_path / "a.txt")
    items = [("f", str(tmp_path / "a.txt")), ("d", str(tmp_path / "vacia")), ("d", str(tmp_path / "llena")),
             ("f", str(tmp_path / "enlace")), ("f", str(tmp_path / "nada.txt"))]
    out = subprocess.run(["sh", "-c", linux_delete_command(items)], capture_output=True, text=True, check=False).stdout
    res = parse_deletes(out, items)
    assert res[str(tmp_path / "a.txt")].ok and res[str(tmp_path / "vacia")].ok
    assert res[str(tmp_path / "llena")].error == "not-empty" and (tmp_path / "llena" / "b.txt").exists()
    assert res[str(tmp_path / "enlace")].error == "link" and (tmp_path / "enlace").is_symlink()
    assert res[str(tmp_path / "nada.txt")].error == "not-found"


def test_linux_delete_command_rejects_unknown_kind_and_missing_line_is_error() -> None:
    with pytest.raises(ValueError):
        linux_delete_command([("r", "/tmp/x")])
    res = parse_deletes("", [("f", "/tmp/x")])
    assert not res["/tmp/x"].ok and res["/tmp/x"].error == "error"  # sin respuesta nunca se supone éxito


def test_windows_delete_script_and_parser() -> None:
    items = [("f", r"C:\Lab\Temporales\a.tmp"), ("d", r"C:\Lab\Temporales\vacia")]
    script = windows_delete_script(items)
    assert len(script) < MAX_COMMAND_CHARS and "ReparsePoint" in script and "Delete($p,$false)" in script
    with pytest.raises(ValueError):
        windows_delete_script([("x", "C:\\a")])
    raw = json.dumps({"r": [{"p": items[0][1], "ok": True, "e": None}, {"p": items[1][1], "ok": False, "e": "not-empty"}]})
    res = parse_windows_deletes(raw, items)
    assert res[items[0][1]].ok and res[items[1][1]].error == "not-empty"
    single = json.dumps({"r": {"p": items[0][1], "ok": True}})      # PowerShell colapsa un solo elemento a objeto
    assert parse_windows_deletes(single, items)[items[0][1]].ok
    assert parse_windows_deletes("basura", items)[items[0][1]].error == "error"


# ---------------------------------------------------------------- ruta revelada (31)

def test_windows_reveal_script_is_read_only_and_short() -> None:
    script = windows_reveal_script(r"D:\Entrega Final's", 500)
    assert len(script) < MAX_COMMAND_CHARS
    assert "Remove-Item" not in script and "Delete" not in script and "Set-Content" not in script
    assert "D:\\Entrega Final''s" in script                           # la comilla simple se duplica


def test_parse_reveal_listing_entries_and_errors() -> None:
    ok = json.dumps({"err": None, "real": r"D:\Entrega Final", "trunc": False, "entries": [
        {"n": "informe final.pdf", "d": False, "s": 2048, "m": "2026-12-01 10:00", "l": False, "t": ""},
        {"n": "Anexos", "d": True, "s": None, "m": "2026-12-01 09:00", "l": False, "t": ""}]})
    listing = parse_reveal_listing(ok, r"D:\Entrega Final")
    assert not listing.blocked and [e.name for e in listing.entries] == ["informe final.pdf", "Anexos"]
    assert listing.path == r"D:\Entrega Final"
    for code, text in (("not-found", "no existe"), ("denied", "permiso"), ("not-dir", "archivo")):
        blocked = parse_reveal_listing(json.dumps({"err": code}), r"D:\x")
        assert blocked.blocked_code == code and text in blocked.blocked
    assert parse_reveal_listing("???", r"D:\x").blocked
