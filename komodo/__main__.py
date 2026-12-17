"""Permite ejecutar KOMODO con python -m komodo."""

import sys

import komodo._stdio  # noqa: F401  (primero: protege la salida estándar si no hay consola)
from komodo.app import run_safely

if __name__ == "__main__":
    sys.exit(run_safely())
