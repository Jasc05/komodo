#!/usr/bin/env bash
# Entorno de pruebas local: servidores SSH simulados en 127.0.0.1 + KOMODO apuntando a ellos
cd "$(dirname "$0")" || exit 1
source ./venv/bin/activate
python -m tools.dev_lab.make_dev_inventory --output-dir .dev_data
python -m tools.dev_lab.server &
LAB_PID=$!
trap 'kill $LAB_PID 2>/dev/null' EXIT
sleep 3
python main.py --data-dir .dev_data
