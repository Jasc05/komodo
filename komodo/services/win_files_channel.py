"""Canal de archivos para Windows administrado por PSRP: SMB (TCP 445) y, como respaldo, el propio PSRP.

El manual del semestral asigna SMB a los archivos de BOSGAME-SRV (recurso `\\\\<IP>\\Laboratorio`, que
publica `C:\\Laboratorio`). El resto del programa trabaja con rutas locales de Windows (`C:\\Laboratorio\\JSanchez`);
este módulo las traduce a rutas UNC del recurso compartido que las contiene.

  * `ShareMap`: nombre del recurso ↔ carpeta local, leída del propio equipo (`Win32_Share`), con valores por
    defecto si esa consulta no está permitida a la cuenta estudiantil.
  * `SmbChannel`: sesión SMB propia de cada equipo (caché de conexiones privada: no se mezcla con otros equipos
    ni se comparte con otras partes del programa). La contraseña la conserva solo la sesión de la biblioteca.
  * `PsrpFile`: lectura/escritura por trozos en Base64 sobre PSRP. Se usa SOLO cuando SMB no está disponible o la
    ruta no pertenece a ningún recurso compartido (por ejemplo, una carpeta revelada fuera de los recursos).
  * `WindowsFileChannel`: enruta cada operación al canal que corresponde y ofrece la misma interfaz mínima que
    usa el código de transferencias (`open`, `stat`, `remove`, `close`), igual que SFTP en Linux.
"""

from __future__ import annotations

import base64
import json
import ntpath
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from komodo.adapters.windows import ps_command
from komodo.adapters.windows_files import _CATCH, ps_quote
from komodo.config.constants import SMB_SHARE_EVAL, SMB_SHARE_LAB
from komodo.services.ssh_backend import CommandRunner

SHARES_SCRIPT = (
    "$r=@(Get-CimInstance Win32_Share -Filter 'Type=0'|ForEach-Object{[pscustomobject]@{n=$_.Name;p=$_.Path}});"
    "ConvertTo-Json -Compress -InputObject @{shares=$r}"
)

PSRP_CHUNK = 96 * 1024          # bytes por viaje; en Base64 queda muy por debajo del sobre WinRM (500 KB)


# ---------------------------------------------------------------------------------------------
# Recursos compartidos
# ---------------------------------------------------------------------------------------------


def _norm(path: str) -> str:
    return ntpath.normpath(path.replace("/", "\\")).rstrip("\\").casefold()


