"""Recorrido de un árbol del espacio del estudiante, carpeta por carpeta, sin seguir enlaces.

Lo usan las acciones 26 (restaurar), 27 y 28 (temporales). Cada carpeta se pide con `list_folder`, que
resuelve la ruta REAL y rechaza lo que salga del espacio; los enlaces se listan pero no se recorren.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from komodo.adapters.base import EntryKind
from komodo.core.results import ErrorCode
from komodo.core.tasks import CancelToken
from komodo.core.validators import MAX_PATH_DEPTH, validate_path_segment
from komodo.services.remote_files import RemoteFiles, fail


@dataclass
class TreeNode:
    path: str                  # relativo a la base del recorrido, con «/»
    name: str
    kind: EntryKind
    size_b: int = 0
    modified: str | None = None
    real: str = ""             # ruta real en el equipo (vacía si el nombre no es seguro)
    problem: str = ""          # enlace, nombre no permitido, demasiado profundo…


@dataclass
class Tree:
    base_real: str = ""
    nodes: list[TreeNode] = field(default_factory=list)
    truncated: bool = False
    dirs_seen: int = 0


def walk_tree(
    rf: RemoteFiles, root: str, base: list[str], max_dirs: int, max_nodes: int,
    cancel_token: CancelToken | None = None, skip_top: set[str] | None = None,
) -> Tree:
    """Lista `base` y todas sus subcarpetas (ancho en profundidad). Tope de carpetas y elementos."""
    top = rf.resolve_dir(root, base)
    tree = Tree(base_real=top.real)
    real_of: dict[tuple[str, ...], str] = {(): top.real}
    stack: list[list[str]] = [[]]
    while stack:
        rel = stack.pop()
        if cancel_token is not None and cancel_token.is_cancelled():
            raise InterruptedError("Operación cancelada por el usuario.")
        directory = top if not rel else rf.resolve_dir(root, [*base, *rel])
        real_of[tuple(rel)] = directory.real
        tree.dirs_seen += 1
        for entry in sorted(directory.listing.entries, key=lambda e: e.name):
            shown = "/".join([*rel, entry.name])
            if len(tree.nodes) >= max_nodes:
                tree.truncated = True
                break
            node = TreeNode(path=shown, name=entry.name, kind=entry.kind, size_b=entry.size_b or 0,
                            modified=entry.modified)
            valid, _why = validate_path_segment(entry.name)
            if skip_top is not None and not rel and entry.name in skip_top:
                continue
            if not valid:
                node.problem = "nombre no permitido: se muestra pero no se toca"
            elif entry.kind == EntryKind.SYMLINK:
                node.problem = "enlace: no se sigue ni se toca"
            elif entry.kind == EntryKind.OTHER:
                node.problem = "elemento especial: no se toca"
            else:
                node.real = rf.join(directory.real, entry.name)
                if entry.kind == EntryKind.FOLDER:
                    if len(base) + len(rel) + 1 > MAX_PATH_DEPTH:
                        node.problem = "demasiado profunda: no se recorre"
                    elif tree.dirs_seen + len(stack) >= max_dirs:
                        raise fail(ErrorCode.INVALID_INPUT, f"Hay más de {max_dirs} subcarpetas.",
                                   "Usa una carpeta con menos niveles o límpiala por partes.")
                    else:
                        stack.append([*rel, entry.name])
            tree.nodes.append(node)
    return tree
