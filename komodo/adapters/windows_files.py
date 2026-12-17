"""Guiones de PowerShell 5.1 para archivos (acciones 21 a 26): SHA-256, carpetas, copia y renombrado.

Usan .NET (`[IO.File]`, `[IO.Directory]`) con rutas literales, de modo que `[`, `]` o `*` en un nombre no
se interpretan como comodines. Cada guion es corto porque `ps_command` limita la línea a ~8000 caracteres.
El adaptador parte las listas largas en varios guiones.
"""

from __future__ import annotations

import json

from komodo.adapters.base import DeleteResult, FileHash, FileOpResponse


def ps_quote(text: str) -> str:
    """Literal de PowerShell entre comillas simples (las comillas se duplican)."""
    if not text or any(ord(c) < 32 for c in text):
        raise ValueError("La ruta contiene caracteres no permitidos.")
    return "'" + text.replace("'", "''") + "'"


def _ps_list(items: list[str]) -> str:
    return ",".join(ps_quote(i) for i in items)


def windows_hash_script(paths: list[str]) -> str:
    return (
        f"$r=@(foreach($p in @({_ps_list(paths)})){{"
        "$o=[pscustomobject]@{p=$p;h=$null;s=$null;e=$null};"
        "if(-not(Test-Path -LiteralPath $p)){$o.e='not-found'}"
        "elseif(-not(Test-Path -LiteralPath $p -PathType Leaf)){$o.e='not-file'}"
        "else{try{$o.h=(Get-FileHash -LiteralPath $p -Algorithm SHA256 -ErrorAction Stop).Hash.ToLower();"
        "$o.s=[int64](Get-Item -LiteralPath $p -Force).Length}catch{$o.e='denied'}};$o});"
        "ConvertTo-Json -Compress -Depth 3 -InputObject @{r=$r}"
    )


def parse_windows_hashes(raw: str, paths: list[str]) -> dict[str, FileHash]:
    result: dict[str, FileHash] = {p: FileHash(path=p, error="error") for p in paths}
    try:
        data = json.loads(raw.strip().lstrip("﻿"))
    except (ValueError, TypeError):
        return result
    items = data.get("r") if isinstance(data, dict) else None
    if isinstance(items, dict):
        items = [items]
    for item in items or []:
        if not isinstance(item, dict) or item.get("p") not in result:
            continue
        path = item["p"]
        digest = str(item.get("h") or "").lower()
        if item.get("e"):
            result[path] = FileHash(path=path, error=str(item["e"]))
        elif len(digest) == 64 and isinstance(item.get("s"), (int, float)):
            result[path] = FileHash(path=path, sha256=digest, size_b=int(item["s"]))
    return result


_CATCH = (
    "catch{$c='error';if($_.Exception -is [UnauthorizedAccessException]){$c='denied'}"
    "elseif($_.Exception -is [IO.FileNotFoundException] -or $_.Exception -is [IO.DirectoryNotFoundException]){$c='not-found'}"
    "elseif($_.Exception -is [IO.IOException] -and $_.Exception.Message -match 'exist'){$c='exists'};"
    "'ERR:'+$c+':'+$_.Exception.Message;exit 1}"
)


def windows_mkdir_script(paths: list[str]) -> str:
    return (
        f"try{{foreach($p in @({_ps_list(paths)})){{[IO.Directory]::CreateDirectory($p)|Out-Null}};'OK'}}{_CATCH}"
    )


def windows_copy_script(pairs: list[tuple[str, str]], overwrite: bool) -> str:
    flat = [x for pair in pairs for x in pair]
    flag = "$true" if overwrite else "$false"
    return (
        f"try{{$a=@({_ps_list(flat)});"
        "for($i=0;$i -lt $a.Count;$i+=2){$s=$a[$i];$d=$a[$i+1];"
        "if(-not(Test-Path -LiteralPath $s -PathType Leaf)){'ERR:not-found:';exit 1};"
        f"if(-not {flag} -and (Test-Path -LiteralPath $d)){{'ERR:exists:';exit 1}};"
        f"[IO.File]::Copy($s,$d,{flag})}};'OK'}}{_CATCH}"
    )


