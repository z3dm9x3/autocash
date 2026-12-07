@echo off
chcp 65001 >nul
setlocal
set "HERE=%~dp0"
for %%I in ("%HERE%..") do set "ROOT=%%~fI\"
"%ROOT%.venv\Scripts\python.exe" "%HERE%login_code.py" %*
echo.
pause
