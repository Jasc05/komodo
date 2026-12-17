"""Listado de carpetas del estudiante sobre el sandbox real del dev_lab (acción 20). SOLO pruebas.

Imita la salida de los comandos de KOMODO pero resolviendo rutas de verdad sobre el sandbox, de
modo que un enlace simbólico que escapa se detecta igual que lo haría `realpath` en el equipo.
Con DEVLAB_DEMO_LINK=1 se crea un enlace `enlace_fuera` que apunta fuera del espacio (para la demo).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import tempfile
from datetime import datetime
from pathlib import Path


def _demo_link(student_dir: Path) -> None:
    if os.environ.get("DEVLAB_DEMO_LINK") != "1" or not student_dir.is_dir():
        return
    link = student_dir / "enlace_fuera"
    if not link.exists() and not link.is_symlink():
        outside = Path(tempfile.gettempdir()) / "komodo_fuera_del_espacio"
        outside.mkdir(exist_ok=True)
        link.symlink_to(outside)


def _scan(student_dir: Path, rel: list[str]):
    """(error, real_root, real_path, entradas) — la misma lógica de contención que el comando real."""
    if not student_dir.is_dir():
        return "no-root", None, None, []
    real_root = student_dir.resolve()
    try:
        real = real_root.joinpath(*rel).resolve(strict=True)
    except (OSError, RuntimeError):
        return "not-found", real_root, None, []
    if real != real_root and real_root not in real.parents:
        return "outside", real_root, real, []
    if not real.is_dir():
        return "not-dir", real_root, real, []
    return None, real_root, real, sorted(os.scandir(real), key=lambda e: e.name)


def _stamp(entry: os.DirEntry) -> str:
    return datetime.fromtimestamp(entry.stat(follow_symlinks=False).st_mtime).strftime("%Y-%m-%d %H:%M")


def _remote(real_root: Path, real: Path, remote_root: str, sep: str) -> str:
    parts = real.relative_to(real_root).parts if real == real_root or real_root in real.parents else ()
    return remote_root + "".join(sep + p for p in parts)


def linux_listing(sandbox: Path, cmd: str) -> str:
    root_m = re.search(r"r=\$\(rp (.+?)\) \|\|", cmd)
    tgt_m = re.search(r"t=\$\(rp (.+?)\) \|\|", cmd)
    if not root_m or not tgt_m:
        return "##ERR no-root\n"
    root_arg, target_arg = shlex.split(root_m.group(1))[0], shlex.split(tgt_m.group(1))[0]
    rel = [p for p in target_arg[len(root_arg):].split("/") if p]
    student_dir = sandbox / root_arg.rstrip("/").split("/")[-1]
    _demo_link(student_dir)
    err, real_root, real, entries = _scan(student_dir, rel)
    out: list[str] = []
    if err:
        out.append(f"##ERR {err}")
        if real_root is not None:
            out.append(f"##ROOT {root_arg}")
        if err == "outside" and real is not None:
            out.append(f"##REAL {real}")
        return "\n".join(out) + "\n"
    out += [f"##ROOT {root_arg}", f"##REAL {_remote(real_root, real, root_arg, '/')}", "##LIST"]
    body = ""
    for e in entries:
        if e.is_symlink():
            kind, size, link = "l", 0, os.readlink(e.path)
        elif e.is_dir(follow_symlinks=False):
            kind, size, link = "d", 4096, ""
        elif e.is_file(follow_symlinks=False):
            kind, size, link = "f", e.stat(follow_symlinks=False).st_size, ""
        else:
            kind, size, link = "p", 0, ""
        body += f"{kind}\t{size}\t{_stamp(e)}\t{link}\t{e.name}\0"
    return "\n".join(out) + "\n" + body + "\n##END\n"


def windows_listing(sandbox: Path, script: str) -> str:
    root_m = re.search(r"\$root='((?:[^']|'')*)';\$rel=@\((.*?)\);", script)
    if not root_m:
        return json.dumps({"err": "no-root", "root": None, "real": None, "entries": []}) + "\n"
    root_arg = root_m.group(1).replace("''", "'")
    rel = [r.replace("''", "'") for r in re.findall(r"'((?:[^']|'')*)'", root_m.group(2))]
    student_dir = sandbox / re.split(r"[\\/]", root_arg.rstrip("\\/"))[-1]
    _demo_link(student_dir)
    err, real_root, real, entries = _scan(student_dir, rel)
    data: dict = {"err": err, "root": root_arg if real_root else None, "real": None, "entries": []}
    if err is None:
        data["real"] = _remote(real_root, real, root_arg, "\\")
        for e in entries:
            link = e.is_symlink()
            data["entries"].append({
                "n": e.name, "d": e.is_dir(follow_symlinks=False), "l": link,
                "s": None if e.is_dir(follow_symlinks=False) else e.stat(follow_symlinks=False).st_size,
                "m": _stamp(e), "t": os.readlink(e.path) if link else "",
            })
    return json.dumps(data) + "\n"
