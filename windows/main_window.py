# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""主窗口：QTabWidget 承载三个标签页 + 联动逻辑 + 设置页

核心功能：
1. SSH 隧道 / 校园网认证 / SSHFS 挂载 三标签页
2. 一键联动：登录 → 等待 → 启动隧道 → 启动挂载
3. 校园网 IP 白名单检测（联动触发条件）
4. 设置页：全局配置管理 + 配置导入/导出

v1.0.1 新增：
- 纯白底色 + 校徽水印背景（居中显示，高透明度不影响使用）
- 系统托盘图标使用 icon.ico
"""
import os
import sys
import json
import socket
import time
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QFont, QPixmap, QPainter
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
    QLabel, QLineEdit, QSpinBox, QCheckBox, QPushButton, QFileDialog,
    QGroupBox, QTextEdit, QTabWidget, QMessageBox, QListWidget,
    QListWidgetItem, QSplitter, QDialog, QFrame, QComboBox, QScrollArea,
)

from config import (ConfigManager, EXPORTABLE_MODULES,
                    APP_NAME, APP_VERSION, APP_AUTHOR, APP_COPYRIGHT)
from ssh_tunnel.manager import TunnelManager
from sshfs_mount.manager import MountManager
from smb_service.manager import SmbManager
from smb_service.worker import STATUS_RUNNING as SMB_STATUS_RUNNING, STATUS_STOPPED as SMB_STATUS_STOPPED
from smb_connection.manager import SmbConnectionManager
from smb_connection.worker import STATUS_CONNECTED as SMB_CONN_CONNECTED
from net_auth.scheduler import AuthScheduler
from net_auth.auth_worker import STATUS_SUCCESS, STATUS_FAILED, STATUS_AUTHENTICATING, STATUS_IDLE
from net_auth.flow_monitor import FlowMonitor
from tabs.ssh_tunnel_tab import SshTunnelTab
from tabs.net_auth_tab import NetAuthTab
from tabs.flow_widget import FlowPanel
from tabs.sshfs_mount_tab import SshfsMountTab
from tabs.smb_tab import SmbTab
from tabs.smb_connection_tab import SmbConnectionTab
from theme import (
    primary_button_style, success_button_style, danger_button_style,
    status_card_style, CARD_BORDER_COLORS,
    STATUS_COLORS, COLOR_TEXT, COLOR_TEXT_LIGHT,
    COLOR_GRAY_SOLID, COLOR_BLUE_SOLID, COLOR_GREEN_SOLID,
    COLOR_YELLOW_SOLID, COLOR_CORAL_SOLID, COLOR_PURPLE_SOLID,
    COLOR_PINK_SOLID, MACARON_MINT,
)
import autostart


def _get_resource_path(filename):
    """获取打包资源的绝对路径（兼容 PyInstaller _MEIPASS 与开发环境）"""
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)


def _load_watermark():
    """加载校徽水印 QPixmap（如果存在），返回 None 表示不显示水印"""
    path = _get_resource_path("watermark.png")
    if os.path.exists(path):
        pm = QPixmap(path)
        if not pm.isNull():
            return pm
    return None


class WatermarkWidget(QWidget):
    """v1.0.2：带校徽水印背景的 central widget

    继承自 QWidget 并重写 paintEvent，在自身绘制：
    1. 白色底色（覆盖系统默认色）
    2. 校徽水印（居中，缩放至短边的 60%，PNG 本身已 ~8% 透明度）

    相比直接重写 QMainWindow.paintEvent 的方案，本方案更稳健：
    - 不与 QMainWindow 自带的 QStyle 背景绘制冲突
    - 子控件（QTabWidget、QLabel 等）默认 transparent 背景，水印可见
    - 不受全局 QSS 中 QWidget 选择器影响（因 theme.py v1.0.2 已改为 QMainWindow/QDialog）
    """

    def __init__(self, watermark_pixmap=None, scale=0.6, parent=None):
        super().__init__(parent)
        self._watermark_pixmap = watermark_pixmap
        self._watermark_scale = scale
        # WA_StyledBackground=False 让 QSS 的 background-color 不应用到本 widget
        # （让我们的 paintEvent 完全控制背景）
        self.setAttribute(Qt.WA_StyledBackground, False)

    def set_watermark(self, pixmap, scale=0.6):
        """更新水印图像"""
        self._watermark_pixmap = pixmap
        self._watermark_scale = scale
        self.update()

    def paintEvent(self, event):
        """绘制白底 + 校徽水印

        水印居中显示，缩放至 widget 短边的 self._watermark_scale 比例。
        绘制完成后调用父类 paintEvent 保证子控件正常渲染。
        """
        painter = QPainter(self)
        try:
            # 1. 填充白色背景
            painter.fillRect(self.rect(), Qt.white)
            # 2. 居中绘制校徽水印
            if self._watermark_pixmap is not None and not self._watermark_pixmap.isNull():
                side = min(self.width(), self.height())
                wm_size = int(side * self._watermark_scale)
                if wm_size > 0:
                    scaled = self._watermark_pixmap.scaled(
                        wm_size, wm_size,
                        Qt.KeepAspectRatio,
                        Qt.SmoothTransformation
                    )
                    x = (self.width() - scaled.width()) // 2
                    y = (self.height() - scaled.height()) // 2
                    painter.drawPixmap(x, y, scaled)
        finally:
            painter.end()
        # 调用父类 paintEvent 以正常渲染所有子控件
        super().paintEvent(event)


# 导出配置对话框中各模块的中文标签
MODULE_LABELS = {
    "tunnels": "SSH 隧道配置",
    "accounts": "校园网认证账号",
    "mounts": "SSHFS 挂载配置",
    "global": "全局设置",
}


class ExportConfigDialog(QDialog):
    """导出配置对话框：让用户勾选要导出的模块"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出配置")
        self.setModal(True)
        self.setMinimumWidth(320)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("请勾选要导出的模块："))

        self.checks = {}
        for key in EXPORTABLE_MODULES:
            cb = QCheckBox(MODULE_LABELS.get(key, key))
            cb.setChecked(True)
            layout.addWidget(cb)
            self.checks[key] = cb

        # 全选/全不选
        sel_row = QHBoxLayout()
        btn_all = QPushButton("全选")
        btn_all.clicked.connect(lambda: [cb.setChecked(True) for cb in self.checks.values()])
        btn_none = QPushButton("全不选")
        btn_none.clicked.connect(lambda: [cb.setChecked(False) for cb in self.checks.values()])
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        sel_row.addStretch()
        layout.addLayout(sel_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("选择保存位置...")
        btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        layout.addLayout(btn_row)

    def get_selected_modules(self):
        return [k for k, cb in self.checks.items() if cb.isChecked()]


# 一键联动可选步骤（顺序固定为 auth → tunnel → mount）
LINKAGE_STEPS = [
    ("auth", "校园网认证"),
    ("tunnel", "SSH 隧道"),
    ("mount", "SSHFS 挂载"),
]

# 流量查询失败后自动尝试登录的最小间隔（秒），避免失败时每 30 秒反复登录
FLOW_AUTO_LOGIN_COOLDOWN = 120


class MainWindow(QMainWindow):
    """主窗口"""

    quit_requested = Signal()  # 真正退出（非最小化）

    def __init__(self, config_manager, tray_icon, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.tray_icon = tray_icon
        self._in_campus = False
        self._force_quit = False
        self._logs = []  # 全局联动日志
        self._linkage_pending_steps = None  # 当前联动待执行步骤
        self._flow_last_login_attempt = 0.0  # 流量失败触发登录的上次时间（monotonic）
        self._flow_login_cooldown = FLOW_AUTO_LOGIN_COOLDOWN
        self._flow_login_attempted = False  # 当前连续失败期间是否已经借登录补救过
        self._flow_login_ready_at = time.monotonic() + 5.0  # 启动后先让既有自动登录跑

        # 初始化各 manager
        self.tunnel_manager = TunnelManager(config_manager)
        self.mount_manager = MountManager(config_manager)
        self.smb_manager = SmbManager(config_manager)
        self.smb_conn_manager = SmbConnectionManager(config_manager)
        self.scheduler = AuthScheduler(config_manager)
        flow_interval_s = config_manager.get_global("flow_refresh_interval", 30)
        self.flow_monitor = FlowMonitor(
            config_manager, parent=self, interval_ms=max(10, int(flow_interval_s)) * 1000
        )

        # 应用 plink 路径配置
        plink = config_manager.get_global("plink_path", "")
        if plink and os.path.exists(plink):
            self.tunnel_manager.set_plink_path(plink)
        sshfs = config_manager.get_global("sshfs_path", "")
        if sshfs:
            self.mount_manager.set_sshfs_path(sshfs)

        self.setWindowTitle(f"{APP_NAME} · by Leung Janhou")
        self.resize(1180, 860)

        # v1.0.2：加载校徽水印背景（如 watermark.png 不存在则为 None）
        # 水印由 WatermarkWidget（central widget）绘制，不依赖 QMainWindow.paintEvent
        self._watermark_pixmap = _load_watermark()

        self._build_ui()
        self._load_settings()

        # 信号连接：认证成功 → 自动启动隧道和挂载
        self.scheduler.auth_result.connect(self._on_auth_result)

        # 流量监控信号 → 主页/校园网页的流量面板、日志与托盘气泡
        self._connect_flow_signals()

        # 启动调度器（校园网认证定时任务）
        self.scheduler.start()

        # 启动流量监控（每 30 秒查询；最小化到托盘后仍继续）
        self.flow_monitor.start()

        # 启动 IP 检测定时器
        self.ip_timer = QTimer(self)
        self.ip_timer.timeout.connect(self._check_campus_ip)
        self.ip_timer.start(10000)  # 每 10 秒检测一次
        self._check_campus_ip()  # 立即检测一次

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        # v1.0.2：使用 WatermarkWidget 作为 central widget，水印绘制在其中
        central = WatermarkWidget(self._watermark_pixmap, scale=0.6)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # ===== 顶部工具栏（两行） =====
        toolbar_outer = QVBoxLayout()
        toolbar_outer.setSpacing(4)

        # 第 1 行：一键联动按钮 + IP 状态
        row1 = QHBoxLayout()
        self.btn_linkage = QPushButton("🚀 一键联动")
        self.btn_linkage.clicked.connect(self._on_linkage)
        self.btn_linkage.setStyleSheet(primary_button_style())
        self.lbl_ip_status = QLabel("检测中...")
        self.lbl_ip_status.setStyleSheet("font-size: 13px;")

        row1.addWidget(self.btn_linkage)
        row1.addWidget(self.lbl_ip_status)
        row1.addStretch()
        toolbar_outer.addLayout(row1)

        # 第 2 行：联动步骤描述 + 内嵌选项（不做对话框复选框）
        row2 = QHBoxLayout()
        lbl_steps_desc = QLabel("联动步骤（勾选要执行的步骤，顺序固定：认证→隧道→挂载）:")
        lbl_steps_desc.setStyleSheet(f"color: {COLOR_TEXT_LIGHT}; font-size: 12px;")
        row2.addWidget(lbl_steps_desc)

        # 内嵌联动步骤复选框（从配置加载默认值）
        saved_steps = self.config_manager.get_global(
            "linkage_steps", ["auth", "tunnel", "mount"]
        )
        self.linkage_step_checks = {}
        for step_key, step_label in LINKAGE_STEPS:
            cb = QCheckBox(step_label)
            cb.setChecked(step_key in saved_steps)
            cb.setStyleSheet("font-size: 12px;")
            # 复选框状态变更时立即保存到配置
            cb.toggled.connect(lambda checked, k=step_key: self._on_linkage_step_toggled(k, checked))
            row2.addWidget(cb)
            self.linkage_step_checks[step_key] = cb
        row2.addStretch()
        toolbar_outer.addLayout(row2)

        main_layout.addLayout(toolbar_outer)

        # ===== 创建 QTabWidget 承载主窗口 + 三个标签页 + 设置页 =====
        # 顺序：主窗口（状态总览+联动日志） → 校园网认证 → SSH 隧道 → SSHFS 挂载 → 设置
        self.tabs = QTabWidget()

        # 主窗口页（作为第一个 Tab，包含状态总览卡片 + 联动日志）
        self.overview_tab = QWidget()
        self._build_overview_tab(self.overview_tab)
        self.tabs.addTab(self._wrap_scroll(self.overview_tab), "🏠 主窗口")

        self.net_auth_tab = NetAuthTab(self.config_manager, self.scheduler)
        self.ssh_tunnel_tab = SshTunnelTab(self.config_manager, self.tunnel_manager)
        self.sshfs_mount_tab = SshfsMountTab(self.config_manager, self.mount_manager)
        self.smb_tab = SmbTab(self.config_manager, self.smb_manager)
        self.smb_connection_tab = SmbConnectionTab(self.config_manager, self.smb_conn_manager)
        self.tabs.addTab(self.net_auth_tab, "校园网认证")
        self._ssh_tunnel_scroll = self._wrap_scroll(self.ssh_tunnel_tab)
        self._sshfs_mount_scroll = self._wrap_scroll(self.sshfs_mount_tab)
        self.tabs.addTab(self._ssh_tunnel_scroll, "SSH 隧道")
        self.tabs.addTab(self._sshfs_mount_scroll, "SSHFS 挂载")
        self.tabs.addTab(self._wrap_scroll(self.smb_tab), "SMB 服务")
        self.tabs.addTab(self._wrap_scroll(self.smb_connection_tab), "SMB 连接")

        # 设置页
        settings_tab = QWidget()
        settings_layout = QVBoxLayout(settings_tab)
        self._build_settings_form(settings_layout)
        self.tabs.addTab(self._wrap_scroll(settings_tab), "设置")

        main_layout.addWidget(self.tabs, 1)

    @staticmethod
    def _wrap_scroll(widget):
        """把页面放进透明滚动区：小屏幕/全屏时内容可滚动而不被挤压重叠。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; } "
            "QScrollArea > QWidget > QWidget { background: transparent; } "
            "QScrollArea > QWidget#qt_scrollarea_viewport { background: transparent; }"
        )
        scroll.setWidget(widget)
        return scroll

    def _connect_flow_signals(self):
        """连接 FlowMonitor 与主页/校园网页的流量面板、日志、托盘。"""
        self.home_flow_panel.refresh_requested.connect(self.flow_monitor.refresh)
        self.net_auth_tab.flow_refresh_requested.connect(self.flow_monitor.refresh)
        self.net_auth_tab.flow_interval_changed.connect(
            self.flow_monitor.set_interval_seconds
        )
        for panel in (self.home_flow_panel, self.net_auth_tab.flow_panel):
            self.flow_monitor.query_started.connect(panel.on_query_started)
            self.flow_monitor.query_finished.connect(panel.on_query_finished)
            self.flow_monitor.flow_updated.connect(panel.on_flow_updated)
            self.flow_monitor.flow_failed.connect(panel.on_flow_failed)
        self.flow_monitor.log_message.connect(self.net_auth_tab.append_log)
        self.flow_monitor.linkage_log.connect(self._log)
        self.flow_monitor.alert_triggered.connect(self._on_flow_alert)
        self.flow_monitor.flow_updated.connect(self._on_flow_recovered)
        self.flow_monitor.flow_failed.connect(self._on_flow_failed_for_login)
        self.scheduler.auth_result.connect(self._on_flow_auth_result)

    def _on_flow_alert(self, title, message):
        """流量阈值告警：托盘气泡通知（日志由 FlowMonitor 同步发出）。"""
        self.tray_icon.show_message(title, message)

    def _on_flow_auth_result(self, success, message):
        """校园网认证成功后立即刷新一次流量。"""
        if success:
            self.flow_monitor.refresh()

    def _on_flow_recovered(self, info):
        """流量查询恢复正常：允许下一次失败时再次尝试登录补救。"""
        self._flow_login_attempted = False

    def _on_flow_failed_for_login(self, message, not_authenticated):
        """流量查询失败时，借助现有登录流程尝试恢复网络。

        - 复用 scheduler.login_now / do_login，不另写登录实现；
        - 用户刚刚主动登出（manual_logout）时不自动登录，避免登出后立刻被登录回去；
        - 登录/登出线程正在运行时跳过；
        - 一次连续失败期间只尝试一次，两次尝试至少间隔 120 秒，防止循环登录。
        """
        if self.scheduler.manual_logout:
            return
        worker = getattr(self.scheduler, "current_worker", None)
        if worker is not None and worker.isRunning():
            return
        logout_worker = getattr(self.scheduler, "logout_worker", None)
        if logout_worker is not None and logout_worker.isRunning():
            return

        account = self.config_manager.get_active_account()
        if not account or not account.get("enabled", True):
            return

        now = time.monotonic()
        if now < self._flow_login_ready_at:
            return
        if self._flow_login_attempted:
            return
        if now - self._flow_last_login_attempt < self._flow_login_cooldown:
            return
        self._flow_login_attempted = True
        self._flow_last_login_attempt = now
        self._log("[流量] 查询失败，尝试重新登录校园网...")
        self.scheduler.login_now()

    def _build_overview_tab(self, tab_widget):
        """构建主窗口页：4 个状态卡片 + 每模块控制按钮 + 联动日志"""
        layout = QVBoxLayout(tab_widget)
        layout.setSpacing(10)

        # 标题
        title = QLabel("📊 状态总览")
        title.setStyleSheet(
            f"font-size: 18px; font-weight: bold; padding: 4px 0; "
            f"color: {COLOR_BLUE_SOLID};"
        )
        layout.addWidget(title)

        # 提示
        hint = QLabel("各子程序的实时状态如下（每 2 秒自动刷新）：")
        hint.setStyleSheet(f"color: {COLOR_TEXT_LIGHT}; font-size: 12px;")
        layout.addWidget(hint)

        # 三个状态卡片横向排列
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)

        # 校园网认证卡片（马卡龙粉）+ 操作按钮
        self.card_auth = self._make_status_card(
            "🌐 校园网认证", CARD_BORDER_COLORS["auth"], COLOR_PINK_SOLID
        )
        # v1.0.2：在卡片底部添加操作按钮行
        auth_btn_row = QHBoxLayout()
        auth_btn_row.setSpacing(4)
        self.btn_home_auth_login = QPushButton("立即登录")
        self.btn_home_auth_login.clicked.connect(self._on_home_auth_login)
        self.btn_home_auth_login.setStyleSheet(primary_button_style())
        self.btn_home_auth_logout = QPushButton("立即登出")
        self.btn_home_auth_logout.clicked.connect(self._on_home_auth_logout)
        self.btn_home_auth_logout.setStyleSheet(danger_button_style())
        self.btn_home_auth_check = QPushButton("🌐 联网测试")
        self.btn_home_auth_check.clicked.connect(self._on_home_auth_check)
        auth_btn_row.addWidget(self.btn_home_auth_login)
        auth_btn_row.addWidget(self.btn_home_auth_logout)
        auth_btn_row.addWidget(self.btn_home_auth_check)
        self.card_auth["btn_row_layout"] = auth_btn_row
        self.card_auth["frame_v"].addLayout(auth_btn_row)
        self._equalize_buttons(self.btn_home_auth_login, self.btn_home_auth_logout,
                               self.btn_home_auth_check)
        # 联网状态标签
        self.lbl_home_net_status = QLabel("外网: 检测中...")
        self.lbl_home_net_status.setStyleSheet(
            f"font-size: 12px; color: {COLOR_GRAY_SOLID}; padding-top: 4px;"
        )
        self.card_auth["frame_v"].addWidget(self.lbl_home_net_status)
        cards_row.addWidget(self.card_auth["frame"], 1)

        # SSH 隧道卡片（马卡龙蓝）+ 操作按钮
        self.card_tunnel = self._make_status_card(
            "🔗 SSH 隧道", CARD_BORDER_COLORS["tunnel"], COLOR_BLUE_SOLID
        )
        tunnel_btn_row = QHBoxLayout()
        tunnel_btn_row.setSpacing(4)
        self.btn_home_tunnel_start = QPushButton("全部启动")
        self.btn_home_tunnel_start.clicked.connect(self._on_home_tunnel_start)
        self.btn_home_tunnel_start.setStyleSheet(primary_button_style())
        self.btn_home_tunnel_stop = QPushButton("全部停止")
        self.btn_home_tunnel_stop.clicked.connect(self._on_home_tunnel_stop)
        self.btn_home_tunnel_stop.setStyleSheet(danger_button_style())
        tunnel_btn_row.addWidget(self.btn_home_tunnel_start)
        tunnel_btn_row.addWidget(self.btn_home_tunnel_stop)
        self.card_tunnel["btn_row_layout"] = tunnel_btn_row
        self.card_tunnel["frame_v"].addLayout(tunnel_btn_row)
        self._equalize_buttons(self.btn_home_tunnel_start, self.btn_home_tunnel_stop)
        cards_row.addWidget(self.card_tunnel["frame"], 1)

        # SSHFS 挂载卡片（淡紫）+ 操作按钮
        self.card_mount = self._make_status_card(
            "📁 SSHFS 挂载", CARD_BORDER_COLORS["mount"], COLOR_PURPLE_SOLID
        )
        mount_btn_row = QHBoxLayout()
        mount_btn_row.setSpacing(4)
        self.btn_home_mount_start = QPushButton("全部挂载")
        self.btn_home_mount_start.clicked.connect(self._on_home_mount_start)
        self.btn_home_mount_start.setStyleSheet(primary_button_style())
        self.btn_home_mount_stop = QPushButton("全部卸载")
        self.btn_home_mount_stop.clicked.connect(self._on_home_mount_stop)
        self.btn_home_mount_stop.setStyleSheet(danger_button_style())
        mount_btn_row.addWidget(self.btn_home_mount_start)
        mount_btn_row.addWidget(self.btn_home_mount_stop)
        self.card_mount["btn_row_layout"] = mount_btn_row
        self.card_mount["frame_v"].addLayout(mount_btn_row)
        self._equalize_buttons(self.btn_home_mount_start, self.btn_home_mount_stop)
        cards_row.addWidget(self.card_mount["frame"], 1)

        # SMB 服务卡片（薄荷）—— 服务端共享状态
        self.card_smb_service = self._make_status_card(
            "🗃 SMB 服务", MACARON_MINT, COLOR_GREEN_SOLID
        )
        smb_svc_btn_row = QHBoxLayout()
        smb_svc_btn_row.setSpacing(4)
        self.btn_home_smb_start = QPushButton("启动服务")
        self.btn_home_smb_start.clicked.connect(self._on_home_smb_start)
        self.btn_home_smb_start.setStyleSheet(primary_button_style())
        self.btn_home_smb_stop = QPushButton("关闭服务")
        self.btn_home_smb_stop.clicked.connect(self._on_home_smb_stop)
        self.btn_home_smb_stop.setStyleSheet(danger_button_style())
        smb_svc_btn_row.addWidget(self.btn_home_smb_start)
        smb_svc_btn_row.addWidget(self.btn_home_smb_stop)
        self.card_smb_service["btn_row_layout"] = smb_svc_btn_row
        self.card_smb_service["frame_v"].addLayout(smb_svc_btn_row)
        self._equalize_buttons(self.btn_home_smb_start, self.btn_home_smb_stop)
        cards_row.addWidget(self.card_smb_service["frame"], 1)

        # SMB 挂载卡片（淡蓝）—— 客户端连接状态
        self.card_smb_mount = self._make_status_card(
            "🔌 SMB 挂载", COLOR_BLUE_SOLID, COLOR_BLUE_SOLID
        )
        smb_conn_btn_row = QHBoxLayout()
        smb_conn_btn_row.setSpacing(4)
        self.btn_home_smb_conn_connect = QPushButton("全部连接")
        self.btn_home_smb_conn_connect.clicked.connect(self._on_home_smb_conn_connect_all)
        self.btn_home_smb_conn_connect.setStyleSheet(primary_button_style())
        self.btn_home_smb_conn_disconnect = QPushButton("全部断开")
        self.btn_home_smb_conn_disconnect.clicked.connect(self._on_home_smb_conn_disconnect_all)
        self.btn_home_smb_conn_disconnect.setStyleSheet(danger_button_style())
        smb_conn_btn_row.addWidget(self.btn_home_smb_conn_connect)
        smb_conn_btn_row.addWidget(self.btn_home_smb_conn_disconnect)
        self.card_smb_mount["btn_row_layout"] = smb_conn_btn_row
        self.card_smb_mount["frame_v"].addLayout(smb_conn_btn_row)
        self._equalize_buttons(self.btn_home_smb_conn_connect, self.btn_home_smb_conn_disconnect)
        cards_row.addWidget(self.card_smb_mount["frame"], 1)

        layout.addLayout(cards_row)
        # 按配置显示/隐藏状态卡片（设置页可改）
        self._apply_overview_card_visibility()

        # 一键联动按钮（大尺寸，居中）
        btn_linkage_big = QPushButton("🚀 一键联动（执行上方勾选的步骤）")
        btn_linkage_big.clicked.connect(self._on_linkage)
        btn_linkage_big.setStyleSheet(primary_button_style())
        btn_linkage_big.setMinimumHeight(40)
        layout.addWidget(btn_linkage_big, 0, Qt.AlignCenter)

        # 底部：左侧流量（1/3），右侧联动日志（2/3）
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        self.home_flow_panel = FlowPanel(show_details=False)
        bottom_row.addWidget(self.home_flow_panel, 1)

        log_area = QVBoxLayout()
        log_area.setSpacing(4)
        log_label = QLabel("📜 联动日志（含模块状态描述）：")
        log_label.setStyleSheet(
            f"font-size: 13px; font-weight: bold; padding-top: 6px; "
            f"color: {COLOR_TEXT};"
        )
        log_area.addWidget(log_label)

        self.linkage_log_view = QTextEdit()
        self.linkage_log_view.setReadOnly(True)
        self.linkage_log_view.setFont(QFont("Consolas", 9))
        log_area.addWidget(self.linkage_log_view, 1)
        bottom_row.addLayout(log_area, 2)

        layout.addLayout(bottom_row, 1)

        # 底部说明
        footer = QLabel(
            "说明：状态卡片每 2 秒自动刷新；"
            "紫色状态表示「外部挂载」（盘符已由其他途径挂载）；"
            "灰色表示未启用或已停止。"
        )
        footer.setStyleSheet(f"color: {COLOR_TEXT_LIGHT}; font-size: 11px;")
        footer.setAlignment(Qt.AlignCenter)
        layout.addWidget(footer)

        # 首次刷新
        self._refresh_overview()

        # 启动状态总览刷新定时器（每 2 秒）
        self.overview_timer = QTimer(self)
        self.overview_timer.timeout.connect(self._refresh_overview)
        self.overview_timer.start(2000)

        # v1.0.2：启动外网联通状态自动检测定时器（每 30 秒）
        self.net_check_timer = QTimer(self)
        self.net_check_timer.timeout.connect(self._on_home_auth_check)
        self.net_check_timer.start(30000)
        # 启动后立即检测一次
        self._on_home_auth_check()

    def _equalize_buttons(self, *buttons):
        """强制统一同一行操作按钮的尺寸

        primary/danger/success 样式的 padding 与 font-size 不同会导致
        sizeHint 不一致；setFixedSize 上下限一起锁死（以本行最大 sizeHint 为准）。
        """
        h = max(b.sizeHint().height() for b in buttons)
        w = max(b.sizeHint().width() for b in buttons)
        for b in buttons:
            b.setFixedSize(w, h)

    def _make_status_card(self, title_text, accent_color, title_text_color):
        """创建单个状态卡片（QFrame + 内部布局）

        v1.0.2：返回值增加 frame_v（卡片内部 QVBoxLayout），
                供调用方在其底部添加操作按钮行。

        参数:
            title_text: 卡片标题
            accent_color: 边框颜色（半透明马卡龙色）
            title_text_color: 标题文字颜色（不透明）

        返回 dict: {frame, frame_v, title_lbl, status_lbl, detail_lbl, updated_lbl}
        """
        frame = QFrame()
        frame.setFrameShape(QFrame.StyledPanel)
        frame.setStyleSheet(status_card_style(accent_color))
        v = QVBoxLayout(frame)
        v.setSpacing(6)

        title_lbl = QLabel(title_text)
        title_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {title_text_color};"
        )
        v.addWidget(title_lbl)

        status_lbl = QLabel("● 未知")
        status_lbl.setStyleSheet(f"font-size: 13px; color: {COLOR_GRAY_SOLID};")
        v.addWidget(status_lbl)

        detail_lbl = QLabel("—")
        detail_lbl.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT};")
        v.addWidget(detail_lbl)

        updated_lbl = QLabel("—")
        updated_lbl.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_LIGHT};")
        v.addWidget(updated_lbl)

        v.addStretch()
        return {
            "frame": frame,
            "frame_v": v,
            "title_lbl": title_lbl,
            "status_lbl": status_lbl,
            "detail_lbl": detail_lbl,
            "updated_lbl": updated_lbl,
        }

    def _refresh_overview(self):
        """刷新状态总览的三个卡片（由定时器或事件触发）"""
        now_str = datetime.now().strftime("%H:%M:%S")

        # ===== 校园网认证卡片 =====
        account = self.config_manager.get_active_account()
        if not account:
            self._set_card(self.card_auth, "● 未配置账号", COLOR_GRAY_SOLID, "请先在「校园网认证」页配置账号", now_str)
        else:
            last_online = self.scheduler.last_online
            cur_worker = self.scheduler.current_worker
            if cur_worker and cur_worker.isRunning():
                self._set_card(self.card_auth, "● 认证中", COLOR_BLUE_SOLID, f"账号: {account.get('name', '')}", now_str)
            elif last_online is True:
                self._set_card(self.card_auth, "● 已认证", COLOR_GREEN_SOLID, f"账号: {account.get('name', '')}", now_str)
            elif last_online is False:
                self._set_card(self.card_auth, "● 认证失败", COLOR_CORAL_SOLID, f"账号: {account.get('name', '')}", now_str)
            else:
                self._set_card(self.card_auth, "● 空闲", COLOR_GRAY_SOLID, f"账号: {account.get('name', '')}", now_str)

        # ===== SSH 隧道卡片 =====
        tunnel_total = len(self.config_manager.get_tunnels())
        tunnel_connected = self.tunnel_manager.get_connected_count()
        tunnel_running = sum(1 for w in self.tunnel_manager.workers.values() if w.isRunning())
        if tunnel_total == 0:
            self._set_card(self.card_tunnel, "● 未配置", COLOR_GRAY_SOLID, "请先在「SSH 隧道」页配置隧道", now_str)
        elif tunnel_connected == tunnel_total and tunnel_total > 0:
            self._set_card(self.card_tunnel, "● 全部已连接", COLOR_GREEN_SOLID, f"已连接 {tunnel_connected}/{tunnel_total}", now_str)
        elif tunnel_connected > 0:
            self._set_card(self.card_tunnel, "● 部分已连接", COLOR_YELLOW_SOLID, f"已连接 {tunnel_connected}/{tunnel_total}（运行中 {tunnel_running}）", now_str)
        elif tunnel_running > 0:
            self._set_card(self.card_tunnel, "● 连接中", COLOR_BLUE_SOLID, f"运行中 {tunnel_running}/{tunnel_total}", now_str)
        else:
            self._set_card(self.card_tunnel, "● 已停止", COLOR_GRAY_SOLID, f"共 {tunnel_total} 条隧道", now_str)

        # ===== SSHFS 挂载卡片 =====
        mount_total = len(self.config_manager.get_mounts())
        mount_mounted = self.mount_manager.get_mounted_count()
        mount_running = sum(1 for w in self.mount_manager.workers.values() if w.isRunning())
        # 统计外部挂载数量
        external_count = 0
        for mid, w in self.mount_manager.workers.items():
            last = getattr(w, "_last_status", "")
            if last == "external":
                external_count += 1

        if mount_total == 0:
            self._set_card(self.card_mount, "● 未配置", COLOR_GRAY_SOLID, "请先在「SSHFS 挂载」页配置挂载", now_str)
        elif mount_mounted == mount_total and mount_total > 0:
            if external_count > 0:
                self._set_card(self.card_mount, "● 已挂载（含外部）", COLOR_PURPLE_SOLID, f"已挂载 {mount_mounted}/{mount_total}（外部 {external_count}）", now_str)
            else:
                self._set_card(self.card_mount, "● 全部已挂载", COLOR_GREEN_SOLID, f"已挂载 {mount_mounted}/{mount_total}", now_str)
        elif mount_mounted > 0:
            if external_count > 0:
                self._set_card(self.card_mount, "● 部分已挂载（含外部）", COLOR_PURPLE_SOLID, f"已挂载 {mount_mounted}/{mount_total}（外部 {external_count}）", now_str)
            else:
                self._set_card(self.card_mount, "● 部分已挂载", COLOR_YELLOW_SOLID, f"已挂载 {mount_mounted}/{mount_total}", now_str)
        elif mount_running > 0:
            self._set_card(self.card_mount, "● 挂载中", COLOR_BLUE_SOLID, f"运行中 {mount_running}/{mount_total}", now_str)
        else:
            self._set_card(self.card_mount, "● 已停止", COLOR_GRAY_SOLID, f"共 {mount_total} 条挂载", now_str)

        # ===== SMB 服务卡片（服务端共享） =====
        smb_st = getattr(self.smb_manager, "status", {}) or {}
        service = smb_st.get("service", "unknown")
        share_states = smb_st.get("share_states", {}) or {}
        share_present = sum(1 for v in share_states.values() if v.get("present"))
        enabled_shares = self.smb_manager.get_enabled_share_cfgs()
        share_total = len(enabled_shares)
        svc_ok = service == SMB_STATUS_RUNNING
        share_detail = f"共享 {share_present}/{share_total} 已创建"

        if share_total == 0:
            self._set_card(self.card_smb_service, "● 未配置", COLOR_GRAY_SOLID,
                           "请先在「SMB 服务」页添加共享", now_str)
        elif svc_ok and share_present == share_total:
            self._set_card(self.card_smb_service, "● 全部就绪", COLOR_GREEN_SOLID,
                           f"服务运行中 · {share_detail}", now_str)
        elif svc_ok or share_present > 0:
            self._set_card(self.card_smb_service, "● 部分就绪", COLOR_YELLOW_SOLID,
                           f"服务={'运行中' if svc_ok else '已停止'} · {share_detail}", now_str)
        else:
            self._set_card(self.card_smb_service, "● 已停止", COLOR_GRAY_SOLID,
                           f"共 {share_total} 条启用共享", now_str)

        # ===== SMB 挂载卡片（客户端连接） =====
        conn_cfgs = [c for c in self.config_manager.get_smb_connections()
                     if c.get("enabled", True)]
        conn_total = len(conn_cfgs)
        conn_status = getattr(self.smb_conn_manager, "status", {}) or {}
        conn_connected = sum(
            1 for c in conn_cfgs if conn_status.get(c.get("id", "")) == SMB_CONN_CONNECTED
        )
        conn_detail = f"连接 {conn_connected}/{conn_total} 已映射"

        if conn_total == 0:
            self._set_card(self.card_smb_mount, "● 未配置", COLOR_GRAY_SOLID,
                           "请先在「SMB 连接」页添加连接", now_str)
        elif conn_connected == conn_total:
            self._set_card(self.card_smb_mount, "● 全部已连接", COLOR_GREEN_SOLID,
                           conn_detail, now_str)
        elif conn_connected > 0:
            self._set_card(self.card_smb_mount, "● 部分已连接", COLOR_YELLOW_SOLID,
                           conn_detail, now_str)
        else:
            self._set_card(self.card_smb_mount, "● 未连接", COLOR_GRAY_SOLID,
                           f"共 {conn_total} 条启用连接", now_str)

    def _set_card(self, card, status_text, color, detail_text, updated_text):
        """更新单个状态卡片的内容"""
        card["status_lbl"].setText(status_text)
        card["status_lbl"].setStyleSheet(f"font-size: 13px; color: {color}; font-weight: bold;")
        card["detail_lbl"].setText(detail_text)
        card["updated_lbl"].setText(f"更新: {updated_text}")

    def _apply_overview_card_visibility(self):
        """按配置（overview_cards）显示/隐藏总览页状态卡片

        兼容旧键："smb"（拆分前的合并卡）命中时同时显示服务与挂载两卡。
        """
        shown = set(self.config_manager.get_global(
            "overview_cards", ["auth", "tunnel", "smb_service", "smb_mount"]
        ))
        if "smb" in shown:
            shown.update(("smb_service", "smb_mount"))
        for key, card in (
            ("auth", self.card_auth),
            ("tunnel", self.card_tunnel),
            ("mount", self.card_mount),
            ("smb_service", self.card_smb_service),
            ("smb_mount", self.card_smb_mount),
        ):
            card["frame"].setVisible(key in shown)

    def _build_settings_form(self, layout):
        box = QGroupBox("全局设置")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)

        self.chk_minimize_tray = QCheckBox("关闭窗口时最小化到托盘（不退出程序）")
        self.chk_minimize_tray.setChecked(True)
        form.addRow("", self.chk_minimize_tray)

        self.chk_auto_linkage = QCheckBox("程序启动时自动执行一键联动")
        form.addRow("", self.chk_auto_linkage)

        self.chk_autostart = QCheckBox("开机自启动")
        self.chk_autostart.setChecked(autostart.is_autostart_enabled())
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        form.addRow("", self.chk_autostart)

        # 校园网 IP 白名单
        ip_row = QHBoxLayout()
        self.list_campus_ips = QListWidget()
        self.list_campus_ips.setMaximumHeight(100)
        ip_row.addWidget(self.list_campus_ips, 1)

        ip_btn_col = QVBoxLayout()
        self.input_new_ip = QLineEdit()
        self.input_new_ip.setPlaceholderText("如 192.168.1.100")
        self.input_new_ip.setMaximumWidth(160)
        ip_btn_col.addWidget(self.input_new_ip)

        self.btn_add_ip = QPushButton("+ 添加")
        self.btn_add_ip.clicked.connect(self._on_add_ip)
        ip_btn_col.addWidget(self.btn_add_ip)

        self.btn_del_ip = QPushButton("- 删除")
        self.btn_del_ip.clicked.connect(self._on_del_ip)
        ip_btn_col.addWidget(self.btn_del_ip)
        ip_btn_col.addStretch()
        ip_row.addLayout(ip_btn_col)
        form.addRow("校园网IP白名单:", ip_row)

        # 联动延迟
        self.input_linkage_delay = QSpinBox()
        self.input_linkage_delay.setRange(0, 60)
        self.input_linkage_delay.setValue(3)
        self.input_linkage_delay.setSuffix(" 秒")
        form.addRow("联动延迟:", self.input_linkage_delay)

        # 主页面状态卡片显隐
        card_row = QHBoxLayout()
        self.chk_card_auth = QCheckBox("校园网认证")
        self.chk_card_tunnel = QCheckBox("SSH 隧道")
        self.chk_card_mount = QCheckBox("SSHFS 挂载")
        self.chk_card_smb_service = QCheckBox("SMB 服务")
        self.chk_card_smb_mount = QCheckBox("SMB 挂载")
        for cb in (self.chk_card_auth, self.chk_card_tunnel, self.chk_card_mount,
                   self.chk_card_smb_service, self.chk_card_smb_mount):
            card_row.addWidget(cb)
        card_row.addStretch()
        form.addRow("主页面状态卡片:", card_row)

        # 重复启动行为（单实例检测生效后的分流）
        self.combo_duplicate_launch = QComboBox()
        self.combo_duplicate_launch.addItem("唤起已运行的主窗口", "activate")
        self.combo_duplicate_launch.addItem("弹窗提示已在运行", "notify")
        form.addRow("重复启动时:", self.combo_duplicate_launch)

        # plink.exe 路径
        plink_row = QHBoxLayout()
        self.input_plink_path = QLineEdit()
        self.input_plink_path.setPlaceholderText("留空使用内置 plink.exe")
        self.btn_browse_plink = QPushButton("浏览...")
        self.btn_browse_plink.clicked.connect(self._on_browse_plink)
        plink_row.addWidget(self.input_plink_path, 1)
        plink_row.addWidget(self.btn_browse_plink)
        form.addRow("plink.exe 路径:", plink_row)

        # SSHFS-Win 路径
        sshfs_row = QHBoxLayout()
        self.input_sshfs_path = QLineEdit()
        self.input_sshfs_path.setPlaceholderText("sshfs-win.exe 默认路径")
        self.btn_browse_sshfs = QPushButton("浏览...")
        self.btn_browse_sshfs.clicked.connect(self._on_browse_sshfs)
        sshfs_row.addWidget(self.input_sshfs_path, 1)
        sshfs_row.addWidget(self.btn_browse_sshfs)
        form.addRow("SSHFS-Win 路径:", sshfs_row)

        layout.addWidget(box)
        layout.addStretch()

        btn_row = QHBoxLayout()
        self.btn_save_settings = QPushButton("保存设置")
        self.btn_save_settings.clicked.connect(self._on_save_settings)
        self.btn_save_settings.setStyleSheet(success_button_style())
        btn_row.addStretch()
        btn_row.addWidget(self.btn_save_settings)
        layout.addLayout(btn_row)

        # 配置导入/导出区域
        io_box = QGroupBox("配置导入/导出")
        io_layout = QHBoxLayout(io_box)
        self.btn_export = QPushButton("📤 导出配置...")
        self.btn_export.clicked.connect(self._on_export_config)
        self.btn_import = QPushButton("📥 导入配置...")
        self.btn_import.clicked.connect(self._on_import_config)
        io_layout.addWidget(self.btn_export)
        io_layout.addWidget(self.btn_import)
        io_layout.addStretch()
        layout.addWidget(io_box)

        # 关于（作者与版权信息）
        about_box = QGroupBox("关于")
        about_layout = QVBoxLayout(about_box)
        about_lbl = QLabel(
            f"{APP_NAME}  v{APP_VERSION}\n"
            f"作者 Author: {APP_AUTHOR}\n"
            f"{APP_COPYRIGHT}\n"
            "\n"
            "—— v1.0.5 更新内容 ——\n"
            "· 新增当天已用流量实时查询：每 30 秒自动刷新 + 手动刷新\n"
            "· 新增托盘气泡流量告警：剩余 20%/10%/5% 可增删配置，每档每天一次\n"
            "· 校园网页改为四块布局（账号配置/定时设置/流量/日志），主页日志区新增流量块\n"
            "\n"
            "—— v1.0.4 更新内容 ——\n"
            "· 新增「SMB 服务」页：一键启动/关闭宿主机 SMB 服务（供 VMware 虚拟机挂载）\n"
            "· 启动 = 服务自启 + 防火墙规则（仅限 VMware 内网）+ 创建共享；关闭 = 删共享 + 停服务\n"
            "· 实时状态轮询（服务/445 端口/共享/防火墙规则）与运行日志\n"
            "\n"
            "—— v1.0.3 更新内容 ——\n"
            "· 清除全部内置默认配置，首次使用按 README「配置说明」填写\n"
            "· 界面与安装包全面嵌入作者信息（本栏/窗口标题/托盘/安装包属性）\n"
            "\n"
            "本软件为作者个人作品，受《著作权法》保护。\n"
            "未经授权不得复制、修改、传播、二次打包或用于商业用途。"
        )
        about_lbl.setWordWrap(True)
        about_layout.addWidget(about_lbl)
        layout.addWidget(about_box)

    # ---------------- 配置加载 ----------------
    def _load_settings(self):
        g = self.config_manager.get_global()
        self.chk_minimize_tray.setChecked(g.get("minimize_to_tray_on_close", True))
        self.chk_auto_linkage.setChecked(g.get("auto_start_on_launch", False))
        self.input_plink_path.setText(g.get("plink_path", ""))
        self.input_sshfs_path.setText(g.get("sshfs_path", ""))
        self.input_linkage_delay.setValue(g.get("linkage_delay", 3))

        # 加载总览页卡片显隐与重复启动行为（兼容旧键 "smb" → 两卡）
        shown = set(g.get("overview_cards", ["auth", "tunnel", "smb_service", "smb_mount"]))
        if "smb" in shown:
            shown.update(("smb_service", "smb_mount"))
        self.chk_card_auth.setChecked("auth" in shown)
        self.chk_card_tunnel.setChecked("tunnel" in shown)
        self.chk_card_mount.setChecked("mount" in shown)
        self.chk_card_smb_service.setChecked("smb_service" in shown)
        self.chk_card_smb_mount.setChecked("smb_mount" in shown)
        idx = self.combo_duplicate_launch.findData(
            g.get("duplicate_launch_action", "activate")
        )
        self.combo_duplicate_launch.setCurrentIndex(max(idx, 0))

        # 加载校园网 IP 白名单
        self.list_campus_ips.clear()
        for ip in g.get("campus_ips", []):
            self.list_campus_ips.addItem(QListWidgetItem(ip))

    # ---------------- 联动逻辑（核心） ----------------
    def _check_campus_ip(self):
        """检测本机 IP 是否在校园网白名单内"""
        campus_ips = self.config_manager.get_global("campus_ips", [])
        local_ips = self._get_local_ips()
        in_campus = bool(campus_ips) and any(ip in campus_ips for ip in local_ips)

        if not campus_ips:
            self.lbl_ip_status.setText("⚠ 未配置校园网 IP 白名单（请在「设置」页添加）")
            self.lbl_ip_status.setStyleSheet("color: #e09000; font-size: 13px; font-weight: bold;")
            self.btn_linkage.setEnabled(False)
        elif in_campus:
            self.lbl_ip_status.setText("✓ 校园网内（可联动）")
            self.lbl_ip_status.setStyleSheet(f"color: {COLOR_GREEN_SOLID}; font-size: 13px; font-weight: bold;")
            self.btn_linkage.setEnabled(True)
        else:
            self.lbl_ip_status.setText("✗ 非校园网（联动不可用）")
            self.lbl_ip_status.setStyleSheet(f"color: {COLOR_CORAL_SOLID}; font-size: 13px; font-weight: bold;")
            self.btn_linkage.setEnabled(False)

        self._in_campus = in_campus

        # 更新托盘状态
        self._update_tray_status()

    def _get_local_ips(self):
        """获取本机所有 IPv4 地址"""
        ips = []
        try:
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                ip = info[4][0]
                if ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
        # 用 socket 连接方式获取出口 IP（局域网）
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(1.0)
            s.connect(("8.8.8.8", 53))  # 中立探测地址，仅用于选取本机出口网卡
            ip = s.getsockname()[0]
            if ip not in ips:
                ips.append(ip)
            s.close()
        except Exception:
            pass
        return ips

    def _on_linkage_step_toggled(self, step_key, checked):
        """联动步骤复选框状态变更：立即保存到配置"""
        # 从当前复选框状态收集所有选中的步骤
        selected = [k for k, _ in LINKAGE_STEPS if self.linkage_step_checks[k].isChecked()]
        self.config_manager.set_global("linkage_steps", selected)
        labels = dict(LINKAGE_STEPS)
        if checked:
            self._log(f"已勾选联动步骤：{labels[step_key]}（当前: {'、'.join(labels[k] for k in selected) or '无'}）")
        else:
            self._log(f"已取消联动步骤：{labels[step_key]}（当前: {'、'.join(labels[k] for k in selected) or '无'}）")

    def _get_linkage_steps(self):
        """获取当前选中的联动步骤（从内嵌复选框读取，按固定顺序 auth → tunnel → mount）"""
        if not hasattr(self, "linkage_step_checks"):
            # 后备：从配置读取
            steps = self.config_manager.get_global("linkage_steps", ["auth", "tunnel", "mount"])
            return [k for k, _ in LINKAGE_STEPS if k in steps]
        return [k for k, _ in LINKAGE_STEPS if self.linkage_step_checks[k].isChecked()]

    def _get_modules_status_text(self):
        """获取三个模块的当前状态描述（用于联动日志）"""
        # 认证状态
        account = self.config_manager.get_active_account()
        if not account:
            auth_str = "认证: 未配置账号"
        else:
            last_online = self.scheduler.last_online
            cur_worker = self.scheduler.current_worker
            if cur_worker and cur_worker.isRunning():
                auth_str = f"认证: 认证中({account.get('name', '')})"
            elif last_online is True:
                auth_str = f"认证: 已成功({account.get('name', '')})"
            elif last_online is False:
                auth_str = f"认证: 失败({account.get('name', '')})"
            else:
                auth_str = f"认证: 空闲({account.get('name', '')})"

        # 隧道状态
        tunnel_total = len(self.config_manager.get_tunnels())
        tunnel_connected = self.tunnel_manager.get_connected_count()
        tunnel_running = sum(1 for w in self.tunnel_manager.workers.values() if w.isRunning())
        if tunnel_total == 0:
            tunnel_str = "隧道: 未配置"
        elif tunnel_connected == tunnel_total and tunnel_total > 0:
            tunnel_str = f"隧道: 全部已连接({tunnel_connected}/{tunnel_total})"
        elif tunnel_connected > 0:
            tunnel_str = f"隧道: 部分已连接({tunnel_connected}/{tunnel_total},运行中{tunnel_running})"
        elif tunnel_running > 0:
            tunnel_str = f"隧道: 连接中({tunnel_running}/{tunnel_total})"
        else:
            tunnel_str = f"隧道: 已停止({tunnel_total}条)"

        # 挂载状态
        mount_total = len(self.config_manager.get_mounts())
        mount_mounted = self.mount_manager.get_mounted_count()
        mount_running = sum(1 for w in self.mount_manager.workers.values() if w.isRunning())
        external_count = sum(
            1 for w in self.mount_manager.workers.values()
            if getattr(w, "_last_status", "") == "external"
        )
        if mount_total == 0:
            mount_str = "挂载: 未配置"
        elif mount_mounted == mount_total and mount_total > 0:
            extra = f",外部{external_count}" if external_count > 0 else ""
            mount_str = f"挂载: 全部已挂载({mount_mounted}/{mount_total}{extra})"
        elif mount_mounted > 0:
            extra = f",外部{external_count}" if external_count > 0 else ""
            mount_str = f"挂载: 部分已挂载({mount_mounted}/{mount_total}{extra})"
        elif mount_running > 0:
            mount_str = f"挂载: 挂载中({mount_running}/{mount_total})"
        else:
            mount_str = f"挂载: 已停止({mount_total}条)"

        return f"[模块状态] {auth_str} | {tunnel_str} | {mount_str}"

    def _on_linkage(self):
        """一键联动：按选中步骤依次执行（auth → tunnel → mount）"""
        if not self.config_manager.get_global("linkage_enabled", True):
            QMessageBox.information(self, "提示", "联动功能已被禁用（可在设置中开启）")
            return
        if not self._in_campus:
            QMessageBox.warning(self, "提示", "当前不在校园网内，无法执行联动")
            return

        steps = self._get_linkage_steps()
        if not steps:
            QMessageBox.warning(self, "提示", "未选择任何联动步骤（请在上方勾选要执行的步骤）")
            return

        # 如果包含认证步骤，检查是否有激活账号
        if "auth" in steps:
            account = self.config_manager.get_active_account()
            if not account:
                QMessageBox.warning(self, "提示", "请先在「校园网认证」标签页配置并激活一个账号")
                self.tabs.setCurrentWidget(self.net_auth_tab)
                return

        self.btn_linkage.setEnabled(False)
        self.btn_linkage.setText("联动中...")
        labels = dict(LINKAGE_STEPS)
        names = "、".join(labels[k] for k in steps)
        self._log(f"===== 开始执行一键联动（步骤：{names}） =====")
        self._log(self._get_modules_status_text())

        # 记录待执行步骤（用于 _on_auth_result 后续触发）
        self._linkage_pending_steps = list(steps)

        if "auth" in steps:
            # 1. 触发登录；登录成功后由 _on_auth_result 触发后续步骤
            self._log("[步骤1/3] 触发校园网认证...")
            self.scheduler.login_now()
        else:
            # 跳过认证，直接启动后续步骤
            self._log("[步骤1/3] 跳过校园网认证")
            self._proceed_after_auth()

    def _on_auth_result(self, success, message):
        """认证结果回调"""
        # 只有当前联动包含认证步骤时才处理
        if not getattr(self, "_linkage_pending_steps", None):
            return
        if "auth" not in self._linkage_pending_steps:
            return

        if success and self._in_campus:
            delay = self.config_manager.get_global("linkage_delay", 3)
            self._log(f"[步骤1/3] 校园网认证成功 ✓（{message}），{delay}秒后启动后续步骤...")
            QTimer.singleShot(delay * 1000, self._proceed_after_auth)
        elif not success:
            self._log(f"[步骤1/3] 校园网认证失败 ✗：{message}，联动中止")
            self._log(self._get_modules_status_text())
            self.btn_linkage.setEnabled(True)
            self.btn_linkage.setText("🚀 一键联动")
            self.tray_icon.show_message("联动失败", f"认证失败：{message}")
            self._linkage_pending_steps = None

    def _proceed_after_auth(self):
        """认证步骤完成（成功或跳过）后，执行后续 tunnel/mount 步骤"""
        try:
            steps = getattr(self, "_linkage_pending_steps", []) or []
            labels = dict(LINKAGE_STEPS)
            if "tunnel" in steps:
                self._log("[步骤2/3] 启动所有 SSH 隧道...")
                self.tunnel_manager.start_all()
            else:
                self._log("[步骤2/3] 跳过 SSH 隧道步骤")
            if "mount" in steps:
                self._log("[步骤3/3] 启动所有 SSHFS 挂载...")
                self.mount_manager.start_all()
            else:
                self._log("[步骤3/3] 跳过 SSHFS 挂载步骤")
            executed = "、".join(labels[k] for k in steps if k in ("tunnel", "mount"))
            self._log(f"===== 联动完成（执行了: {executed or '仅认证'}） =====")
            self._log(self._get_modules_status_text())
        except Exception as e:
            self._log(f"联动过程异常: {e}")
        finally:
            self.btn_linkage.setEnabled(True)
            self.btn_linkage.setText("🚀 一键联动")
            self.tray_icon.show_message("联动完成", "选定步骤已执行")
            self._linkage_pending_steps = None

    def _start_tunnels_and_mounts(self):
        """[已废弃，保留向后兼容] 启动所有隧道和挂载"""
        # 直接调用新的统一入口
        if not getattr(self, "_linkage_pending_steps", None):
            self._linkage_pending_steps = ["tunnel", "mount"]
        self._proceed_after_auth()

    def _update_tray_status(self):
        """更新托盘状态显示"""
        tunnel_total = len(self.config_manager.get_tunnels())
        tunnel_connected = self.tunnel_manager.get_connected_count()
        # 账号认证状态：基于 scheduler 缓存
        account_status = "idle"
        if self.scheduler.last_online is True:
            account_status = "success"
        elif self.scheduler.last_online is False:
            account_status = "failed"
        mount_total = len(self.config_manager.get_mounts())
        mount_mounted = self.mount_manager.get_mounted_count()
        try:
            self.tray_icon.update_status(
                (tunnel_connected, tunnel_total),
                account_status,
                (mount_mounted, mount_total),
            )
        except Exception:
            pass

    # ---------------- 设置页事件处理 ----------------
    def _on_add_ip(self):
        ip = self.input_new_ip.text().strip()
        if not ip:
            return
        # 简单格式校验
        try:
            socket.inet_aton(ip)
        except OSError:
            QMessageBox.warning(self, "错误", "IP 地址格式不正确")
            return
        # 避免重复
        for i in range(self.list_campus_ips.count()):
            if self.list_campus_ips.item(i).text() == ip:
                QMessageBox.information(self, "提示", "该 IP 已存在")
                return
        self.list_campus_ips.addItem(QListWidgetItem(ip))
        self.input_new_ip.clear()

    def _on_del_ip(self):
        row = self.list_campus_ips.currentRow()
        if row >= 0:
            self.list_campus_ips.takeItem(row)

    def _on_browse_plink(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 plink.exe", "", "可执行文件 (*.exe);;所有文件 (*.*)"
        )
        if path:
            self.input_plink_path.setText(path)

    def _on_browse_sshfs(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 sshfs-win.exe", "", "可执行文件 (*.exe);;所有文件 (*.*)"
        )
        if path:
            self.input_sshfs_path.setText(path)

    def _on_autostart_toggled(self, checked):
        if autostart.toggle_autostart(checked):
            self.tray_icon.show_message(
                "开机自启", "已启用" if checked else "已禁用"
            )
        else:
            self.chk_autostart.setChecked(not checked)
            QMessageBox.warning(self, "错误", "修改开机自启失败")

    def _on_save_settings(self):
        self.config_manager.set_global("minimize_to_tray_on_close", self.chk_minimize_tray.isChecked())
        self.config_manager.set_global("auto_start_on_launch", self.chk_auto_linkage.isChecked())
        self.config_manager.set_global("linkage_delay", self.input_linkage_delay.value())

        # 总览页卡片显隐（保存后立即生效）
        cards = []
        if self.chk_card_auth.isChecked():
            cards.append("auth")
        if self.chk_card_tunnel.isChecked():
            cards.append("tunnel")
        if self.chk_card_mount.isChecked():
            cards.append("mount")
        if self.chk_card_smb_service.isChecked():
            cards.append("smb_service")
        if self.chk_card_smb_mount.isChecked():
            cards.append("smb_mount")
        self.config_manager.set_global("overview_cards", cards)
        self._apply_overview_card_visibility()

        # 重复启动行为（下次启动的第二实例按此分流）
        self.config_manager.set_global(
            "duplicate_launch_action", self.combo_duplicate_launch.currentData()
        )

        # 校园网 IP 白名单
        ips = []
        for i in range(self.list_campus_ips.count()):
            ips.append(self.list_campus_ips.item(i).text())
        self.config_manager.set_global("campus_ips", ips)

        # plink 路径
        plink = self.input_plink_path.text().strip()
        self.config_manager.set_global("plink_path", plink)
        if plink and os.path.exists(plink):
            self.tunnel_manager.set_plink_path(plink)

        # SSHFS 路径
        sshfs = self.input_sshfs_path.text().strip()
        self.config_manager.set_global("sshfs_path", sshfs)
        if sshfs:
            self.mount_manager.set_sshfs_path(sshfs)

        # 立即触发一次 IP 检测以更新按钮状态
        self._check_campus_ip()

        QMessageBox.information(self, "成功", "设置已保存")

    # ---------------- 日志 ----------------
    def _log(self, msg):
        """记录联动日志"""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] {msg}"
        self._logs.append(line)
        if len(self._logs) > 500:
            self._logs = self._logs[-300:]
        self.linkage_log_view.append(line)

    # ---------------- 配置导入/导出 ----------------
    def _on_export_config(self):
        """导出配置：先选择模块，再选择保存位置"""
        dialog = ExportConfigDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        modules = dialog.get_selected_modules()
        if not modules:
            QMessageBox.warning(self, "提示", "请至少选择一个要导出的模块")
            return

        default_name = f"stu_network_toolbox_config_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存配置文件", default_name, "JSON 配置 (*.json);;所有文件 (*.*)"
        )
        if not path:
            return

        success, info = self.config_manager.export_to_file(path, modules=modules)
        if success:
            module_names = "、".join(MODULE_LABELS.get(m, m) for m in info)
            QMessageBox.information(
                self, "导出成功",
                f"已导出模块：\n  {module_names}\n\n文件路径：\n  {path}"
            )
        else:
            err = info[0] if info else "未知错误"
            QMessageBox.warning(self, "导出失败", f"导出配置失败：\n{err}")

    def _on_import_config(self):
        """导入配置：选择文件 → 预览 → 选择导入模式 → 应用"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择配置文件", "", "JSON 配置 (*.json);;所有文件 (*.*)"
        )
        if not path:
            return

        # 先读取文件做预览
        try:
            with open(path, "r", encoding="utf-8") as f:
                preview = json.load(f)
        except json.JSONDecodeError as e:
            QMessageBox.warning(self, "错误", f"配置文件 JSON 格式错误：\n{e}")
            return
        except Exception as e:
            QMessageBox.warning(self, "错误", f"读取配置文件失败：\n{e}")
            return

        # 识别模块清单（兼容规范化格式与简化格式）
        if isinstance(preview, dict) and "data" in preview and "schema_version" in preview:
            mods = preview.get("modules") or list(preview["data"].keys())
            exported_at = preview.get("exported_at", "未知")
            schema_version = preview.get("schema_version", "未知")
            valid_mods = [m for m in mods if m in EXPORTABLE_MODULES]
        elif isinstance(preview, dict):
            mods = [k for k in EXPORTABLE_MODULES if k in preview]
            exported_at = "（简化格式）"
            schema_version = "未知"
            valid_mods = mods
        else:
            QMessageBox.warning(self, "错误", "配置文件格式不正确")
            return

        if not valid_mods:
            QMessageBox.warning(self, "错误", "配置文件中未找到可导入的模块")
            return

        # 弹出询问对话框：显示预览 + 选择导入模式
        mod_names = "、".join(MODULE_LABELS.get(m, m) for m in valid_mods)
        msg = QMessageBox(self)
        msg.setWindowTitle("导入配置")
        msg.setIcon(QMessageBox.Question)
        msg.setText(
            f"配置文件信息：\n"
            f"  Schema 版本: {schema_version}\n"
            f"  导出时间: {exported_at}\n"
            f"  包含模块: {mod_names}\n\n"
            f"请选择导入模式（导入前会自动备份当前配置）："
        )
        btn_replace = msg.addButton("覆盖（清空后替换）", QMessageBox.AcceptRole)
        btn_merge = msg.addButton("合并追加（按 id 去重）", QMessageBox.AcceptRole)
        btn_cancel = msg.addButton("取消", QMessageBox.RejectRole)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked is btn_replace:
            mode = "replace"
        elif clicked is btn_merge:
            mode = "merge"
        else:
            return

        success, stats, errors = self.config_manager.import_from_file(path, mode=mode)
        if success:
            stats_lines = []
            for k in EXPORTABLE_MODULES:
                v = stats.get(k, 0)
                if k == "global":
                    stats_lines.append(f"  {MODULE_LABELS[k]}: {v} 项")
                else:
                    stats_lines.append(f"  {MODULE_LABELS[k]}: {v} 条")
            stats_text = "\n".join(stats_lines)
            errors_text = "\n".join(errors) if errors else "无"
            QMessageBox.information(
                self, "导入成功",
                f"导入模式：{'覆盖' if mode == 'replace' else '合并'}\n\n统计:\n{stats_text}\n\n备注:\n{errors_text}\n\n建议重启软件以确保所有变更生效。"
            )
            # 重新加载 UI
            self._reload_after_import()
        else:
            errors_text = "\n".join(errors) if errors else "未知错误"
            QMessageBox.warning(self, "导入失败", errors_text)

    def _reload_after_import(self):
        """导入配置后重新加载所有 UI"""
        try:
            # 重新加载设置页
            self._load_settings()
            # 重新加载三个标签页的列表
            self.net_auth_tab.reload_settings()
            self.ssh_tunnel_tab._refresh_tunnel_list()
            self.sshfs_mount_tab._refresh_mount_list()
            # 重新应用 plink / sshfs 路径
            plink = self.config_manager.get_global("plink_path", "")
            if plink and os.path.exists(plink):
                self.tunnel_manager.set_plink_path(plink)
            sshfs = self.config_manager.get_global("sshfs_path", "")
            if sshfs:
                self.mount_manager.set_sshfs_path(sshfs)
            # 触发一次 IP 检测以更新按钮状态
            self._check_campus_ip()
        except Exception as e:
            QMessageBox.warning(self, "警告", f"重载 UI 时出错：\n{e}\n\n建议重启软件以应用全部配置。")

    # ---------------- 主页控制按钮回调（v1.0.2 新增）----------------
    def _on_home_auth_login(self):
        """主页按钮：立即登录校园网"""
        account = self.config_manager.get_active_account()
        if not account:
            QMessageBox.warning(self, "提示", "请先在「校园网认证」标签页配置并激活一个账号")
            self.tabs.setCurrentWidget(self.net_auth_tab)
            return
        self._log("[主页] 触发校园网立即登录")
        self.scheduler.login_now()

    def _on_home_auth_logout(self):
        """主页按钮：立即登出校园网"""
        self._log("[主页] 触发校园网立即登出")
        self.scheduler.logout_now()

    def _on_home_auth_check(self):
        """主页按钮：联网测试（启动子线程检测外网联通性）"""
        # 防止重复点击：禁用按钮
        if hasattr(self, "btn_home_auth_check"):
            self.btn_home_auth_check.setEnabled(False)
            self.lbl_home_net_status.setText("外网: 检测中...")
            self.lbl_home_net_status.setStyleSheet(
                f"font-size: 12px; color: {COLOR_GRAY_SOLID}; padding-top: 4px;"
            )

        account = self.config_manager.get_active_account()
        if not account:
            if hasattr(self, "btn_home_auth_check"):
                self.btn_home_auth_check.setEnabled(True)
                self.lbl_home_net_status.setText("外网: 未配置账号")
                self.lbl_home_net_status.setStyleSheet(
                    f"font-size: 12px; color: {COLOR_CORAL_SOLID}; padding-top: 4px;"
                )
            return

        # 创建子线程执行 check_network（避免阻塞 UI）
        from PySide6.QtCore import QThread
        from net_auth.net_monitor import check_network

        class _HomeCheckThread(QThread):
            from PySide6.QtCore import Signal as _Signal
            done = _Signal(bool, str)

            def __init__(self, acc):
                super().__init__()
                self.acc = acc

            def run(self):
                ok, msg = check_network(self.acc)
                self.done.emit(ok, msg)

        self._home_net_thread = _HomeCheckThread(account)
        self._home_net_thread.done.connect(self._on_home_net_check_done)
        self._home_net_thread.start()

    def _on_home_net_check_done(self, ok, msg):
        """主页网络检测完成回调"""
        if not hasattr(self, "btn_home_auth_check"):
            return
        self.btn_home_auth_check.setEnabled(True)
        if ok:
            self.lbl_home_net_status.setText("外网: ✓ 已联通")
            self.lbl_home_net_status.setStyleSheet(
                f"font-size: 12px; color: {COLOR_GREEN_SOLID}; "
                f"font-weight: bold; padding-top: 4px;"
            )
            self._log(f"[主页] ✓ 外网联通正常: {msg}")
        else:
            self.lbl_home_net_status.setText("外网: ✗ 未联通")
            self.lbl_home_net_status.setStyleSheet(
                f"font-size: 12px; color: {COLOR_CORAL_SOLID}; "
                f"font-weight: bold; padding-top: 4px;"
            )
            self._log(f"[主页] ✗ 外网未联通: {msg}")

    def _on_home_tunnel_start(self):
        """主页按钮：启动所有 SSH 隧道"""
        tunnels = self.config_manager.get_tunnels()
        if not tunnels:
            QMessageBox.warning(self, "提示", "请先在「SSH 隧道」标签页配置隧道")
            self.tabs.setCurrentWidget(self._ssh_tunnel_scroll)
            return
        self._log(f"[主页] 启动所有 SSH 隧道（共 {len(tunnels)} 条）")
        self.tunnel_manager.start_all()

    def _on_home_tunnel_stop(self):
        """主页按钮：停止所有 SSH 隧道"""
        reply = QMessageBox.question(
            self, "确认停止",
            "确定要停止所有 SSH 隧道吗？",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self._log("[主页] 停止所有 SSH 隧道")
        self.tunnel_manager.stop_all()

    def _on_home_mount_start(self):
        """主页按钮：启动所有 SSHFS 挂载"""
        mounts = self.config_manager.get_mounts()
        if not mounts:
            QMessageBox.warning(self, "提示", "请先在「SSHFS 挂载」标签页配置挂载")
            self.tabs.setCurrentWidget(self._sshfs_mount_scroll)
            return
        self._log(f"[主页] 启动所有 SSHFS 挂载（共 {len(mounts)} 条）")
        self.mount_manager.start_all()

    def _on_home_mount_stop(self):
        """主页按钮：停止所有 SSHFS 挂载"""
        reply = QMessageBox.question(
            self, "确认卸载",
            "确定要卸载所有 SSHFS 挂载吗？\n\n注意：外部挂载（盘符已由其他途径挂载）不会被卸载。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self._log("[主页] 卸载所有 SSHFS 挂载")
        self.mount_manager.stop_all()

    def _on_home_smb_start(self):
        """主页按钮：启动 SMB 服务（全部启用共享 + 防火墙 + 专用账号）"""
        self._log("[主页] 启动 SMB 服务")
        if not self.smb_manager.apply_start():
            self._log("[主页] 启动被拒绝（无启用共享或校验未通过），详情见「SMB 服务」页日志")

    def _on_home_smb_stop(self):
        """主页按钮：关闭 SMB 服务（删启用共享 + 停服务）"""
        reply = QMessageBox.question(
            self, "确认关闭",
            "确定要关闭 SMB 服务吗？\n\n"
            "· 删除全部启用中的共享，虚拟机将无法继续访问\n"
            "· 防火墙规则保留（由各共享条目管理）\n\n"
            "需要管理员权限（UAC 弹窗选择“是”）。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self._log("[主页] 关闭 SMB 服务")
        self.smb_manager.apply_stop()

    def _on_home_smb_conn_connect_all(self):
        """主页按钮：连接全部启用的 SMB 挂载"""
        self._log("[主页] 连接全部 SMB 挂载")
        cfgs = [c for c in self.smb_conn_manager.get_conn_cfgs() if c.get("enabled", True)]
        if not cfgs:
            self._log("[主页] 没有启用的 SMB 连接，详情见「SMB 连接」页")
            return
        for c in cfgs:
            self.smb_conn_manager.connect_share(c["id"])

    def _on_home_smb_conn_disconnect_all(self):
        """主页按钮：断开全部启用的 SMB 挂载（每条经守门校验）"""
        reply = QMessageBox.question(
            self, "确认断开",
            "确定断开全部启用的 SMB 挂载吗？\n\n"
            "每条都经过安全守门（盘符远端路径与配置一致才断开）。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self._log("[主页] 断开全部 SMB 挂载")
        cfgs = [c for c in self.smb_conn_manager.get_conn_cfgs() if c.get("enabled", True)]
        for c in cfgs:
            self.smb_conn_manager.disconnect_share(c["id"])

    # ---------------- 窗口关闭行为 ----------------
    def closeEvent(self, event):
        """重写关闭事件：根据设置最小化到托盘或真正退出"""
        minimize_to_tray = self.config_manager.get_global(
            "minimize_to_tray_on_close", True
        )
        if minimize_to_tray and not self._force_quit:
            event.ignore()
            self.hide()
            self.tray_icon.show_message(
                "汕头大学网络工具箱",
                "程序已最小化到系统托盘，点击托盘图标可恢复"
            )
        else:
            # 真正退出前清理
            self.cleanup()
            event.accept()

    def force_quit(self):
        """外部调用：真正退出程序"""
        self._force_quit = True
        # 先清理所有资源
        self.cleanup()
        # 直接调用 app.quit() 退出整个应用程序
        # （因为设置了 setQuitOnLastWindowClosed(False)，单纯 close() 不会退出）
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def cleanup(self):
        """清理所有资源（退出前调用）"""
        try:
            self.ip_timer.stop()
        except Exception:
            pass
        try:
            if hasattr(self, "overview_timer"):
                self.overview_timer.stop()
        except Exception:
            pass
        try:
            if hasattr(self, "net_check_timer"):
                self.net_check_timer.stop()
        except Exception:
            pass
        try:
            self.flow_monitor.stop()
        except Exception:
            pass
        try:
            self.scheduler.stop()
        except Exception:
            pass
        try:
            self.tunnel_manager.cleanup()
        except Exception:
            pass
        try:
            self.mount_manager.cleanup()
        except Exception:
            pass
        try:
            self.smb_manager.cleanup()
        except Exception:
            pass
        try:
            self.smb_conn_manager.cleanup()
        except Exception:
            pass

    def auto_linkage(self):
        """启动时自动执行联动（由 main.py 调用）"""
        self._on_linkage()
