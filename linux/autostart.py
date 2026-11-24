# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""开机自启动管理（Linux XDG Autostart 规范）

通过在 ~/.config/autostart/ 写入 .desktop 文件实现开机自启，
GNOME / KDE / Cinnamon / XFCE 等主流桌面环境均遵循该规范。

接口与 Windows 版保持一致：
    is_autostart_enabled() / enable_autostart() / disable_autostart() / toggle_autostart()
"""
import os
import sys

APP_NAME = "StuNetworkToolbox"
APP_GENERIC_NAME = "汕头大学网络工具箱"


def _get_config_home():
    """获取用户配置根目录（遵循 XDG Base Directory 规范）"""
    return os.environ.get(
        "XDG_CONFIG_HOME",
        os.path.join(os.path.expanduser("~"), ".config"),
    )


def get_desktop_file_path():
    """获取 XDG autostart .desktop 文件路径"""
    return os.path.join(_get_config_home(), "autostart", f"{APP_NAME}.desktop")


def get_app_executable_path():
    """获取当前可执行文件路径（写入 .desktop 的 Exec 字段）"""
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后
        return sys.executable
    # 开发环境：用 python3 运行 main.py
    return f'"{sys.executable}" "{os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py"))}"'


def _get_icon_field():
    """获取 .desktop 的 Icon 字段：优先用项目内 icon.png 的绝对路径"""
    base = os.path.dirname(os.path.abspath(__file__))
    icon = os.path.join(base, "icon.png")
    if os.path.exists(icon):
        return icon
    return APP_NAME  # 回退到按主题名查找（配合 install.sh 安装的 hicolor 图标）


def _build_desktop_content():
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_GENERIC_NAME}",
        "GenericName=Campus Network Toolbox",
        "Comment=校园网认证 · SSH 隧道 · SSHFS 挂载 一体化工具箱",
        f"Exec={get_app_executable_path()}",
        f"Icon={_get_icon_field()}",
        "Terminal=false",
        "Categories=Network;Utility;",
        "StartupNotify=false",
        "X-GNOME-Autostart-enabled=true",
        "",
    ])


def is_autostart_enabled():
    """检查是否已启用开机自启（.desktop 文件存在且未被 Hidden 禁用）"""
    path = get_desktop_file_path()
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        # Hidden=true 或 X-GNOME-Autostart-enabled=false 视为已禁用
        if "Hidden=true" in content:
            return False
        if "X-GNOME-Autostart-enabled=false" in content:
            return False
        return True
    except Exception as e:
        print(f"检查自启失败: {e}")
        return False


def enable_autostart():
    """启用开机自启（写入 autostart .desktop 文件）"""
    try:
        path = get_desktop_file_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(_build_desktop_content())
        return True
    except Exception as e:
        print(f"启用自启失败: {e}")
        return False


def disable_autostart():
    """禁用开机自启（删除 autostart .desktop 文件）"""
    try:
        path = get_desktop_file_path()
        if os.path.exists(path):
            os.remove(path)
        return True
    except Exception as e:
        print(f"禁用自启失败: {e}")
        return False


def toggle_autostart(enabled):
    if enabled:
        return enable_autostart()
    else:
        return disable_autostart()