class ShareMap:
    """Correspondencia nombre de recurso SMB ↔ carpeta local en el servidor."""

    def __init__(self, host: str, shares: dict[str, str] | None = None) -> None:
        self.host = host
        self.shares: dict[str, str] = dict(shares or {})
        self.discovered = bool(shares)

    @classmethod
    def with_defaults(cls, host: str, lab_root: str) -> ShareMap:
        """Valores supuestos si no se pudo consultar el equipo: Laboratorio = carpeta base configurada."""
        m = cls(host, {SMB_SHARE_LAB: lab_root})
        m.discovered = False
        return m

    @classmethod
    def from_output(cls, host: str, raw: str, lab_root: str) -> ShareMap:
        text = raw.strip().lstrip("\ufeff")
        try:
            start, end = text.find("{"), text.rfind("}")
            data = json.loads(text[start:end + 1])
        except (ValueError, TypeError):
            return cls.with_defaults(host, lab_root)
        items = data.get("shares") if isinstance(data, dict) else None
        if isinstance(items, dict):
            items = [items]
        found = {str(i["n"]): str(i["p"]) for i in items or [] if isinstance(i, dict) and i.get("n") and i.get("p")}
        if not found:
            return cls.with_defaults(host, lab_root)
        # Si el recurso Laboratorio no apareció (consulta limitada), se completa con el valor supuesto
        found.setdefault(SMB_SHARE_LAB, lab_root)
        return cls(host, found)

    def to_unc(self, local_path: str) -> str | None:
        """`C:\\Laboratorio\\A\\b.txt` → `\\\\host\\Laboratorio\\A\\b.txt`; None si ningún recurso lo contiene."""
        target = _norm(local_path)
        best: tuple[int, str, str] | None = None
        for name, root in self.shares.items():
            base = _norm(root)
            if target == base or target.startswith(base + "\\"):
                if best is None or len(base) > best[0]:
                    best = (len(base), name, root)
        if best is None:
            return None
        _length, name, root = best
        rest = ntpath.normpath(local_path.replace("/", "\\"))[len(ntpath.normpath(root.rstrip("\\"))):].lstrip("\\")
        return "\\\\" + self.host + "\\" + name + ("\\" + rest if rest else "")

    def to_local(self, unc_or_share_path: str) -> str | None:
        """`\\\\host\\Recurso\\x` o `Recurso\\x` → ruta local del servidor; None si el recurso no se conoce."""
        text = unc_or_share_path.strip().replace("/", "\\")
        if text.startswith("\\\\"):
            parts = [p for p in text[2:].split("\\") if p]
            if len(parts) < 2:
                return None
            parts = parts[1:]                 # se descarta el nombre/IP del servidor
        else:
            parts = [p for p in text.split("\\") if p]
        if not parts:
            return None
        root = next((r for n, r in self.shares.items() if n.casefold() == parts[0].casefold()), None)
        if root is None:
            return None
        return ntpath.join(root, *parts[1:]) if len(parts) > 1 else root

    @property
    def eval_share(self) -> str | None:
        return next((n for n in self.shares if n.casefold() == SMB_SHARE_EVAL.casefold()), None)


# ---------------------------------------------------------------------------------------------
# SMB
# ---------------------------------------------------------------------------------------------


