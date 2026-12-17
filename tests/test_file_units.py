"""Partes puras de las acciones 21 a 25: indicadores, nombres, comandos, analizadores, manifiesto y CSV."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from komodo.adapters.linux_files import (
    check_path,
    linux_copy_command,
    linux_hash_command,
    linux_mkdir_command,
    linux_move_command,
    parse_file_op,
    parse_hashes,
)
from komodo.adapters.windows import MAX_COMMAND_CHARS, ps_command
from komodo.adapters.windows_files import (
    parse_windows_file_op,
    parse_windows_hashes,
    ps_quote,
    windows_copy_script,
    windows_hash_script,
    windows_mkdir_script,
    windows_move_script,
)
from komodo.core.results import ErrorCode, ErrorInfo, OperationResult, Status
from komodo.services import activity_log
from komodo.services.backup_service import build_manifest
from komodo.services.file_models import BackupItem, BackupResult, FileOutcome, TransferResult
from komodo.services.remote_files import copy_name, translate_sftp_error, unique_name
from komodo.services.transfer_metrics import (
    TransferMonitor,
    TransferState,
    eta_of,
    format_bytes,
    format_duration,
    format_rate,
    percent_of,
    rate_of,
)
from komodo.ui.components.file_actions_panel import summarize


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


# ---------------------------------------------------------------------------- indicadores


def test_percent_never_divides_by_zero() -> None:
    assert percent_of(0, 0) == 0.0 and percent_of(0, 0, finished=True) == 100.0
    assert percent_of(50, 200) == 25.0 and percent_of(300, 200) == 100.0 and percent_of(1, None) is None


def test_rate_and_eta_need_valid_measurements() -> None:
    assert rate_of(1000, 0) is None and rate_of(-1, 1) is None and rate_of(2_000_000, 2) == 1_000_000
    assert eta_of(100, None) is None and eta_of(100, 0) is None and eta_of(100, 50) == 2.0


def test_monitor_current_average_eta_and_separate_times() -> None:
    clock = FakeClock()
    mon = TransferMonitor(clock=clock, window_s=2.0)
    mon.describe("a.bin", "local", "remoto", 10_000_000)
    clock.now += 3                       # preparación (conexión, suma del origen)
    mon.start_transfer(10_000_000)
    snap = mon.snapshot()
    assert snap.eta_s is None and snap.speed_avg_bps is None and snap.connect_s == pytest.approx(3.0)
    assert format_duration(snap.eta_s) == "Calculando…"
    clock.now += 1
    mon.add_bytes(1_000_000)
    clock.now += 1
    mon.add_bytes(3_000_000)
    snap = mon.snapshot()
    assert snap.done_bytes == 4_000_000 and snap.percent == pytest.approx(40.0)
    assert snap.speed_avg_bps == pytest.approx(2_000_000) and snap.elapsed_s == pytest.approx(2.0)
    assert snap.speed_now_bps == pytest.approx(2_000_000)      # ventana: 0 → 4 MB en 2 s
    assert snap.eta_s == pytest.approx(3.0)                    # 6 MB pendientes a 2 MB/s
    clock.now += 1
    mon.set_state(TransferState.VERIFYING)
    clock.now += 2
    mon.set_state(TransferState.COMPLETED)
    snap = mon.snapshot()
    assert snap.verify_s == pytest.approx(2.0) and snap.elapsed_s == pytest.approx(3.0)   # separados
    assert snap.state.is_final and snap.eta_s == 0.0


def test_monitor_stalled_transfer_reports_zero_speed() -> None:
    clock = FakeClock()
    mon = TransferMonitor(clock=clock, window_s=1.0)
    mon.start_transfer(1000)
    clock.now += 0.5
    mon.add_bytes(100)
    clock.now += 5
    assert mon.snapshot().speed_now_bps == 0.0


def test_monitor_empty_file_completes_at_100_percent() -> None:
    clock = FakeClock()
    mon = TransferMonitor(clock=clock)
    mon.start_transfer(0)
    assert mon.snapshot().percent == 0.0
    mon.set_state(TransferState.COMPLETED)
    snap = mon.snapshot()
    assert snap.percent == 100.0 and snap.speed_avg_bps is None


def test_formats_use_explicit_decimal_units() -> None:
    assert format_bytes(None) == "No disponible" and format_bytes(999) == "999 B"
    assert format_bytes(1_500_000) == "1.50 MB" and format_rate(2_500_000) == "2.50 MB/s" and format_rate(None) == "—"
    assert format_duration(0.25) == "250 ms" and format_duration(75) == "1 min 15 s"


# ---------------------------------------------------------------------------- nombres y errores


def test_unique_and_copy_names() -> None:
    assert unique_name("a.txt", {"b.txt"}, False) == "a.txt"
    assert unique_name("a.txt", {"a.txt", "a (1).txt"}, False) == "a (2).txt"
    assert unique_name("A.TXT", {"a.txt"}, True) == "A (1).TXT"        # Windows no distingue mayúsculas
    assert unique_name("A.TXT", {"a.txt"}, False) == "A.TXT"
    assert unique_name("sin_ext", {"sin_ext"}, False) == "sin_ext (1)"
    assert unique_name(".oculto", {".oculto"}, False) == ".oculto (1)"
    assert copy_name("informe.txt") == "informe - copia.txt" and copy_name("LEEME") == "LEEME - copia"


def test_sftp_errors_are_translated_not_called_session_lost() -> None:
    assert translate_sftp_error(PermissionError("x"), "pi").info.code == ErrorCode.PERMISSION_DENIED
    assert "espacio" in translate_sftp_error(OSError(28, "No space left on device"), "pi").info.user_message
    assert "rechazó la escritura" in translate_sftp_error(OSError("Failure"), "pi").info.user_message
    assert translate_sftp_error(EOFError(), "pi").info.code == ErrorCode.SESSION_LOST
    assert translate_sftp_error(InterruptedError("cancel"), "pi").cancelled


# ---------------------------------------------------------------------------- Linux


def sh(command: str) -> str:
    return subprocess.run(["sh", "-c", command], capture_output=True, text=True, check=False).stdout


def test_linux_hash_command_with_real_shell(tmp_path: Path) -> None:
    good, empty = tmp_path / "con espacio 'q'.txt", tmp_path / "vacio.txt"
    good.write_bytes(b"hola")
    empty.write_bytes(b"")
    missing, folder = str(tmp_path / "no.txt"), str(tmp_path)
    paths = [str(good), str(empty), missing, folder]
    got = parse_hashes(sh(linux_hash_command(paths)), paths)
    assert got[str(good)].sha256 == hashlib.sha256(b"hola").hexdigest() and got[str(good)].size_b == 4
    assert got[str(empty)].sha256 == hashlib.sha256(b"").hexdigest() and got[str(empty)].size_b == 0
    assert got[missing].error == "not-found" and got[folder].error == "not-file"


def test_parse_hashes_never_invents_values() -> None:
    got = parse_hashes("##H\tNOHEX\t3\t/a\nbasura\n", ["/a", "/b"])
    assert got["/a"].sha256 is None and got["/b"].sha256 is None


def test_linux_copy_and_move_commands_with_real_shell(tmp_path: Path) -> None:
    src, dst, other = tmp_path / "o.txt", tmp_path / "d.txt", tmp_path / "x.txt"
    src.write_text("uno")
    other.write_text("otro")
    assert parse_file_op("c", sh(linux_mkdir_command([str(tmp_path / "n" / "m")])), "", 0).ok
    assert parse_file_op("c", sh(linux_copy_command([(str(src), str(dst))], False)), "", 0).ok
    assert dst.read_text() == "uno" and src.exists()
    refused = parse_file_op("c", sh(linux_copy_command([(str(src), str(dst))], False)), "", 0)
    assert not refused.ok                                         # sin sobrescribir en silencio
    assert not parse_file_op("c", sh(linux_move_command(str(other), str(dst), False)), "", 0).ok
    assert dst.read_text() == "uno" and other.exists()
    assert parse_file_op("c", sh(linux_move_command(str(other), str(dst), True)), "", 0).ok
    assert dst.read_text() == "otro" and not other.exists()


def test_exit_code_alone_is_not_success() -> None:
    assert not parse_file_op("c", "", "", 0).ok
    assert parse_file_op("c", "##ERR denied\n", "", 1).code == "denied"
    assert parse_file_op("c", "", "cp: Permission denied", 1).code == "denied"
    assert parse_windows_file_op("c", "OK\n", 0).ok and not parse_windows_file_op("c", "", 0).ok
    bad = parse_windows_file_op("c", "ERR:denied:Acceso denegado\n", 1)
    assert not bad.ok and bad.code == "denied"


def test_control_characters_are_rejected_in_paths() -> None:
    for bad in ("", "/a\nrm -rf /", "/a\x00b"):
        with pytest.raises(ValueError):
            check_path(bad)
        with pytest.raises(ValueError):
            linux_hash_command([bad])


# ---------------------------------------------------------------------------- Windows


def test_windows_scripts_quote_literals_and_fit_the_command_limit() -> None:
    assert ps_quote("C:\\Lab\\o'brien.txt") == "'C:\\Lab\\o''brien.txt'"
    with pytest.raises(ValueError):
        ps_quote("a\nb")
    path = "C:\\Laboratorio\\JSanchez\\Archivos\\informe.txt"
    scripts = [windows_hash_script([path, path + ".bak"]), windows_mkdir_script([path]),
               windows_copy_script([(path, path + ".tmp")], False), windows_move_script(path + ".tmp", path, True)]
    for script in scripts:
        assert len(ps_command(script)) <= MAX_COMMAND_CHARS
        assert "-LiteralPath" in script or "[IO." in script          # nunca comodines
    assert "Replace" in windows_move_script("C:\\a", "C:\\b", True)


def test_parse_windows_hashes_handles_single_item_and_errors() -> None:
    digest = "a" * 64
    raw = f'\ufeff{{"r":{{"p":"C:\\\\a","h":"{digest.upper()}","s":3,"e":null}}}}'
    got = parse_windows_hashes(raw, ["C:\\a", "C:\\b"])
    assert got["C:\\a"].sha256 == digest and got["C:\\a"].size_b == 3 and got["C:\\b"].error == "error"
    assert parse_windows_hashes("no es json", ["C:\\a"])["C:\\a"].sha256 is None
    denied = parse_windows_hashes('{"r":[{"p":"C:\\\\a","h":null,"s":null,"e":"denied"}]}', ["C:\\a"])
    assert denied["C:\\a"].error == "denied"


# ---------------------------------------------------------------------------- registro y manifiesto


def test_activity_csv_row_escapes_and_hides_passwords() -> None:
    assert activity_log.csv_field('a,"b"') == '"a,""b"""' and activity_log.csv_field(None) == ""
    assert activity_log.csv_field("password=123") == "[omitido]"
    row = activity_log.build_row("S1", "OP-1", "JSanchez", "raspi01", "Enviar archivo", "a,b.txt", "Archivos/a,b.txt", "ok")
    assert row.endswith("\n") and row.count("\n") == 1 and '"a,b.txt"' in row
    assert len(row.rstrip("\n").split(",")) == 12 + 2                  # dos campos con una coma citada


