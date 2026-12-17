#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
source ./venv/bin/activate
pyinstaller komodo.spec --noconfirm --clean
echo "Ejecutable listo en dist/KOMODO  (prueba: ./dist/KOMODO --selftest)"
