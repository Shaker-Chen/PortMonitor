@echo off
REM ============================================================
REM  build.bat — 一键打包 Port Monitor 为便携 exe
REM  生成: dist\PortMonitor.exe (单文件, 双击即用, 自动请求管理员权限)
REM ============================================================
chcp 65001 >nul
setlocal

echo [1/3] 检查依赖...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo 依赖安装失败,请检查网络或 Python 环境。
    pause
    exit /b 1
)

echo [2/3] 清理旧的构建产物...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist PortMonitor.spec del /q PortMonitor.spec

echo [3/3] 开始打包 (单文件 + 管理员权限 + 无控制台)...
REM 排除 numpy/scipy/mkl 等无关重型库,避免 Anaconda 环境把 exe 撑到 200MB+
python -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --uac-admin ^
    --name PortMonitor ^
    --collect-data customtkinter ^
    --hidden-import psutil ^
    --exclude-module numpy ^
    --exclude-module scipy ^
    --exclude-module pandas ^
    --exclude-module matplotlib ^
    --exclude-module mkl ^
    --exclude-module PIL ^
    --exclude-module PyQt5 ^
    --exclude-module PySide2 ^
    --exclude-module IPython ^
    --exclude-module notebook ^
    --exclude-module sympy ^
    --exclude-module numba ^
    --exclude-module tornado ^
    main.py

if errorlevel 1 (
    echo.
    echo 打包失败,请查看上方错误信息。
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  打包完成!  便携程序位置: dist\PortMonitor.exe
echo  直接拷贝该 exe 到任意 Windows 10/11 电脑双击即可运行。
echo ============================================================
echo.
pause
