# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""开机自启动管理（Windows 注册表方式）

完全基于参考 ssh_tunnel_manager/autostart.py，APP_NAME 改为 "StuNetworkToolbox"。
"""
import os
import sys
import winreg

APP_NAME = "StuNetworkToolbox"


def get_app_executable_path():
    """获取当前可执行文件路径"""
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后
        return sys.executable
    # 开发环境：用 pythonw 运行 main.py
    return f'"{sys.executable}" "{os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py"))}"'


def is_autostart_enabled():
    """检查是否已启用开机自启"""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        )
        try:
            winreg.QueryValueEx(key, APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            winreg.CloseKey(key)
            return False
    except Exception as e:
        print(f"检查自启失败: {e}")
        return False


def enable_autostart():
    """启用开机自启"""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_app_executable_path())
        winreg.CloseKey(key)
        return True
    except Exception as e:
        print(f"启用自启失败: {e}")
        return False


def disable_autostart():
    """禁用开机自启"""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        try:
            winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass
        winreg.CloseKey(key)
        return True
    except Exception as e:
        print(f"禁用自启失败: {e}")
        return False


def toggle_autostart(enabled):
    if enabled:
        return enable_autostart()
    else:
        return disable_autostart()