def windows_move_script(source: str, target: str, overwrite: bool) -> str:
    flag = "$true" if overwrite else "$false"
    return (
        f"try{{$s={ps_quote(source)};$d={ps_quote(target)};"
        "if(-not(Test-Path -LiteralPath $s -PathType Leaf)){'ERR:not-found:';exit 1};"
        "if(Test-Path -LiteralPath $d){"
        f"if(-not {flag}){{'ERR:exists:';exit 1}};[IO.File]::Replace($s,$d,$null)}}"
        f"else{{[IO.File]::Move($s,$d)}};'OK'}}{_CATCH}"
    )


_OP_MESSAGES = {
    "exists": "Ya existe un elemento con ese nombre en el destino.",
    "not-found": "El origen no existe o no es un archivo.",
    "denied": "Windows negó el permiso para esa operación.",
    "error": "El equipo no pudo completar la operación.",
}


def parse_windows_file_op(command: str, stdout: str, exit_code: int) -> FileOpResponse:
    """`OK` es la única señal de éxito; `ERR:<código>:<mensaje>` explica el fallo."""
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    if lines and lines[-1] == "OK" and exit_code == 0:
        return FileOpResponse(ok=True, command=command)
    code, detail = "error", ""
    for ln in lines:
        if ln.startswith("ERR:"):
            parts = ln.split(":", 2)
            code = parts[1] or "error"
            detail = parts[2][:160] if len(parts) > 2 else ""
    message = _OP_MESSAGES.get(code, _OP_MESSAGES["error"])
    return FileOpResponse(ok=False, code=code, message=f"{message} {detail}".strip(), command=command)


# --- Borrado controlado (acción 28) -----------------------------------------------------------


def windows_delete_script(items: list[tuple[str, str]]) -> str:
    """Archivos con `[IO.File]::Delete` y carpetas solo vacías con `Delete($p,$false)`; los enlaces no se tocan."""
    flat = _ps_list([part for kind, path in items for part in (kind, path)])
    for kind, _path in items:
        if kind not in ("f", "d"):
            raise ValueError("Tipo de elemento no permitido.")
    return (
        f"$a=@({flat});$r=@();"
        "for($n=0;$n -lt $a.Count;$n+=2){$k=$a[$n];$p=$a[$n+1];$o=@{p=$p;ok=$false;e=$null};"
        "try{"
        "if(-not(Test-Path -LiteralPath $p)){$o.e='not-found'}"
        "elseif((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint){$o.e='link'}"
        "elseif($k -eq 'f'){if([IO.File]::Exists($p)){[IO.File]::Delete($p);$o.ok=-not [IO.File]::Exists($p)}else{$o.e='not-file'}}"
        "else{if([IO.Directory]::Exists($p)){"
        "if([IO.Directory]::GetFileSystemEntries($p).Length -eq 0){[IO.Directory]::Delete($p,$false);"
        "$o.ok=-not [IO.Directory]::Exists($p)}else{$o.e='not-empty'}}else{$o.e='not-dir'}}"
        "}catch [UnauthorizedAccessException]{$o.e='denied'}catch{$o.e='error'};"
        "$r+=$o};"
        "ConvertTo-Json -Compress -Depth 3 -InputObject @{r=$r}"
    )


def parse_windows_deletes(raw: str, items: list[tuple[str, str]]) -> dict[str, DeleteResult]:
    result = {path: DeleteResult(path=path, error="error") for _kind, path in items}
    try:
        data = json.loads(raw.strip().lstrip("\ufeff"))
    except (ValueError, TypeError):
        return result
    rows = data.get("r") if isinstance(data, dict) else None
    if isinstance(rows, dict):
        rows = [rows]
    for row in rows or []:
        if isinstance(row, dict) and row.get("p") in result:
            path = row["p"]
            result[path] = DeleteResult(path=path, ok=bool(row.get("ok")),
                                        error=None if row.get("ok") else str(row.get("e") or "error"))
    return result