def test_manifest_lists_date_contents_and_matches() -> None:
    res = BackupResult(device="raspi01", source_label="Archivos", backup_name="Archivos_20260101-101010",
                       created_at="2026-01-01T10:10:10", total_bytes=7,
                       items=[BackupItem("uno.txt", 3, "a" * 64, "a" * 64), BackupItem('d,"x".txt', 4, "b" * 64, "c" * 64)])
    text = build_manifest(res, "JSanchez")
    assert "# fecha: 2026-01-01T10:10:10" in text and "# archivos: 2" in text and "# bytes: 7" in text
    assert "ruta,tamano_bytes,sha256_origen,sha256_respaldo,coincide" in text
    assert f"uno.txt,3,{'a' * 64},{'a' * 64},si" in text and '"d,""x"".txt",4,' in text and text.rstrip().endswith("no")
    assert len(res.mismatches) == 1


# ---------------------------------------------------------------------------- resumen en pantalla


def test_summary_reports_only_what_was_verified() -> None:
    ok = TransferResult("send", "pi", "a.txt", "x", "Archivos/a.txt", FileOutcome.COMPLETED, size_b=1500, final_name="a.txt",
                        verified=True, remote_logged=True)
    res = OperationResult("OP", 22, "pi", Status.OK, result=ok, executed=True, verified=True)
    title, body, variant = summarize(22, res)
    assert title == "Transferencia verificada" and variant == "success" and "coinciden" in body
    ok.verified = False
    assert "No se pudo verificar" in summarize(22, res)[1]
    err = OperationResult("OP", 22, "pi", Status.ERROR, result=ok, executed=True,
                          error=ErrorInfo(ErrorCode.COMMAND_FAILED, "Falló", "Reintenta"))
    assert summarize(22, err) == ("No se pudo completar", "Falló\nReintenta", "error")
    cancelled = OperationResult("OP", 22, "pi", Status.CANCELLED, result=ok,
                                error=ErrorInfo(ErrorCode.CANCELLED, "Cancelado", ""))
    assert summarize(22, cancelled)[2] == "warning"
