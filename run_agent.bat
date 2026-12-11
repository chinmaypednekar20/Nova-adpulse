@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run_agent.py %*
) else (
    python run_agent.py %*
)

echo.
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Agent execution failed with exit code %ERRORLEVEL%.
) else (
    echo [OK] Agent execution completed.
)
pause
