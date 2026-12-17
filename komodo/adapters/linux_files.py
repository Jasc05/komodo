"""Órdenes de archivos para Linux (acciones 21 a 26): sumas SHA-256, carpetas, copia y renombrado.

Cada función devuelve el TEXTO del comando (rutas siempre entrecomilladas con `shlex.quote`) y hay
un intérprete puro de la salida, para probarlos sin un equipo. Las rutas que llegan aquí ya fueron
resueltas dentro del espacio del estudiante por `list_folder`; aun así se rechazan caracteres de control.
"""

from __future__ import annotations

import shlex

from komodo.adapters.base import DeleteResult, FileHash, FileOpResponse

PERMISSION_HINTS = (
    "permission denied", "operation not permitted", "read-only file system", "access denied",
)


def check_path(path: str) -> None:
    """Rechaza rutas vacías o con caracteres de control antes de armar un comando."""
    if not path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ValueError("La ruta contiene caracteres no permitidos.")


def _quote_all(paths: list[str]) -> str:
    for p in paths:
        check_path(p)
    return " ".join(shlex.quote(p) for p in paths)


# --- Sumas de comprobación --------------------------------------------------------------------


def linux_hash_command(paths: list[str]) -> str:
    """Una línea por archivo: `##H<TAB>sha<TAB>tamaño<TAB>ruta` o `##E<TAB>motivo<TAB>ruta`."""
    return (
        "export LC_ALL=C; "
        f"for p in {_quote_all(paths)}; do "
        "if [ ! -e \"$p\" ]; then printf '##E\\tnot-found\\t%s\\n' \"$p\"; "
        "elif [ ! -f \"$p\" ]; then printf '##E\\tnot-file\\t%s\\n' \"$p\"; "
        "elif h=$(sha256sum -- \"$p\" 2>/dev/null); then h=${h#\\\\}; "
        "printf '##H\\t%s\\t%s\\t%s\\n' \"${h%% *}\" \"$(wc -c < \"$p\" | tr -d ' ')\" \"$p\"; "
        "else printf '##E\\tdenied\\t%s\\n' \"$p\"; fi; done"
    )


def parse_hashes(raw: str, paths: list[str]) -> dict[str, FileHash]:
    """Interpreta las líneas `##H`/`##E`; una ruta sin línea queda como error (nunca se inventa)."""
    result: dict[str, FileHash] = {p: FileHash(path=p, error="error") for p in paths}
    for line in raw.splitlines():
        fields = line.split("\t", 3)
        if fields[0] == "##H" and len(fields) == 4:
            _, digest, size, path = fields
            if path in result and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest.lower()):
                try:
                    result[path] = FileHash(path=path, sha256=digest.lower(), size_b=int(size))
                except ValueError:
                    pass
        elif fields[0] == "##E" and len(fields) == 3 and fields[2] in result:
            result[fields[2]] = FileHash(path=fields[2], error=fields[1])
    return result


# --- Carpetas, copia y renombrado ---------------------------------------------------------------


def linux_mkdir_command(paths: list[str]) -> str:
    return f"export LC_ALL=C; mkdir -p -- {_quote_all(paths)} && echo '##OK' || echo '##ERR error'"


def linux_copy_command(pairs: list[tuple[str, str]], overwrite: bool) -> str:
    parts = ["export LC_ALL=C"]
    for src, dst in pairs:
        s, d = _quote_all([src]), _quote_all([dst])
        parts.append(f"[ -f {s} ] || {{ echo '##ERR not-found'; exit 0; }}")
        if not overwrite:
            parts.append(f"[ ! -e {d} ] || {{ echo '##ERR exists'; exit 0; }}")
    copies = " && ".join(f"cp -p -- {_quote_all([s])} {_quote_all([d])}" for s, d in pairs)
    parts.append(f"{copies} && echo '##OK' || echo '##ERR error'")
    return "; ".join(parts)


