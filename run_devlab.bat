@echo off
chcp 65001 >nul
title KOMODO - Entorno de pruebas local
cd /d "%~dp0"
call .\venv\Scripts\activate.bat
echo Generando inventario de pruebas en .dev_data ...
python -m tools.dev_lab.make_dev_inventory --output-dir .dev_data
echo Iniciando servidores SSH locales (ventana aparte: ahi aparece la contrasena de pruebas)...
start "KOMODO dev_lab (servidores SSH locales)" cmd /k "call .\venv\Scripts\activate.bat && python -m tools.dev_lab.server"
timeout /t 3 /nobreak >nul
echo Abriendo KOMODO contra el entorno de pruebas (sin terminal propia)...
start "" ".\venv\Scripts\pythonw.exe" main.py --data-dir .dev_data
