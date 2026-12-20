@echo off
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not defined CARRIERSELECTOR_LANG set "CARRIERSELECTOR_LANG=zh"

set "PY=%ROOT%.venv\Scripts\python.exe"
set "PYW=%ROOT%.venv\Scripts\pythonw.exe"
set "CLI_SCRIPT=%ROOT%engine\core\carrier_app.py"
set "GUI_SCRIPT=%ROOT%scripts\gui_app_zh.py"

if /i "%~1"=="--cli" (
    if not exist "%PY%" (
        echo 错误：未找到 Python 虚拟环境：%PY%
        echo 请确认 CarrierSelector\.venv 目录完整。
        pause
        exit /b 1
    )
    if not exist "%CLI_SCRIPT%" (
        echo 错误：未找到命令行核心脚本：%CLI_SCRIPT%
        pause
        exit /b 1
    )
    shift
    set "CLI_ARGS="
    goto :collect_args
)

set "APP_EXE="
if exist "%ROOT%dist\CarrierSelector.Avalonia.exe" set "APP_EXE=%ROOT%dist\CarrierSelector.Avalonia.exe"
if not defined APP_EXE (
    for /d %%D in ("%ROOT%dist\*") do (
        if not defined APP_EXE if exist "%%~fD\CarrierSelector.Avalonia.exe" set "APP_EXE=%%~fD\CarrierSelector.Avalonia.exe"
    )
)
if not defined APP_EXE (
    for /d %%D in ("%ROOT%artifacts\*") do (
        if not defined APP_EXE if exist "%%~fD\CarrierSelector.Avalonia.exe" set "APP_EXE=%%~fD\CarrierSelector.Avalonia.exe"
    )
)
if defined APP_EXE (
    echo 正在打开已构建的 CarrierSelector.Avalonia.exe：%APP_EXE%
    start "" "%APP_EXE%" --lang "%CARRIERSELECTOR_LANG%" %*
    exit /b 0
)

if not exist "%PY%" (
    echo 错误：未找到 Python 虚拟环境：%PY%
    echo 请确认 CarrierSelector\.venv 目录完整。
    pause
    exit /b 1
)
if not exist "%GUI_SCRIPT%" (
    echo 错误：未找到中文图形界面脚本：%GUI_SCRIPT%
    pause
    exit /b 1
)

cd /d "%ROOT%"
echo 正在启动 CarrierSelector 7.1.1（简体中文版）...
if exist "%PYW%" (
    start "" "%PYW%" "%GUI_SCRIPT%" %*
) else (
    start "" "%PY%" "%GUI_SCRIPT%" %*
)
exit /b 0

:collect_args
if "%~1"=="" goto :run_cli
if defined CLI_ARGS (
    set "CLI_ARGS=%CLI_ARGS% "%~1""
) else (
    set "CLI_ARGS="%~1""
)
shift
goto :collect_args

:run_cli
cd /d "%ROOT%engine\core"
echo 提示：正在启动 v7.1.1 冻结核心命令行工具（engine\core\carrier_app.py，保留原版逻辑）。
"%PY%" "%CLI_SCRIPT%" %CLI_ARGS%
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo 程序异常退出（退出码：%EXIT_CODE%）。
    pause
)
exit /b %EXIT_CODE%
