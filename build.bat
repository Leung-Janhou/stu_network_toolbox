@echo off
REM 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)  |  Copyright (c) 2026
chcp 65001 >nul
echo ============================================
echo   汕头大学网络工具箱 - 打包脚本
echo ============================================
echo.

REM 检查 plink.exe
if not exist "plink.exe" (
    echo [警告] 未找到 plink.exe！
    echo 请从 PuTTY 官网下载 plink.exe 并放置在当前目录:
    echo https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html
    echo.
    pause
    exit /b 1
)

REM 检查 Python 环境
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.8+
    pause
    exit /b 1
)

REM 安装依赖
echo [1/3] 安装依赖...
pip install -r requirements.txt
if errorlevel 1 (
    echo [错误] 依赖安装失败
    pause
    exit /b 1
)

REM 清理旧构建
echo [2/3] 清理旧构建产物...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"

REM 执行打包
echo [3/3] 开始打包...
pyinstaller build.spec --noconfirm
if errorlevel 1 (
    echo [错误] 打包失败
    pause
    exit /b 1
)

echo.
echo ============================================
echo   打包完成！
echo   可执行文件位于: dist\汕头大学网络工具箱.exe
echo ============================================
echo.
pause
