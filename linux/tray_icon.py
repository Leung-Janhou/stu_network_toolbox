# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""统一系统托盘图标管理（Linux 版）

优先使用 icon.png（Linux 标准），回退 icon.ico；
若均不存在，则回退到动态彩色"工"字图标。
状态颜色变化通过 tooltip 文字体现。

注意：原生 GNOME 需要 AppIndicator 扩展才显示托盘图标；
KDE / Cinnamon / XFCE 开箱即用。
"""
import os
import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QAction
from PySide6.QtWidgets import QSystemTrayIcon, QMenu

from theme import (
    COLOR_GREEN_SOLID, COLOR_YELLOW_SOLID,
    COLOR_CORAL_SOLID, COLOR_GRAY_SOLID,
)


def _get_icon_path():
    """获取图标路径：优先 icon.png，回退 icon.ico（兼容 PyInstaller _MEIPASS 与开发环境）"""
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    for name in ("icon.png", "icon.ico"):
        path = os.path.join(base, name)
        if os.path.exists(path):
            return path
    return os.path.join(base, "icon.png")


def create_status_icon(color, text=""):
    """用代码生成纯色托盘图标（回退方案：icon.ico 不存在时使用）

    color: (R, G, B) 元组或 QColor
    text:  可选的叠加文字
    """
    if isinstance(color, tuple):
        color = QColor(*color)
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))  # 透明背景
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    # 画圆形底色
    painter.setBrush(color)
    painter.setPen(QColor(255, 255, 255))
    painter.drawEllipse(4, 4, 56, 56)
    # 叠加文字
    if text:
        painter.setPen(QColor(255, 255, 255))
        font = painter.font()
        font.setPointSize(20)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pix.rect(), 0x84, text)  # AlignCenter
    painter.end()
    return QIcon(pix)


# 预定义状态图标颜色（马卡龙配色：将十六进制颜色转换为 RGB 元组）
def _hex_to_rgb(hex_color):
    """将 #RRGGBB 格式转为 (R, G, B) 元组"""
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


ICON_COLORS = {
    "all_ok":   _hex_to_rgb(COLOR_GREEN_SOLID),    # 薄荷绿（全部正常）
    "partial":  _hex_to_rgb(COLOR_YELLOW_SOLID),   # 鹅黄（部分正常）
    "all_bad":  _hex_to_rgb(COLOR_CORAL_SOLID),     # 珊瑚红（全部异常）
    "idle":     _hex_to_rgb(COLOR_GRAY_SOLID),      # 浅灰（空闲）
}


class TrayIcon(QObject):
    """统一系统托盘图标控制器

    v1.0.1：默认使用 icon.ico 作为托盘图标（校徽）。
            若 icon.ico 不存在，则回退到动态彩色"工"字图标。
            状态信息通过 tooltip 文字体现。

    信号:
        show_window_requested():  请求显示主窗口
        linkage_requested():      请求一键联动
        quit_requested():         请求退出程序
    """

    show_window_requested = Signal()
    linkage_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tray = QSystemTrayIcon(parent=parent)
        # v1.0.1：优先使用 icon.ico，找不到则回退到动态彩色图标
        icon_path = _get_icon_path()
        self._app_icon = QIcon(icon_path) if os.path.exists(icon_path) else None
        # 备用动态彩色图标（仅在 icon.ico 不可用时使用）
        self.icons = {k: create_status_icon(v, "工") for k, v in ICON_COLORS.items()}
        if self._app_icon is not None and not self._app_icon.isNull():
            self.tray.setIcon(self._app_icon)
        else:
            self.tray.setIcon(self.icons["idle"])
        self.tray.setToolTip("汕头大学网络工具箱 · Leung Janhou")
        self._build_menu()
        self.tray.show()

    def _build_menu(self):
        menu = QMenu()

        self.action_show = QAction("显示主窗口", menu)
        self.action_show.triggered.connect(self.show_window_requested.emit)
        menu.addAction(self.action_show)

        menu.addSeparator()

        self.action_linkage = QAction("🚀 一键联动", menu)
        self.action_linkage.triggered.connect(self.linkage_requested.emit)
        menu.addAction(self.action_linkage)

        menu.addSeparator()

        self.action_quit = QAction("退出", menu)
        self.action_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(self.action_quit)

        self.tray.setContextMenu(menu)
        # 左键单击 / 双击 → 显示主窗口
        self.tray.activated.connect(self._on_activated)

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window_requested.emit()

    def update_status(self, tunnel_count, account_status, mount_count):
        """根据三个功能状态更新托盘 tooltip

        v1.0.1：图标始终使用 icon.ico（校徽），不随状态切换。
                状态信息通过 tooltip 文字体现。

        参数说明：
        - tunnel_count: (已连接数, 总数) 元组
        - account_status: 认证状态字符串（"success"/"failed"/"idle"/"authenticating"）
        - mount_count: (已挂载数, 总数) 元组
        """
        # 计算各项是否"正常"
        tunnel_ok = tunnel_count[0] > 0 and tunnel_count[0] == tunnel_count[1] and tunnel_count[1] > 0
        account_ok = account_status == "success"
        mount_ok = mount_count[0] > 0 and mount_count[0] == mount_count[1] and mount_count[1] > 0

        # 收集所有"已启用且需要监控"的功能
        statuses = []
        if tunnel_count[1] > 0:
            statuses.append(tunnel_ok)
        if account_status not in ("idle",):
            statuses.append(account_ok)
        if mount_count[1] > 0:
            statuses.append(mount_ok)

        if not statuses:
            # 空闲
            self._set_icon_if_needed("idle")
            self.tray.setToolTip("汕头大学网络工具箱 · Leung Janhou（空闲）")
        elif all(statuses):
            # 全部正常
            self._set_icon_if_needed("all_ok")
            tip = f"汕头大学网络工具箱（全部正常 · 隧道 {tunnel_count[0]}/{tunnel_count[1]}"
            tip += f"，挂载 {mount_count[0]}/{mount_count[1]}，认证: {account_status}）"
            self.tray.setToolTip(tip)
        elif not any(statuses):
            # 全部异常
            self._set_icon_if_needed("all_bad")
            self.tray.setToolTip("汕头大学网络工具箱 · Leung Janhou（全部异常）")
        else:
            # 部分正常
            self._set_icon_if_needed("partial")
            tip = f"汕头大学网络工具箱（部分异常 · 隧道 {tunnel_count[0]}/{tunnel_count[1]}"
            tip += f"，挂载 {mount_count[0]}/{mount_count[1]}，认证: {account_status}）"
            self.tray.setToolTip(tip)

    def _set_icon_if_needed(self, status_key):
        """v1.0.1：设置托盘图标

        - 如果 icon.ico 可用，始终使用 icon.ico（不随状态变化）
        - 如果 icon.ico 不可用（开发环境缺失），回退到动态彩色图标
        """
        if self._app_icon is not None and not self._app_icon.isNull():
            # 优先使用 icon.ico，不切换
            if self.tray.icon().isNull():
                self.tray.setIcon(self._app_icon)
        else:
            # 回退方案：使用动态彩色图标
            self.tray.setIcon(self.icons[status_key])

    def show_message(self, title, message, duration=3000):
        """显示气泡通知"""
        self.tray.showMessage(title, message, QSystemTrayIcon.Information, duration)

    def hide(self):
        self.tray.hide()
