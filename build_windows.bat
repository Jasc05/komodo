@echo off
chcp 65001 >nul
cd /d "%~dp0"
call .\venv\Scripts\activate.bat
pyinstaller komodo.spec --noconfirm --clean
echo.
echo Ejecutable listo en dist\KOMODO.exe
echo Comprueba con:  dist\KOMODO.exe --selftest
pause