class _SmbFile:
    """Archivo SMB con la interfaz mínima de un archivo SFTP (set_pipelined y prefetch no hacen falta aquí)."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)

    def set_pipelined(self, _flag: bool = True) -> None:
        return None

    def prefetch(self, _size: int | None = None) -> None:
        return None

    def __enter__(self) -> _SmbFile:
        return self

    def __exit__(self, *exc: object) -> None:
        self._raw.close()


@dataclass
class SmbStat:
    st_size: int


class SmbChannel:
    """Sesión SMB autenticada con un servidor Windows, con caché de conexiones privada."""

    def __init__(self, host: str, port: int, shares: ShareMap, connect_timeout_s: float = 6.0) -> None:
        self.host = host
        self.port = port
        self.shares = shares
        self.connect_timeout_s = connect_timeout_s
        self._cache: dict[str, Any] = {}
        self.connected = False

    def connect(self, username: str, password: str) -> None:
        import smbclient

        smbclient.register_session(
            self.host, username=username, password=password, port=self.port, auth_protocol="ntlm",
            connection_timeout=max(2, int(self.connect_timeout_s)), connection_cache=self._cache,
        )
        self.connected = True

    def _kw(self) -> dict[str, Any]:
        return {"port": self.port, "connection_cache": self._cache}

    def covers(self, local_path: str) -> bool:
        return self.connected and self.shares.to_unc(local_path) is not None

    def open(self, local_path: str, mode: str = "rb") -> _SmbFile:
        import smbclient

        unc = self.shares.to_unc(local_path)
        if unc is None:
            raise FileNotFoundError(f"La ruta no pertenece a ningún recurso compartido: {local_path}")
        return _SmbFile(smbclient.open_file(unc, mode=mode, **self._kw()))

    def stat(self, local_path: str) -> SmbStat:
        import smbclient

        unc = self.shares.to_unc(local_path)
        if unc is None:
            raise FileNotFoundError(local_path)
        return SmbStat(st_size=int(smbclient.stat(unc, **self._kw()).st_size))

    def remove(self, local_path: str) -> None:
        import smbclient

        unc = self.shares.to_unc(local_path)
        if unc is None:
            raise FileNotFoundError(local_path)
        smbclient.remove(unc, **self._kw())

    def close(self) -> None:
        self.connected = False
        try:
            import smbclient

            smbclient.reset_connection_cache(fail_on_error=False, connection_cache=self._cache)
        except Exception:
            pass
        self._cache.clear()


# ---------------------------------------------------------------------------------------------
# Respaldo: archivos por trozos sobre PSRP
# ---------------------------------------------------------------------------------------------


def _check_psrp_output(stdout: str, exit_code: int, prefix: str) -> str:
    """Devuelve la última línea `prefix…`; convierte `ERR:<código>:<mensaje>` en la excepción de E/S adecuada."""
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    for ln in lines:
        if ln.startswith("ERR:"):
            _e, code, detail = (ln.split(":", 2) + ["", ""])[:3]
            if code == "not-found":
                raise FileNotFoundError(2, detail or "No existe el archivo en el equipo.")
            if code == "denied":
                raise PermissionError(13, detail or "Windows negó el permiso.")
            raise OSError(detail or "El equipo no pudo completar la operación de archivo.")
    if exit_code != 0:
        raise OSError("El equipo no pudo completar la operación de archivo.")
    for ln in reversed(lines):
        if ln.startswith(prefix):
            return ln[len(prefix):]
    raise OSError("El equipo no devolvió la respuesta esperada para la operación de archivo.")


class PsrpFile:
    """Archivo remoto leído o escrito por trozos con PowerShell (modos `rb`, `wb` y `ab`)."""

    def __init__(self, runner: CommandRunner, path: str, mode: str) -> None:
        if mode not in ("rb", "wb", "ab"):
            raise ValueError(f"Modo no admitido para el canal PSRP: {mode}")
        self._runner = runner
        self._path = path
        self._mode = mode
        self._offset = 0
        self._pending = bytearray()
        self._created = False
        self._closed = False

    def _run(self, script: str, prefix: str) -> str:
        res = self._runner.run(ps_command(script), timeout=90.0)
        return _check_psrp_output(res.stdout, res.exit_code, prefix)

    # --- lectura ---
    def read(self, size: int = -1) -> bytes:
        if self._mode != "rb":
            raise OSError("El archivo no está abierto para lectura.")
        if size is None or size < 0:
            size = 8 * 1024 * 1024
        out = bytearray()
        while len(out) < size:
            n = min(PSRP_CHUNK, size - len(out))
            script = (
                f"try{{$f=[IO.File]::Open({ps_quote(self._path)},'Open','Read','ReadWrite');"
                f"try{{[void]$f.Seek({self._offset},0);$b=New-Object byte[] {n};$r=$f.Read($b,0,{n});"
                "'D:'+[Convert]::ToBase64String($b,0,$r)}finally{$f.Dispose()}}" + _CATCH
            )
            data = base64.b64decode(self._run(script, "D:"))
            if not data:
                break
            out += data
            self._offset += len(data)
        return bytes(out)

    # --- escritura ---
    def write(self, data: bytes) -> int:
        if self._mode == "rb":
            raise OSError("El archivo no está abierto para escritura.")
        self._pending += data
        while len(self._pending) >= PSRP_CHUNK:
            self._flush(bytes(self._pending[:PSRP_CHUNK]))
            del self._pending[:PSRP_CHUNK]
        return len(data)

    def _flush(self, chunk: bytes) -> None:
        payload = base64.b64encode(chunk).decode("ascii")
        if self._mode == "ab":
            mode, seek = "OpenOrCreate", "[void]$f.Seek(0,2);"
        elif not self._created:
            mode, seek = "Create", ""
        else:
            mode, seek = "Open", f"[void]$f.Seek({self._offset},0);"
        script = (
            f"try{{$d=[Convert]::FromBase64String('{payload}');"
            f"$f=[IO.File]::Open({ps_quote(self._path)},'{mode}','Write','Read');"
            f"try{{{seek}$f.Write($d,0,$d.Length)}}finally{{$f.Dispose()}};'OK'}}" + _CATCH
        )
        self._run(script, "OK")
        self._created = True
        self._offset += len(chunk)

    def _touch(self) -> None:
        """Un archivo vacío abierto con `wb` debe existir al cerrarlo."""
        mode = "Create" if self._mode == "wb" else "OpenOrCreate"
        script = f"try{{[IO.File]::Open({ps_quote(self._path)},'{mode}','Write','Read').Dispose();'OK'}}" + _CATCH
        self._run(script, "OK")
        self._created = True

    def flush(self) -> None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._mode == "rb":
            return
        if self._pending:
            self._flush(bytes(self._pending))
            self._pending.clear()
        elif not self._created:
            self._touch()

    def set_pipelined(self, _flag: bool = True) -> None:
        return None

    def prefetch(self, _size: int | None = None) -> None:
        return None

    def __enter__(self) -> PsrpFile:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ---------------------------------------------------------------------------------------------
# Enrutador
# ---------------------------------------------------------------------------------------------


def _is_connection_level(exc: BaseException) -> bool:
    """Falla de la conexión SMB (no de la ruta): en ese caso se puede probar con el respaldo PSRP."""
    try:
        from smbprotocol.exceptions import SMBConnectionClosed, SMBException, SMBOSError
    except Exception:  # pragma: no cover - smbprotocol es un requisito
        return isinstance(exc, (ConnectionError, EOFError))
    if isinstance(exc, SMBOSError):
        return False
    return isinstance(exc, (SMBConnectionClosed, SMBException, ConnectionError, EOFError))


class WindowsFileChannel:
    """Interfaz de archivos de un equipo Windows con PSRP: SMB cuando se puede, PSRP cuando no."""

    kind = "smb+psrp"

    def __init__(self, runner: CommandRunner, shares: ShareMap, smb: SmbChannel | None, smb_error: str = "") -> None:
        self._runner = runner
        self.shares = shares
        self.smb = smb
        self.smb_error = smb_error
        self.last_route = ""             # «SMB» o «PSRP»: por dónde fue la última operación (evidencia)

    def _use_smb(self, path: str) -> bool:
        return self.smb is not None and self.smb.covers(path)

    def _route(self, path: str, smb_call: Callable[[SmbChannel], Any], psrp_call: Callable[[], Any]) -> Any:
        if self._use_smb(path):
            try:
                result = smb_call(self.smb)  # type: ignore[arg-type]
                self.last_route = "SMB"
                return result
            except Exception as exc:  # noqa: BLE001
                if not _is_connection_level(exc):
                    raise
                self.smb_error = f"SMB dejó de responder: {exc}"
        self.last_route = "PSRP"
        return psrp_call()

    def open(self, path: str, mode: str = "rb") -> Any:
        return self._route(path, lambda s: s.open(path, mode), lambda: PsrpFile(self._runner, path, mode))

    def stat(self, path: str) -> SmbStat:
        def via_psrp() -> SmbStat:
            script = (
                f"try{{$i=New-Object IO.FileInfo({ps_quote(path)});"
                "if(-not $i.Exists){'ERR:not-found:';exit 1};'S:'+$i.Length}" + _CATCH
            )
            res = self._runner.run(ps_command(script), timeout=30.0)
            return SmbStat(int(_check_psrp_output(res.stdout, res.exit_code, "S:")))

        return self._route(path, lambda s: s.stat(path), via_psrp)

    def remove(self, path: str) -> None:
        def via_psrp() -> None:
            script = f"try{{[IO.File]::Delete({ps_quote(path)});'OK'}}" + _CATCH
            res = self._runner.run(ps_command(script), timeout=30.0)
            _check_psrp_output(res.stdout, res.exit_code, "OK")

        self._route(path, lambda s: s.remove(path), via_psrp)

    def close(self) -> None:
        """Cierra solo lo propio del uso puntual; la sesión SMB la cierra el gestor al desconectar."""
        return None
