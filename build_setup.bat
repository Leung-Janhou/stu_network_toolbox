@echo off
REM 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)  |  Copyright (c) 2026
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ============================================================
REM   汕头大学网络工具箱 - 一键打包脚本（目录模式 + Inno Setup）
REM ============================================================
REM   产物：Output\汕头大学网络工具箱-Setup-1.0.3.exe
REM ============================================================

set "PROJ_DIR=%~dp0"
set "ISCC_EXE=D:\Inno Setup 6\ISCC.exe"
set "APP_NAME=汕头大学网络工具箱"

cd /d "%PROJ_DIR%"

echo ============================================
echo   汕头大学网络工具箱 - 打包流程开始
echo ============================================
echo.

REM ===== 0. 检查环境 =====
echo [步骤 0/4] 环境检查...

if not exist "plink.exe" (
    echo [警告] 未找到 plink.exe！
    echo 请从 PuTTY 官网下载 plink.exe 并放置在当前目录:
    echo   https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html
    pause
    exit /b 1
)

if not exist "%ISCC_EXE%" (
    echo [错误] 未找到 Inno Setup 编译器: %ISCC_EXE%
    echo 请安装 Inno Setup 6 到 D:\Inno Setup 6\
    pause
    exit /b 1
)

py --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.8+
    pause
    exit /b 1
)

echo   ✓ plink.exe     OK
echo   ✓ Inno Setup    OK
echo   ✓ Python        OK
echo.

REM ===== 1. 关闭残留进程 =====
echo [步骤 1/4] 关闭残留进程...
taskkill /im "%APP_NAME%.exe" /f /t >nul 2>&1
taskkill /im "plink.exe" /f /t >nul 2>&1
taskkill /im "sshfs-win.exe" /f /t >nul 2>&1
timeout /t 1 /nobreak >nul
echo   ✓ 完成
echo.

REM ===== 2. 清理旧构建 =====
echo [步骤 2/4] 清理旧构建产物...
if exist "build" rmdir /s /q "build" 2>nul
if exist "dist" rmdir /s /q "dist" 2>nul
if exist "Output" rmdir /s /q "Output" 2>nul
echo   ✓ 完成
echo.

REM ===== 3. 安装依赖 =====
echo [步骤 3/4] 安装 Python 依赖...
py -m pip install -r requirements.txt --quiet --upgrade
if errorlevel 1 (
    echo [错误] 依赖安装失败
    pause
    exit /b 1
)
echo   ✓ 完成
echo.

REM ===== 4.1 PyInstaller 目录模式打包 =====
echo [步骤 4/4] 开始打包...
echo.
echo   --- 阶段 A: PyInstaller 目录模式 ---
py -m PyInstaller build.spec --noconfirm
if errorlevel 1 (
    echo [错误] PyInstaller 打包失败
    pause
    exit /b 1
)
if not exist "dist\%APP_NAME%\%APP_NAME%.exe" (
    echo [错误] PyInstaller 产物未找到: dist\%APP_NAME%\%APP_NAME%.exe
    pause
    exit /b 1
)
echo   ✓ PyInstaller 完成
echo.

REM ===== 4.2 Inno Setup 编译安装包 =====
echo   --- 阶段 B: Inno Setup 编译安装包 ---
"%ISCC_EXE%" installer.iss
if errorlevel 1 (
    echo [错误] Inno Setup 编译失败
    pause
    exit /b 1
)
echo   ✓ Inno Setup 完成
echo.

REM ===== 完成 =====
echo ============================================
echo   打包完成！
echo ============================================
echo   安装包位于:
echo     %PROJ_DIR%Output\%APP_NAME%-Setup-1.0.3.exe
echo.
echo   PyInstaller 目录位于:
echo     %PROJ_DIR%dist\%APP_NAME%\
echo ============================================
echo.

if exist "Output\%APP_NAME%-Setup-1.0.3.exe" (
    explorer "Output"
)

pause
endlocal
