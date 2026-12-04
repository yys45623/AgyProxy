@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "agy_proxy.py"
) else (
    start "" python "agy_proxy.py"
)
