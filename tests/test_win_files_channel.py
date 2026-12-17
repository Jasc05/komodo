"""Canal de archivos de Windows (SMB + respaldo PSRP) sin red: correspondencia de recursos, enrutado y troceado."""

from __future__ import annotations

import base64
import re

import pytest

from komodo.adapters.windows import ps_command  # noqa: F401  (el módulo bajo prueba lo usa)
from komodo.services import win_files_channel as wf
from komodo.services.psrp_backend import unwrap_ps_command
from komodo.services.ssh_backend import CommandResult

ROOT = r"C:\Laboratorio"


def test_share_map_defaults_and_unc() -> None:
    m = wf.ShareMap.with_defaults("192.168.10.223", ROOT)
    assert m.to_unc(r"C:\Laboratorio\19\Archivos\a.txt") == r"\\192.168.10.223\Laboratorio\19\Archivos\a.txt"
    assert m.to_unc(ROOT) == r"\\192.168.10.223\Laboratorio"
    assert m.to_unc(r"C:\Otra\x") is None
    assert m.to_unc(r"C:\LaboratorioX\x") is None          # prefijo parcial no cuenta


def test_share_map_from_output_and_longest_match() -> None:
    raw = '{"shares":[{"n":"EvaluacionSemestral","p":"D:\\\\Eval"},{"n":"Laboratorio","p":"C:\\\\Laboratorio"}]}'
    m = wf.ShareMap.from_output("h", raw, ROOT)
    assert m.eval_share == "EvaluacionSemestral"
    assert m.to_local(r"\\h\EvaluacionSemestral\Turno 1") == r"D:\Eval\Turno 1"
    assert m.to_local(r"evaluacionsemestral\Turno 1") == r"D:\Eval\Turno 1"
    assert m.to_local(r"\\h\Desconocido\x") is None
    assert m.to_local("") is None


def test_share_map_single_share_json_and_garbage() -> None:
    assert wf.ShareMap.from_output("h", '{"shares":{"n":"Laboratorio","p":"E:\\\\Lab"}}', ROOT).shares["Laboratorio"] == "E:\\Lab"
    fallback = wf.ShareMap.from_output("h", "no es json", ROOT)
    assert fallback.shares == {"Laboratorio": ROOT} and not fallback.discovered


def test_check_psrp_output_maps_errors() -> None:
    with pytest.raises(FileNotFoundError):
        wf._check_psrp_output("ERR:not-found:x\n", 1, "OK")
    with pytest.raises(PermissionError):
        wf._check_psrp_output("ERR:denied:x\n", 1, "OK")
    with pytest.raises(OSError):
        wf._check_psrp_output("ERR:other:disco lleno\n", 1, "OK")
    assert wf._check_psrp_output("ruido\nS:42\n", 0, "S:") == "42"


class RecordingRunner:
    """Registra cada guion; responde OK a las escrituras y datos a las lecturas."""

    def __init__(self, content: bytes = b"") -> None:
        self.scripts: list[str] = []
        self.content = content

    def run(self, cmd: str, timeout: float = 20.0, cancel_token=None) -> CommandResult:  # noqa: ANN001
        script = unwrap_ps_command(cmd)
        self.scripts.append(script)
        seek = re.search(r"Seek\((\d+),0\)", script)
        count = re.search(r"New-Object byte\[\] (\d+)", script)
        if count:                                           # lectura
            off, n = int(seek.group(1)) if seek else 0, int(count.group(1))
            return CommandResult("D:" + base64.b64encode(self.content[off:off + n]).decode(), "", 0, 1)
        if "FileInfo" in script:
            return CommandResult(f"S:{len(self.content)}\n", "", 0, 1)
        return CommandResult("OK\n", "", 0, 1)


def test_psrp_file_write_is_chunked_and_complete() -> None:
    runner = RecordingRunner()
    data = bytes(range(256)) * 1500                           # 384 000 bytes → 4 trozos de 96 KiB
    with wf.PsrpFile(runner, r"C:\Laboratorio\19\x.bin", "wb") as f:
        for i in range(0, len(data), 50_000):
            f.write(data[i:i + 50_000])
    payloads = b"".join(base64.b64decode(m) for s in runner.scripts for m in re.findall(r"FromBase64String\('([^']+)'", s))
    assert payloads == data
    assert "'Create'" in runner.scripts[0] and all("'Open'" in s for s in runner.scripts[1:])
    assert all(len(base64.b64encode(data[:wf.PSRP_CHUNK])) < 400_000 for _ in [0])


