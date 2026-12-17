"""Salida estándar segura cuando KOMODO se abre sin consola (pythonw.exe, .vbs o el ejecutable sin ventana).

En ese modo `sys.stdout` y `sys.stderr` valen `None`; algunas bibliotecas escriben ahí al importarse y fallarían.
Este módulo debe importarse ANTES que cualquier otra cosa de KOMODO o de Qt.
"""

from __future__ import annotations

import os
import sys


def ensure_std_streams() -> None:
    """Sustituye los flujos ausentes por el dispositivo nulo (lo que se imprima se descarta; los errores van al log)."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - dura todo el proceso
    if sys.stdin is None:
        sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115


ensure_std_streams()
