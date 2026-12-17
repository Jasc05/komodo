"""SMB real (NTLM, SMB2) contra un servidor impacket local: conexión, lectura con SHA-256, errores de credenciales.

Solo prueba el cliente `SmbChannel` con la biblioteca real; no sustituye la prueba contra BOSGAME-SRV.
Se omite si impacket no está instalado (es una dependencia solo de desarrollo).
"""

from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("impacket")

from komodo.core.errors import translate_exception  # noqa: E402
from komodo.core.results import ErrorCode  # noqa: E402
from komodo.services.win_files_channel import ShareMap, SmbChannel  # noqa: E402

NT_HASH = "faeadadbabe0bd943e688517dcd4935b"  # NT hash de la contraseña de prueba «12345678a» (solo en pruebas)
SERVER = """
import sys
from impacket import smbserver
root, port = sys.argv[1], int(sys.argv[2])
s = smbserver.SimpleSMBServer(listenAddress="127.0.0.1", listenPort=port)
s.addShare("Laboratorio", root)
s.addCredential("Semestral", 1000, "aad3b435b51404eeaad3b435b51404ee", sys.argv[3])
s.setSMB2Support(True)
s.start()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def smb_server(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("share")
    payload = os.urandom(2_500_000)
    (root / "datos.bin").write_bytes(payload)
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-c", SERVER, str(root), str(port), NT_HASH],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.2)
    else:
        proc.kill()
        pytest.skip("No arrancó el servidor SMB de prueba")
    yield port, payload
    proc.kill()


def _channel(port: int) -> SmbChannel:
    return SmbChannel("127.0.0.1", port, ShareMap("127.0.0.1", {"Laboratorio": r"C:\Laboratorio"}))


def test_smb_read_matches_sha256(smb_server) -> None:
    port, payload = smb_server
    ch = _channel(port)
    ch.connect("Semestral", "12345678a")
    try:
        path = r"C:\Laboratorio\datos.bin"
        assert ch.covers(path) and not ch.covers(r"C:\Otra\x")
        assert ch.stat(path).st_size == len(payload)
        digest = hashlib.sha256()
        with ch.open(path, "rb") as f:
            f.set_pipelined(True)
            f.prefetch(len(payload))
            while block := f.read(65536):
                digest.update(block)
        assert digest.hexdigest() == hashlib.sha256(payload).hexdigest()
    finally:
        ch.close()


def test_smb_wrong_password_maps_to_auth_failed(smb_server) -> None:
    port, _ = smb_server
    ch = _channel(port)
    with pytest.raises(Exception) as err:  # noqa: PT011
        ch.connect("Semestral", "contraseña-incorrecta")
    info = translate_exception(err.value, {"target": "BOSGAME-SRV", "user": "Semestral", "protocol_label": "SMB"})
    assert info.code == ErrorCode.AUTH_FAILED
    assert "contraseña-incorrecta" not in repr(info)


def test_smb_missing_file_is_oserror(smb_server) -> None:
    port, _ = smb_server
    ch = _channel(port)
    ch.connect("Semestral", "12345678a")
    try:
        with pytest.raises(OSError):
            ch.stat(r"C:\Laboratorio\no_existe.txt")
    finally:
        ch.close()


def test_sources_do_not_embed_the_lab_password() -> None:
    """El manual prohíbe contraseñas en el código fuente de la app (los tests usan una de prueba propia)."""
    root = Path(__file__).resolve().parents[1] / "komodo"
    banned = ("12345678a", "12345\"", "12345'")
    hits = [str(p) for p in root.rglob("*.py") if any(b in p.read_text(encoding="utf-8", errors="ignore") for b in banned)]
    assert hits == []