def test_psrp_file_empty_write_creates_file() -> None:
    runner = RecordingRunner()
    with wf.PsrpFile(runner, r"C:\Laboratorio\19\vacio.txt", "wb"):
        pass
    assert len(runner.scripts) == 1 and "'Create'" in runner.scripts[0]


def test_psrp_file_append_mode() -> None:
    runner = RecordingRunner()
    with wf.PsrpFile(runner, r"C:\Laboratorio\19\actividad.csv", "ab") as f:
        f.write(b"linea\n")
    assert "OpenOrCreate" in runner.scripts[0] and "Seek(0,2)" in runner.scripts[0]


def test_psrp_file_read_roundtrip() -> None:
    content = bytes(range(256)) * 900
    runner = RecordingRunner(content)
    with wf.PsrpFile(runner, r"C:\Laboratorio\a.bin", "rb") as f:
        got = bytearray()
        while chunk := f.read(100_000):
            got += chunk
    assert bytes(got) == content


def test_psrp_file_rejects_wrong_modes() -> None:
    with pytest.raises(ValueError):
        wf.PsrpFile(RecordingRunner(), "x", "r+b")
    f = wf.PsrpFile(RecordingRunner(), "x", "rb")
    with pytest.raises(OSError):
        f.write(b"a")
    g = wf.PsrpFile(RecordingRunner(), "x", "wb")
    with pytest.raises(OSError):
        g.read()


class FakeSmb:
    def __init__(self, covered: bool = True, error: Exception | None = None) -> None:
        self.covered, self.error, self.calls = covered, error, []

    def covers(self, path: str) -> bool:
        return self.covered

    def stat(self, path: str) -> wf.SmbStat:
        self.calls.append(("stat", path))
        if self.error:
            raise self.error
        return wf.SmbStat(7)

    def open(self, path: str, mode: str = "rb"):  # noqa: ANN201
        self.calls.append(("open", path))
        if self.error:
            raise self.error
        return object()

    def remove(self, path: str) -> None:
        self.calls.append(("remove", path))


def _channel(smb: FakeSmb | None, content: bytes = b"123") -> wf.WindowsFileChannel:
    return wf.WindowsFileChannel(RecordingRunner(content), wf.ShareMap.with_defaults("h", ROOT), smb)  # type: ignore[arg-type]


def test_router_prefers_smb_when_share_covers_path() -> None:
    smb = FakeSmb()
    ch = _channel(smb)
    assert ch.stat(r"C:\Laboratorio\a").st_size == 7 and ch.last_route == "SMB"


def test_router_uses_psrp_when_path_not_shared() -> None:
    smb = FakeSmb(covered=False)
    ch = _channel(smb, b"123456")
    assert ch.stat(r"D:\Otra\a").st_size == 6 and ch.last_route == "PSRP" and smb.calls == []


def test_router_uses_psrp_without_smb() -> None:
    ch = _channel(None, b"1234")
    assert ch.stat(r"C:\Laboratorio\a").st_size == 4 and ch.last_route == "PSRP"


def test_router_falls_back_on_connection_failure_but_not_on_path_errors() -> None:
    ch = _channel(FakeSmb(error=ConnectionResetError("caída")), b"12")
    assert ch.stat(r"C:\Laboratorio\a").st_size == 2 and ch.last_route == "PSRP" and "SMB dejó" in ch.smb_error
    from smbprotocol.exceptions import SMBOSError

    class NotFound(SMBOSError):                                # error de la ruta: no se reintenta por PSRP
        def __init__(self) -> None:                            # noqa: D107
            OSError.__init__(self, 2, "no existe")

    with pytest.raises(OSError):
        _channel(FakeSmb(error=NotFound())).stat(r"C:\Laboratorio\a")
