@echo off
rem KOMODO - abre la aplicacion SIN dejar la terminal abierta.
rem (Para que ni siquiera parpadee una ventana negra, usa KOMODO.vbs con doble clic.)
cd /d "%~dp0"
if not exist ".\venv\Scripts\pythonw.exe" (
    echo No se encontro el entorno virtual: .\venv\Scripts\pythonw.exe
    echo Crealo con:  python -m venv venv   y luego:  pip install -r requirements.txt
    pause
    exit /b 1
)
start "" ".\venv\Scripts\pythonw.exe" main.py %*
exit /b 0
