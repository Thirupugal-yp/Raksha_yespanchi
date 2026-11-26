@echo off
title UnifAI Master Environment Configurator
cd /d "%~dp0"
echo ============================================================
echo   UnifAI Enterprise - Configuring all components from .env
echo ============================================================
python configure_env.py %*
if %ERRORLEVEL% equ 0 (
    echo.
    echo [SUCCESS] Everything configured and synchronized successfully!
) else (
    echo.
    echo [ERROR] Configuration encountered an issue.
)
pause

