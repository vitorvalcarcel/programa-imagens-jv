@echo off
chcp 65001 > nul
cd /d "%~dp0"
title Analise de Lagartas - PIBIC
echo Iniciando servidor local e abrindo navegador...

where py > nul 2>&1
if %errorlevel%==0 (
    py app\servidor.py
    goto :check_err
)

where python > nul 2>&1
if %errorlevel%==0 (
    python app\servidor.py
    goto :check_err
)

echo.
echo Python nao encontrado. Instale o Python 3.10+ marcando "Add Python to PATH".
pause
exit /b 1

:check_err
if errorlevel 1 (
    echo.
    echo Erro ao iniciar o servidor.
    pause
)
