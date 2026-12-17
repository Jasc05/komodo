"""Archivos del laboratorio local (acciones 21 a 25): SFTP real y órdenes de hash/copia sobre el sandbox.

SOLO para pruebas. Las rutas del equipo simulado (`/srv/laboratorio/<ID>/…` en Linux y
`C:\\Laboratorio\\<ID>\\…` en Windows) se traducen a la carpeta real del sandbox del dev_lab; cualquier
otra ruta se rechaza como lo haría un permiso denegado.

Variables de entorno para inyectar fallos (se leen en cada operación):
  DEVLAB_SFTP_DELAY=0.01          pausa (s) tras cada bloque escrito/leído: transferencias lentas observables
  DEVLAB_FAULT_SFTP_CORRUPT=1     el SFTP altera un byte al escribir o leer → las sumas no coinciden
  DEVLAB_FAULT_SFTP_DENIED=1      el SFTP niega abrir archivos para escribir
  DEVLAB_FAULT_SFTP_FULL=1        el SFTP falla al escribir después de 64 KiB (disco lleno)
  DEVLAB_FAULT_SFTP_OFF=1         el equipo no ofrece el subsistema SFTP
  DEVLAB_FAULT_COPY_CORRUPT=1     la orden de copia deja el archivo copiado con un byte distinto
  DEVLAB_FAULT_FILES_DENIED=1     las órdenes de carpetas/copia responden «permission denied»
  Acción 31: cualquier ruta `X:\\...` que no sea C:\\Laboratorio se sirve desde `<sandbox>/_reveal/X/...` (fuera del
  espacio del estudiante). Una carpeta cuyo nombre contenga «SinPermiso» responde «acceso denegado».
  DEVLAB_FAULT_DELETE_NAME=texto  (acción 28) los archivos cuyo nombre contenga «texto» no se pueden borrar (denegado)
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import time
from pathlib import Path

import paramiko

_PREFIX = re.compile(r"^(?:/srv/laboratorio|/?[A-Za-z]:/Laboratorio)(?:/(.*))?$", re.IGNORECASE)
_DRIVE = re.compile(r"^/?([A-Za-z]):(?:/(.*))?$")


def map_path(sandbox: Path, remote: str) -> Path | None:
    """Ruta del equipo simulado → ruta real en el sandbox (None si queda fuera del espacio permitido)."""
    norm = remote.replace("\\", "/")
    m = _PREFIX.match(norm)
    if not m:
        return _reveal_path(sandbox, norm)
    rest = (m.group(1) or "").strip("/")
    target = sandbox.joinpath(*[p for p in rest.split("/") if p]) if rest else sandbox
    return target


def _reveal_path(sandbox: Path, norm: str) -> Path | None:
    """Acción 31: `D:/Entrega/x` → `<sandbox>/_reveal/D/Entrega/x` (None si la carpeta «no da permiso»)."""
    m = _DRIVE.match(norm)
    if not m:
        return None
    parts = [p for p in (m.group(2) or "").split("/") if p]
    if any("sinpermiso" in p.lower() for p in parts):
        return None
    return sandbox.joinpath("_reveal", m.group(1).upper(), *parts)


def reveal_listing(sandbox: Path, script: str) -> str:
    """Imita `windows_reveal_script`: lista la carpeta pedida tal cual, marcando enlaces."""
    import json
    from datetime import datetime

    path = _literals(script.split("$p=", 1)[1].split(";$rev=", 1)[0])[0]
    data: dict = {"err": None, "real": None, "trunc": False, "entries": []}
    norm = path.replace("\\", "/")
    if any("sinpermiso" in p.lower() for p in norm.split("/")):
        data["err"] = "denied"
        return json.dumps(data) + "\n"
    real = _reveal_path(sandbox, norm)
    if real is None or not real.exists():
        data["err"] = "not-found"
    elif not real.is_dir():
        data["err"] = "not-dir"
    else:
        limit = int(re.search(r"-gt (\d+)\)", script).group(1)) if re.search(r"-gt (\d+)\)", script) else 500
        data["real"] = path.rstrip("\\") if len(path) > 3 else path
        entries = sorted(os.scandir(real), key=lambda e: e.name)
        data["trunc"] = len(entries) > limit
        for e in entries[:limit]:
            link = e.is_symlink()
            folder = e.is_dir(follow_symlinks=False)
            st = e.stat(follow_symlinks=False)
            data["entries"].append({
                "n": e.name, "d": folder, "l": link, "s": None if folder else st.st_size,
                "m": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "t": os.readlink(e.path) if link else "",
            })
    return json.dumps(data) + "\n"


def _delay() -> None:
    try:
        pause = float(os.environ.get("DEVLAB_SFTP_DELAY", "0") or 0)
    except ValueError:
        pause = 0
    if pause > 0:
        time.sleep(pause)


# ---------------------------------------------------------------------------------------------
# SFTP
# ---------------------------------------------------------------------------------------------


class _Handle(paramiko.SFTPHandle):
    def __init__(self, flags: int = 0) -> None:
        super().__init__(flags)
        self.written = 0

    def stat(self):
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def chattr(self, attr):
        return paramiko.SFTP_OK

    def read(self, offset, length):
        _delay()
        data = super().read(offset, length)
        if (os.environ.get("DEVLAB_FAULT_SFTP_CORRUPT") == "1" and offset == 0
                and isinstance(data, bytes) and data):
            data = bytes([data[0] ^ 0xFF]) + data[1:]
        return data

    def write(self, offset, data):
        _delay()
        if os.environ.get("DEVLAB_FAULT_SFTP_FULL") == "1" and self.written >= 64 * 1024:
            return paramiko.SFTP_FAILURE
        if os.environ.get("DEVLAB_FAULT_SFTP_CORRUPT") == "1" and offset == 0 and data:
            data = bytes([data[0] ^ 0xFF]) + data[1:]
        self.written += len(data)
        return super().write(offset, data)


class DevLabSFTP(paramiko.SFTPServerInterface):
    """Servidor SFTP sobre el sandbox del equipo (la raíz virtual es la carpeta de laboratorio)."""

    def __init__(self, server, *args, **kwargs) -> None:
        super().__init__(server, *args, **kwargs)
        self.sandbox: Path = server.sandbox

    def _real(self, path: str) -> Path | None:
        return map_path(self.sandbox, path)

    @staticmethod
    def _errno(exc: OSError) -> int:
        return paramiko.SFTPServer.convert_errno(exc.errno)

    def list_folder(self, path):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            out = []
            for name in sorted(os.listdir(real)):
                attr = paramiko.SFTPAttributes.from_stat(os.lstat(real / name), name)
                out.append(attr)
            return out
        except OSError as exc:
            return self._errno(exc)

    def stat(self, path):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(real))
        except OSError as exc:
            return self._errno(exc)

    def lstat(self, path):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            return paramiko.SFTPAttributes.from_stat(os.lstat(real))
        except OSError as exc:
            return self._errno(exc)

    def open(self, path, flags, attr):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR))
        if writing and os.environ.get("DEVLAB_FAULT_SFTP_DENIED") == "1":
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            fd = os.open(real, flags, 0o666)
        except OSError as exc:
            return self._errno(exc)
        if flags & os.O_WRONLY:
            mode = "ab" if flags & os.O_APPEND else "wb"
        elif flags & os.O_RDWR:
            mode = "a+b" if flags & os.O_APPEND else "r+b"
        else:
            mode = "rb"
        handle = _Handle(flags)
        handle.filename = str(real)
        handle.readfile = handle.writefile = os.fdopen(fd, mode)
        return handle

    def remove(self, path):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            os.remove(real)
        except OSError as exc:
            return self._errno(exc)
        return paramiko.SFTP_OK

    def rename(self, oldpath, newpath):
        old, new = self._real(oldpath), self._real(newpath)
        if old is None or new is None:
            return paramiko.SFTP_PERMISSION_DENIED
        if new.exists():
            return paramiko.SFTP_FAILURE
        try:
            os.rename(old, new)
        except OSError as exc:
            return self._errno(exc)
        return paramiko.SFTP_OK

    def mkdir(self, path, attr):
        real = self._real(path)
        if real is None:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            os.mkdir(real)
        except OSError as exc:
            return self._errno(exc)
        return paramiko.SFTP_OK

    def chattr(self, path, attr):
        return paramiko.SFTP_OK


# ---------------------------------------------------------------------------------------------
# Órdenes de archivos por SSH (exec): se reconocen por los marcadores de los comandos reales
# ---------------------------------------------------------------------------------------------


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_entry(sandbox: Path, remote: str) -> tuple[str, str | None, int | None]:
    """(código, sha, tamaño): not-found / not-file / denied / ok."""
    real = map_path(sandbox, remote)
    if real is None:
        return "denied", None, None
    if not real.exists():
        return "not-found", None, None
    if not real.is_file():
        return "not-file", None, None
    try:
        return "ok", _sha(real), real.stat().st_size
    except OSError:
        return "denied", None, None


def _copy_one(src: Path, dst: Path) -> None:
    shutil.copy2(src, dst)
    if os.environ.get("DEVLAB_FAULT_COPY_CORRUPT") == "1" and dst.stat().st_size > 0:
        data = bytearray(dst.read_bytes())
        data[0] ^= 0xFF
        dst.write_bytes(bytes(data))


def _delete_one(sandbox: Path, kind: str, remote: str) -> tuple[bool, str | None]:
    """Borrado de UN elemento como lo hace el comando real: sin seguir enlaces, carpetas solo vacías."""
    real = map_path(sandbox, remote)
    if real is None:
        return False, "denied"
    if real.is_symlink():
        return False, "link"
    if not real.exists():
        return False, "not-found"
    blocked = os.environ.get("DEVLAB_FAULT_DELETE_NAME", "")
    if kind == "f":
        if not real.is_file():
            return False, "not-file"
        if blocked and blocked in real.name:
            return False, "denied"
        real.unlink()
        return True, None
    if not real.is_dir():
        return False, "not-dir"
    try:
        real.rmdir()
    except OSError:
        return False, "not-empty"
    return True, None


def linux_files(sandbox: Path, cmd: str) -> tuple[str, str, int] | None:
    """Hash, carpetas, copia y renombrado de Linux; None si el comando no es de estas acciones."""
    if "kd() {" in cmd:
        tail = cmd.split("; }; ", 1)[1] if "; }; " in cmd else ""
        words = [w for w in shlex.split(tail) if w != ";"]
        out = []
        for kind, remote in zip(words[1::3], words[2::3], strict=False):
            ok, why = _delete_one(sandbox, kind, remote)
            out.append(f"##D\t{remote}" if ok else f"##F\t{why}\t{remote}")
        return "\n".join(out) + "\n", "", 0
    if "sha256sum --" in cmd and "for p in " in cmd:
        listed = cmd.split("for p in ", 1)[1].split("; do ", 1)[0]
        out = []
        for remote in shlex.split(listed):
            code, digest, size = _hash_entry(sandbox, remote)
            out.append(f"##H\t{digest}\t{size}\t{remote}" if code == "ok" else f"##E\t{code}\t{remote}")
        return "\n".join(out) + "\n", "", 0
    denied = os.environ.get("DEVLAB_FAULT_FILES_DENIED") == "1"
    if cmd.startswith("export LC_ALL=C; mkdir -p -- "):
        if denied:
            return "", "mkdir: cannot create directory: Permission denied\n", 1
        listed = cmd[len("export LC_ALL=C; mkdir -p -- "):].split(" && echo", 1)[0]
        for remote in shlex.split(listed):
            real = map_path(sandbox, remote)
            if real is None:
                return "", "mkdir: cannot create directory: Permission denied\n", 1
            real.mkdir(parents=True, exist_ok=True)
        return "##OK\n", "", 0
    if "cp -p -- " in cmd:
        if denied:
            return "", "cp: cannot create regular file: Permission denied\n", 1
        overwrite = "[ ! -e" not in cmd
        tail = cmd[cmd.index("cp -p -- "):].split(" && echo", 1)[0]
        pairs = []
        for piece in tail.split(" && "):
            words = shlex.split(piece)
            pairs.append((words[3], words[4]))
        for src_r, dst_r in pairs:
            src, dst = map_path(sandbox, src_r), map_path(sandbox, dst_r)
            if src is None or dst is None:
                return "", "cp: Permission denied\n", 1
            if not src.is_file():
                return "##ERR not-found\n", "", 0
            if not overwrite and dst.exists():
                return "##ERR exists\n", "", 0
            try:
                _copy_one(src, dst)
            except OSError as exc:
                return "##ERR error\n", f"cp: {exc.strerror}\n", 1
        return "##OK\n", "", 0
    if " mv -f -- " in cmd or "; mv -f -- " in cmd:
        if denied:
            return "", "mv: Permission denied\n", 1
        overwrite = "[ ! -e" not in cmd
        parts = shlex.split(cmd.split("mv -f -- ", 1)[1].split(" && echo", 1)[0])
        src, dst = map_path(sandbox, parts[0]), map_path(sandbox, parts[1])
        if src is None or dst is None:
            return "", "mv: Permission denied\n", 1
        if not src.is_file():
            return "##ERR not-found\n", "", 0
        if not overwrite and dst.exists():
            return "##ERR exists\n", "", 0
        os.replace(src, dst)
        return "##OK\n", "", 0
    return None


_LITERAL = re.compile(r"'((?:[^']|'')*)'")


def _literals(text: str) -> list[str]:
    return [m.replace("''", "'") for m in _LITERAL.findall(text)]


def windows_files(sandbox: Path, script: str) -> tuple[str, str, int] | None:
    """Hash, carpetas, copia y renombrado de Windows; None si el guion no es de estas acciones."""
    import json

    if "Get-FileHash" in script and "foreach($p in @(" in script:
        listed = script.split("foreach($p in @(", 1)[1].split(")){", 1)[0]
        rows = []
        for remote in _literals(listed):
            code, digest, size = _hash_entry(sandbox, remote)
            rows.append({"p": remote, "h": digest, "s": size, "e": None if code == "ok" else code})
        return json.dumps({"r": rows}) + "\n", "", 0
    denied = os.environ.get("DEVLAB_FAULT_FILES_DENIED") == "1"

    def err(code: str, msg: str = "") -> tuple[str, str, int]:
        return f"ERR:{code}:{msg}\n", "", 1

    if "$rev=@{err=$null" in script:
        return reveal_listing(sandbox, script), "", 0
    if "[IO.File]::Delete(" in script:
        items = _literals(script.split("$a=@(", 1)[1].split(");$r=@()", 1)[0])
        rows = []
        for kind, remote in zip(items[0::2], items[1::2], strict=False):
            ok, why = _delete_one(sandbox, kind, remote)
            rows.append({"p": remote, "ok": ok, "e": why})
        return json.dumps({"r": rows}) + "\n", "", 0
    if "[IO.Directory]::CreateDirectory" in script:
        if denied:
            return err("denied", "Access to the path is denied.")
        listed = script.split("foreach($p in @(", 1)[1].split(")){", 1)[0]
        for remote in _literals(listed):
            real = map_path(sandbox, remote)
            if real is None:
                return err("denied", "Access to the path is denied.")
            real.mkdir(parents=True, exist_ok=True)
        return "OK\n", "", 0
    if "[IO.File]::Copy(" in script:
        if denied:
            return err("denied", "Access to the path is denied.")
        overwrite = "[IO.File]::Copy($s,$d,$true)" in script
        items = _literals(script.split("$a=@(", 1)[1].split(");for", 1)[0])
        for src_r, dst_r in zip(items[0::2], items[1::2], strict=False):
            src, dst = map_path(sandbox, src_r), map_path(sandbox, dst_r)
            if src is None or dst is None:
                return err("denied", "Access to the path is denied.")
            if not src.is_file():
                return err("not-found")
            if not overwrite and dst.exists():
                return err("exists")
            try:
                _copy_one(src, dst)
            except OSError as exc:
                return err("error", exc.strerror or "")
        return "OK\n", "", 0
    if "[IO.File]::Move(" in script or "[IO.File]::Replace(" in script:
        if denied:
            return err("denied", "Access to the path is denied.")
        overwrite = "if(-not $true)" in script
        src_r, dst_r = _literals(script.split("$s=", 1)[1])[:2]
        src, dst = map_path(sandbox, src_r), map_path(sandbox, dst_r)
        if src is None or dst is None:
            return err("denied", "Access to the path is denied.")
        if not src.is_file():
            return err("not-found")
        if dst.exists() and not overwrite:
            return err("exists")
        os.replace(src, dst)
        return "OK\n", "", 0
    return None