def linux_move_command(source: str, target: str, overwrite: bool) -> str:
    s, d = _quote_all([source]), _quote_all([target])
    parts = ["export LC_ALL=C", f"[ -f {s} ] || {{ echo '##ERR not-found'; exit 0; }}"]
    if not overwrite:
        parts.append(f"[ ! -e {d} ] || {{ echo '##ERR exists'; exit 0; }}")
    parts.append(f"mv -f -- {s} {d} && echo '##OK' || echo '##ERR error'")
    return "; ".join(parts)


_OP_MESSAGES = {
    "exists": "Ya existe un elemento con ese nombre en el destino.",
    "not-found": "El origen no existe o no es un archivo.",
    "denied": "El sistema negó el permiso para esa operación.",
    "error": "El equipo no pudo completar la operación.",
}


def parse_file_op(command: str, stdout: str, stderr: str, exit_code: int) -> FileOpResponse:
    """`##OK` es la única señal de éxito: el código de salida por sí solo no basta."""
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    blob = f"{stderr}\n{stdout}".lower()
    if "##OK" in lines and exit_code == 0:
        return FileOpResponse(ok=True, command=command)
    code = "error"
    for ln in lines:
        if ln.startswith("##ERR "):
            code = ln[6:].strip() or "error"
    if code == "error" and any(h in blob for h in PERMISSION_HINTS):
        code = "denied"
    detail = stderr.strip().splitlines()[-1][:160] if stderr.strip() else ""
    message = _OP_MESSAGES.get(code, _OP_MESSAGES["error"])
    return FileOpResponse(ok=False, code=code, message=f"{message} {detail}".strip(), command=command)


# --- Borrado controlado (acción 28) -----------------------------------------------------------

_KD_DEF = (
    "kd() { k=$1; p=$2; "
    "if [ -L \"$p\" ]; then printf '##F\\tlink\\t%s\\n' \"$p\"; "
    "elif [ ! -e \"$p\" ]; then printf '##F\\tnot-found\\t%s\\n' \"$p\"; "
    "elif [ \"$k\" = f ]; then "
    "if [ -f \"$p\" ]; then if rm -f -- \"$p\" 2>/dev/null; then printf '##D\\t%s\\n' \"$p\"; "
    "else printf '##F\\tdenied\\t%s\\n' \"$p\"; fi; else printf '##F\\tnot-file\\t%s\\n' \"$p\"; fi; "
    "else if [ -d \"$p\" ]; then if rmdir -- \"$p\" 2>/dev/null; then printf '##D\\t%s\\n' \"$p\"; "
    "else printf '##F\\tnot-empty\\t%s\\n' \"$p\"; fi; else printf '##F\\tnot-dir\\t%s\\n' \"$p\"; fi; fi; }"
)


def linux_delete_command(items: list[tuple[str, str]]) -> str:
    """`kd f|d ruta` por elemento: archivos con `rm -f` y carpetas solo con `rmdir` (jamás recursivo ni `-r`)."""
    calls = []
    for kind, path in items:
        check_path(path)
        if kind not in ("f", "d"):
            raise ValueError("Tipo de elemento no permitido.")
        calls.append(f"kd {kind} {shlex.quote(path)} ;")
    return f"export LC_ALL=C; {_KD_DEF}; " + " ".join(calls)


def parse_deletes(raw: str, items: list[tuple[str, str]]) -> dict[str, DeleteResult]:
    """`##D ruta` = borrado; `##F motivo ruta` = no borrado. Sin línea → error: nunca se supone éxito."""
    result = {path: DeleteResult(path=path, error="error") for _kind, path in items}
    for line in raw.splitlines():
        fields = line.split("\t", 2)
        if fields[0] == "##D" and len(fields) >= 2 and fields[1] in result:
            result[fields[1]] = DeleteResult(path=fields[1], ok=True)
        elif fields[0] == "##F" and len(fields) == 3 and fields[2] in result:
            result[fields[2]] = DeleteResult(path=fields[2], error=fields[1])
    return result
