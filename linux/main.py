# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""汕头大学网络工具箱 - 主入口（Linux 版）

整合 SSH 隧道管理 + 校园网认证 + SSHFS 挂载 三个功能，
支持 PyInstaller 打包（--onefile/--onedir）或直接以 python3 main.py 运行。
"""
import sys
import os

# 确保能 import 同目录模块（PyInstaller 打包后也能正常工作）
if getattr(sys, "frozen", False):
    sys.path.insert(0, sys._MEIPASS)
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QPalette, QColor

from config import ConfigManager
from main_window import MainWindow
from tray_icon import TrayIcon
from theme import GLOBAL_QSS, COLOR_BG, COLOR_TEXT


def get_app_icon():
    """获取应用图标：优先 icon.png（Linux 标准），回退 icon.ico，再回退空 QIcon"""
    # PyInstaller 打包后：图标在 _MEIPASS 临时目录；开发环境在项目根目录
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    for name in ("icon.png", "icon.ico"):
        icon_path = os.path.join(base, name)
        if os.path.exists(icon_path):
            return QIcon(icon_path)
    return QIcon()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("汕头大学网络工具箱")
    app.setQuitOnLastWindowClosed(False)  # 关闭窗口不退出程序（最小化到托盘）

    # v1.0.2：强制使用 fusion 风格，禁用 Windows native style
    # 原因：QMessageBox 等对话框在 Windows native style 下不受 QSS 完全控制，
    # 导致 QMessageBox 出现黑色背景。fusion 风格让 QSS 完全控制所有控件外观。
    app.setStyle("fusion")

    # v1.0.2：设置应用调色板为白底深色文字，作为 QSS 的兜底（部分控件如
    # QMessageBox 在某些 Qt 版本下仍会读取 QPalette 而非 QSS）
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(COLOR_BG))
    palette.setColor(QPalette.Base, QColor("#FFFFFF"))
    palette.setColor(QPalette.Text, QColor(COLOR_TEXT))
    palette.setColor(QPalette.WindowText, QColor(COLOR_TEXT))
    palette.setColor(QPalette.ButtonText, QColor(COLOR_TEXT))
    palette.setColor(QPalette.ToolTipText, QColor(COLOR_TEXT))
    palette.setColor(QPalette.Active, QPalette.Base, QColor("#FFFFFF"))
    palette.setColor(QPalette.Inactive, QPalette.Base, QColor("#FFFFFF"))
    app.setPalette(palette)

    # 应用半透明马卡龙配色主题
    app.setStyleSheet(GLOBAL_QSS)

    # 设置应用图标（优先 icon.png，多尺寸自动适配）
    app.setWindowIcon(get_app_icon())

    # 初始化核心组件
    config_manager = ConfigManager()

    # 创建托盘
    tray = TrayIcon()

    # 创建主窗口
    window = MainWindow(config_manager, tray)

    # 托盘信号 → 主窗口行为
    tray.show_window_requested.connect(window.showNormal)
    tray.show_window_requested.connect(window.activateWindow)
    tray.linkage_requested.connect(window._on_linkage)
    tray.quit_requested.connect(window.force_quit)

    # 显示主窗口
    window.show()

    # 启动时自动执行联动（如果设置中开启）
    if config_manager.get_global("auto_linkage_on_launch", False):
        QTimer.singleShot(2000, window.auto_linkage)

    exit_code = app.exec()

    # 退出前清理所有资源
    window.cleanup()
    tray.hide()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
