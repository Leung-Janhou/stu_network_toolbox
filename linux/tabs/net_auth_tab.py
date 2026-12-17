# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""校园网认证标签页 UI

基于参考 stu_net_authenticator/main_window.py，改为 QWidget（非 QMainWindow）。
Linux 版：四块布局（账号配置｜定时设置｜当天流量｜运行日志）与 Windows v1.0.5 一致；
日志字体使用系统等宽字体（QFontDatabase），与 Windows 的 Consolas 区分。
"""
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QTime
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QLabel, QLineEdit, QSpinBox,
    QTimeEdit, QCheckBox, QPushButton, QTextEdit,
    QGroupBox, QMessageBox, QComboBox, QScrollArea, QFrame,
)

from config import (
    create_account_template, decode_password, FLOW_ALERT_RULES_DEFAULT,
)
from net_auth.auth_worker import (
    STATUS_IDLE, STATUS_AUTHENTICATING, STATUS_SUCCESS, STATUS_FAILED,
    STATUS_ALREADY_ONLINE, STATUS_FROZEN,
)
from net_auth.net_monitor import check_network
from tabs.flow_widget import FlowPanel
from theme import (
    primary_button_style, success_button_style, danger_button_style,
    compact_button_style, COLOR_TEXT_LIGHT,
)


def _mono_font(point_size=9):
    """等宽字体（日志用），跟随系统等宽字体设置（Linux 无 Consolas）。"""
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPointSize(point_size)
    return font


STATUS_TEXT = {
    STATUS_IDLE: "空闲",
    STATUS_AUTHENTICATING: "认证中",
    STATUS_SUCCESS: "已认证",
    STATUS_FAILED: "失败",
    STATUS_ALREADY_ONLINE: "已认证",           # v1.0.2：用户已在线视为已认证
    STATUS_FROZEN: "已被冻结，请稍后再试",     # v1.0.2：用户被冻结
}


class NetAuthTab(QWidget):
    """校园网认证标签页

    信号:
        status_changed(str, str): account_id, status（透传 scheduler 信号）
        log_message(str, str):    account_id, message（透传 scheduler 信号）
        auth_result(bool, str):   认证结果（透传 scheduler 信号）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    auth_result = Signal(bool, str)
    flow_refresh_requested = Signal()
    flow_interval_changed = Signal(int)  # 保存定时设置后通知监控线程更新查询间隔

    def __init__(self, config_manager, scheduler, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.scheduler = scheduler
        self.current_account_id = None
        self.logs = []  # 全局日志

        self._build_ui()
        self._load_settings()
        self._refresh_account_list()

        # 连接调度器信号
        self.scheduler.log_message.connect(self._on_log_message)
        self.scheduler.log_message.connect(self.log_message.emit)
        self.scheduler.status_changed.connect(self._on_status_changed)
        self.scheduler.status_changed.connect(self.status_changed.emit)
        self.scheduler.auth_result.connect(self.auth_result.emit)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        # 小屏幕防护：内容放在透明滚动区里，视口小于内容最小尺寸时可滚动，不再挤压重叠
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; } "
            "QScrollArea > QWidget > QWidget { background: transparent; } "
            "QScrollArea > QWidget#qt_scrollarea_viewport { background: transparent; }"
        )
        content = QWidget()
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(6)

        # 顶部：账号选择
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("当前激活账号:"))
        self.combo_active = QComboBox()
        self.combo_active.currentIndexChanged.connect(self._on_active_changed)
        top_row.addWidget(self.combo_active, 1)

        self.btn_add = QPushButton("+ 添加")
        self.btn_add.clicked.connect(self._on_add_account)
        self.btn_del = QPushButton("- 删除")
        self.btn_del.clicked.connect(self._on_delete_account)
        top_row.addWidget(self.btn_add)
        top_row.addWidget(self.btn_del)
        main_layout.addLayout(top_row)

        # 上行：账号配置 | 定时设置（各占一半、等高）
        top_blocks = QHBoxLayout()
        top_blocks.setSpacing(8)
        top_blocks.addWidget(self._build_config_block(), 1)
        top_blocks.addWidget(self._build_schedule_block(), 1)
        main_layout.addLayout(top_blocks)

        # 下行：流量（1/3）| 运行日志（2/3），占满剩余高度
        bottom_blocks = QHBoxLayout()
        bottom_blocks.setSpacing(8)
        self.flow_panel = FlowPanel(show_details=True)
        self.flow_panel.refresh_requested.connect(self.flow_refresh_requested.emit)
        bottom_blocks.addWidget(self.flow_panel, 1)
        bottom_blocks.addWidget(self._build_log_block(), 2)
        main_layout.addLayout(bottom_blocks, 1)

        scroll.setWidget(content)
        outer_layout.addWidget(scroll)

    def _build_config_block(self):
        box = QGroupBox("账号配置")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(10, 14, 10, 8)
        box_layout.setSpacing(4)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setVerticalSpacing(6)
        form.setHorizontalSpacing(10)

        self.input_name = QLineEdit()
        form.addRow("名称:", self.input_name)

        self.input_login_url = QLineEdit("")
        form.addRow("认证 URL:", self.input_login_url)

        self.input_logout_url = QLineEdit("")
        form.addRow("登出 URL:", self.input_logout_url)

        self.input_username = QLineEdit()
        form.addRow("用户名:", self.input_username)

        self.input_password = QLineEdit()
        self.input_password.setEchoMode(QLineEdit.Password)
        self.input_password.setPlaceholderText("输入密码")
        form.addRow("密码:", self.input_password)

        self.chk_remember = QCheckBox("记住密码（rememberPwd=1）")
        form.addRow("", self.chk_remember)

        self.input_check_url = QLineEdit("")
        form.addRow("检测 URL:", self.input_check_url)

        self.chk_enabled = QCheckBox("启用此账号")
        self.chk_enabled.setChecked(True)
        form.addRow("", self.chk_enabled)

        self.chk_auto_relogin = QCheckBox("启用自动重登录")
        self.chk_auto_relogin.setChecked(True)
        form.addRow("", self.chk_auto_relogin)

        rl_row = QHBoxLayout()
        rl_row.setSpacing(6)
        self.input_relogin_interval = QSpinBox()
        self.input_relogin_interval.setRange(1, 3600)
        self.input_relogin_interval.setValue(60)
        self.input_relogin_interval.setSuffix(" 秒")
        rl_row.addWidget(self.input_relogin_interval)

        # 与前一个输入框保持间距，避免「最大重登录」标签紧贴上一个控件
        rl_row.addSpacing(16)
        self.input_max_relogin = QSpinBox()
        self.input_max_relogin.setRange(0, 9999)
        self.input_max_relogin.setValue(0)
        self.input_max_relogin.setSuffix(" 次")
        self.input_max_relogin.setSpecialValueText("无限")
        rl_row.addWidget(QLabel("最大重登录:"))
        rl_row.addWidget(self.input_max_relogin)
        form.addRow("重登录间隔:", rl_row)

        box_layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_save = QPushButton("保存配置")
        self.btn_save.clicked.connect(self._on_save_config)
        self.btn_save.setStyleSheet(success_button_style())
        btn_row.addWidget(self.btn_save)
        box_layout.addLayout(btn_row)
        return box

    def _build_schedule_block(self):
        box = QGroupBox("定时设置")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(10, 14, 10, 8)
        box_layout.setSpacing(4)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setVerticalSpacing(6)
        form.setHorizontalSpacing(10)

        self.chk_schedule_enabled = QCheckBox("启用每日定时登录")
        self.chk_schedule_enabled.setChecked(True)
        form.addRow("", self.chk_schedule_enabled)

        # 多个时间点：左侧已设置列表；右侧为「输入框在上、加减按钮横排在下」两行
        times_row = QHBoxLayout()
        times_row.setSpacing(4)
        self.list_times = QListWidget()
        self.list_times.setFixedHeight(96)
        times_row.addWidget(self.list_times, 1)

        times_ctrl = QVBoxLayout()
        times_ctrl.setSpacing(4)
        self.input_new_time = QTimeEdit()
        self.input_new_time.setDisplayFormat("HH:mm")
        self.input_new_time.setTime(QTime(6, 30))
        self.input_new_time.setWrapping(True)
        self.input_new_time.setFixedSize(96, 28)
        self.input_new_time.setToolTip("输入 HH:MM，或用滚轮/上下方向键/右侧箭头调整时间")
        times_ctrl.addWidget(self.input_new_time)

        times_btn_row = QHBoxLayout()
        times_btn_row.setSpacing(4)
        times_btn_row.addStretch()
        self.btn_add_time = QPushButton("＋")
        self.btn_add_time.setFixedSize(28, 28)
        self.btn_add_time.setStyleSheet(compact_button_style())
        self.btn_add_time.setToolTip("添加定时时间")
        self.btn_add_time.clicked.connect(self._on_add_time)
        times_btn_row.addWidget(self.btn_add_time)

        self.btn_del_time = QPushButton("－")
        self.btn_del_time.setFixedSize(28, 28)
        self.btn_del_time.setStyleSheet(compact_button_style())
        self.btn_del_time.setToolTip("删除选中的定时时间")
        self.btn_del_time.clicked.connect(self._on_del_time)
        times_btn_row.addWidget(self.btn_del_time)
        times_btn_row.addStretch()
        times_ctrl.addLayout(times_btn_row)
        times_ctrl.addStretch()
        times_row.addLayout(times_ctrl)
        form.addRow("定时时间:", times_row)

        self.chk_login_on_launch = QCheckBox("程序启动时自动登录")
        self.chk_login_on_launch.setChecked(True)
        form.addRow("", self.chk_login_on_launch)

        self.chk_auto_reconnect = QCheckBox("断线自动重连")
        self.chk_auto_reconnect.setChecked(True)
        form.addRow("", self.chk_auto_reconnect)

        self.input_check_interval = QSpinBox()
        self.input_check_interval.setRange(10, 3600)
        self.input_check_interval.setValue(60)
        self.input_check_interval.setSuffix(" 秒")
        form.addRow("检测间隔:", self.input_check_interval)

        retry_row = QHBoxLayout()
        retry_row.setSpacing(6)
        self.input_retry_times = QSpinBox()
        self.input_retry_times.setRange(1, 20)
        self.input_retry_times.setValue(3)
        self.input_retry_times.setSuffix(" 次")
        retry_row.addWidget(self.input_retry_times)

        # 与前一个输入框保持间距，避免「重试间隔」标签紧贴上一个控件
        retry_row.addSpacing(16)
        self.input_retry_interval = QSpinBox()
        self.input_retry_interval.setRange(1, 300)
        self.input_retry_interval.setValue(5)
        self.input_retry_interval.setSuffix(" 秒")
        retry_row.addWidget(QLabel("重试间隔:"))
        retry_row.addWidget(self.input_retry_interval)
        form.addRow("失败重试:", retry_row)

        # ---- 当天流量刷新间隔（存 global.flow_refresh_interval，秒）----
        self.input_flow_refresh_interval = QSpinBox()
        self.input_flow_refresh_interval.setRange(10, 3600)
        self.input_flow_refresh_interval.setValue(30)
        self.input_flow_refresh_interval.setSuffix(" 秒")
        self.input_flow_refresh_interval.setToolTip(
            "当天流量的自动查询间隔（10–3600 秒），保存后立即生效"
        )
        form.addRow("流量刷新间隔:", self.input_flow_refresh_interval)

        # ---- 流量告警规则（放在定时设置块内）----
        self.chk_flow_alert_enabled = QCheckBox("启用流量告警")
        self.chk_flow_alert_enabled.setChecked(True)
        self.chk_flow_alert_enabled.setToolTip(
            "关闭后仍按「流量刷新间隔」查询并显示流量，只是不弹气泡、不写告警日志"
        )
        form.addRow("", self.chk_flow_alert_enabled)

        rules_row = QHBoxLayout()
        rules_row.setSpacing(4)
        self.list_alert_rules = QListWidget()
        self.list_alert_rules.setFixedHeight(96)
        rules_row.addWidget(self.list_alert_rules, 1)

        rules_ctrl = QVBoxLayout()
        rules_ctrl.setSpacing(4)
        self.input_new_alert_rule = QSpinBox()
        self.input_new_alert_rule.setRange(1, 99)
        self.input_new_alert_rule.setValue(15)
        self.input_new_alert_rule.setSuffix(" %")
        self.input_new_alert_rule.setFixedSize(96, 28)
        self.input_new_alert_rule.setToolTip("剩余百分比阈值（1–99）")
        rules_ctrl.addWidget(self.input_new_alert_rule)

        rules_btn_row = QHBoxLayout()
        rules_btn_row.setSpacing(4)
        rules_btn_row.addStretch()
        self.btn_add_alert_rule = QPushButton("＋")
        self.btn_add_alert_rule.setFixedSize(28, 28)
        self.btn_add_alert_rule.setStyleSheet(compact_button_style())
        self.btn_add_alert_rule.setToolTip("添加流量告警阈值")
        self.btn_add_alert_rule.clicked.connect(self._on_add_alert_rule)
        rules_btn_row.addWidget(self.btn_add_alert_rule)

        self.btn_del_alert_rule = QPushButton("－")
        self.btn_del_alert_rule.setFixedSize(28, 28)
        self.btn_del_alert_rule.setStyleSheet(compact_button_style())
        self.btn_del_alert_rule.setToolTip("删除选中的流量告警阈值")
        self.btn_del_alert_rule.clicked.connect(self._on_del_alert_rule)
        rules_btn_row.addWidget(self.btn_del_alert_rule)
        rules_btn_row.addStretch()
        rules_ctrl.addLayout(rules_btn_row)
        rules_ctrl.addStretch()
        rules_row.addLayout(rules_ctrl)
        form.addRow("剩余阈值:", rules_row)

        # 提示文字放在表单外，避免小屏换行时与列表重叠
        box_layout.addLayout(form)

        hint = QLabel("剩余 ≤ 阈值时托盘气泡提醒；每档每天一次，跨天/换账号重置")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_LIGHT};")
        box_layout.addWidget(hint)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_save_schedule = QPushButton("保存定时设置")
        self.btn_save_schedule.clicked.connect(self._on_save_schedule)
        self.btn_save_schedule.setStyleSheet(success_button_style())
        btn_row.addWidget(self.btn_save_schedule)
        box_layout.addLayout(btn_row)
        return box

    def _build_log_block(self):
        box = QGroupBox("运行日志")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(10, 14, 10, 8)
        box_layout.setSpacing(4)

        log_btn_row = QHBoxLayout()
        self.btn_login = QPushButton("立即登录")
        self.btn_login.clicked.connect(self._on_login)
        self.btn_login.setStyleSheet(primary_button_style())
        self.btn_logout = QPushButton("立即登出")
        self.btn_logout.clicked.connect(self._on_logout)
        self.btn_logout.setStyleSheet(danger_button_style())
        # v1.0.2：新增网络检测按钮
        self.btn_check_net = QPushButton("🌐 网络检测")
        self.btn_check_net.clicked.connect(self._on_check_network)
        log_btn_row.addWidget(self.btn_login)
        log_btn_row.addWidget(self.btn_logout)
        log_btn_row.addWidget(self.btn_check_net)
        log_btn_row.addStretch()
        # 外网联通状态标签（与按钮同行显示）
        self.lbl_net_status = QLabel("外网: 检测中...")
        self.lbl_net_status.setStyleSheet("font-size: 12px; color: #999999;")
        log_btn_row.addWidget(self.lbl_net_status)
        self.btn_clear_log = QPushButton("清空日志")
        self.btn_clear_log.clicked.connect(self._on_clear_log)
        log_btn_row.addWidget(self.btn_clear_log)
        box_layout.addLayout(log_btn_row)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(_mono_font())
        box_layout.addWidget(self.log_view, 1)

        self.status_label = QLabel("状态: 空闲")
        box_layout.addWidget(self.status_label)
        return box

    # ---------------- 配置加载/保存 ----------------
    def _load_settings(self):
        # 加载定时设置（存放在 global 中）
        self.chk_schedule_enabled.setChecked(self.config_manager.get_global("schedule_enabled", True))
        self.list_times.clear()
        for t in self.config_manager.get_global("schedule_times", ["06:31"]):
            self.list_times.addItem(QListWidgetItem(t))
        self.chk_login_on_launch.setChecked(self.config_manager.get_global("schedule_login_on_launch", True))
        self.chk_auto_reconnect.setChecked(self.config_manager.get_global("schedule_auto_reconnect", True))
        self.input_check_interval.setValue(self.config_manager.get_global("schedule_check_interval", 60))
        self.input_retry_times.setValue(self.config_manager.get_global("schedule_retry_times", 3))
        self.input_retry_interval.setValue(self.config_manager.get_global("schedule_retry_interval", 5))

        # 加载流量刷新间隔与告警规则（同属定时设置块）
        self.input_flow_refresh_interval.setValue(
            self.config_manager.get_global("flow_refresh_interval", 30)
        )
        self.chk_flow_alert_enabled.setChecked(
            self.config_manager.get_global("flow_alert_enabled", True)
        )
        self._set_alert_rules_ui(
            self.config_manager.get_global(
                "flow_alert_rules", FLOW_ALERT_RULES_DEFAULT
            )
        )

    def reload_settings(self):
        """重新加载定时设置、告警规则与账号列表（配置导入后调用）。"""
        self._load_settings()
        self._refresh_account_list()

    def _set_alert_rules_ui(self, rules):
        """按从高到低显示告警阈值列表，每个条目携带整数阈值。"""
        self.list_alert_rules.clear()
        clean = []
        for rule in rules or []:
            try:
                value = int(rule)
            except (TypeError, ValueError):
                continue
            if 1 <= value <= 99 and value not in clean:
                clean.append(value)
        for value in sorted(clean, reverse=True):
            item = QListWidgetItem(f"剩余 ≤ {value}%")
            item.setData(Qt.UserRole, value)
            self.list_alert_rules.addItem(item)

    def _get_alert_rules_ui(self):
        rules = []
        for i in range(self.list_alert_rules.count()):
            item = self.list_alert_rules.item(i)
            value = item.data(Qt.UserRole)
            if value is None:
                import re
                m = re.search(r"\d+", item.text())
                value = int(m.group()) if m else None
            if value is not None:
                value = int(value)
                if 1 <= value <= 99 and value not in rules:
                    rules.append(value)
        return rules

    def _refresh_account_list(self):
        # 临时阻塞 combo_active 的信号，防止 addItem 触发 _on_active_changed 导致递归
        self.combo_active.blockSignals(True)
        self.combo_active.clear()
        accounts = self.config_manager.get_accounts()
        active_id = self.config_manager.get_global("active_account_id", "")

        for a in accounts:
            label = f"{a['name']}  ({a.get('username', '未设置')})"
            self.combo_active.addItem(label, a["id"])

        # 设置当前激活项
        if active_id:
            for i in range(self.combo_active.count()):
                if self.combo_active.itemData(i) == active_id:
                    self.combo_active.setCurrentIndex(i)
                    break

        # 恢复信号
        self.combo_active.blockSignals(False)

        # 同步当前账号
        if not self.current_account_id and active_id:
            self.current_account_id = active_id
            self._load_config_to_form(active_id)
        elif self.current_account_id:
            self._load_config_to_form(self.current_account_id)

    def _load_config_to_form(self, account_id):
        a = self.config_manager.get_account(account_id)
        if not a:
            return
        self.input_name.setText(a.get("name", ""))
        self.input_login_url.setText(a.get("login_url", ""))
        self.input_logout_url.setText(a.get("logout_url", ""))
        self.input_username.setText(a.get("username", ""))
        # 密码解码
        pwd = a.get("password", "")
        if pwd.startswith("b64:"):
            self.input_password.setText(decode_password(pwd[4:]))
        else:
            self.input_password.setText(pwd)
        remember = a.get("remember_pwd", "0")
        if isinstance(remember, str):
            self.chk_remember.setChecked(remember == "1")
        else:
            self.chk_remember.setChecked(bool(remember))
        self.input_check_url.setText(a.get("check_url", ""))
        self.chk_enabled.setChecked(a.get("enabled", True))
        self.chk_auto_relogin.setChecked(a.get("auto_relogin", True))
        self.input_relogin_interval.setValue(a.get("relogin_interval", 60))
        self.input_max_relogin.setValue(a.get("max_relogin", 0))

    def _collect_form_config(self):
        return {
            "name": self.input_name.text().strip() or "未命名账号",
            "login_url": self.input_login_url.text().strip(),
            "logout_url": self.input_logout_url.text().strip(),
            "username": self.input_username.text().strip(),
            "password": self.input_password.text(),  # 不 strip，密码可能有空格
            "remember_pwd": "1" if self.chk_remember.isChecked() else "0",
            "check_url": self.input_check_url.text().strip(),
            "enabled": self.chk_enabled.isChecked(),
            "auto_relogin": self.chk_auto_relogin.isChecked(),
            "relogin_interval": self.input_relogin_interval.value(),
            "max_relogin": self.input_max_relogin.value(),
        }

    # ---------------- 事件处理 ----------------
    def _on_active_changed(self, index):
        if index < 0:
            return
        account_id = self.combo_active.itemData(index)
        if account_id:
            self.config_manager.set_active_account(account_id)
            self.current_account_id = account_id
            self._load_config_to_form(account_id)

    def _on_add_account(self):
        a = create_account_template()
        self.config_manager.add_account(a)
        self.config_manager.set_active_account(a["id"])
        self.current_account_id = a["id"]
        self._refresh_account_list()
        self._load_config_to_form(a["id"])

    def _on_delete_account(self):
        if not self.current_account_id:
            return
        reply = QMessageBox.question(
            self, "确认删除",
            "确定要删除此账号吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self.config_manager.delete_account(self.current_account_id)
        self.current_account_id = None
        self._refresh_account_list()
        if self.combo_active.count() > 0:
            self.combo_active.setCurrentIndex(0)

    def _on_save_config(self):
        if not self.current_account_id:
            QMessageBox.information(self, "提示", "请先选择或添加一个账号")
            return
        updates = self._collect_form_config()
        if not updates["username"]:
            QMessageBox.warning(self, "错误", "用户名不能为空")
            return
        if not updates["password"]:
            QMessageBox.warning(self, "错误", "密码不能为空")
            return
        if not updates["login_url"]:
            QMessageBox.warning(self, "错误", "认证 URL 不能为空")
            return

        self.config_manager.update_account(self.current_account_id, updates)
        self._refresh_account_list()
        QMessageBox.information(self, "成功", "配置已保存")

    def _on_login(self):
        # 先保存当前编辑的配置
        if self.current_account_id:
            updates = self._collect_form_config()
            self.config_manager.update_account(self.current_account_id, updates)
            self._refresh_account_list()
        self.scheduler.login_now()

    def _on_logout(self):
        self.scheduler.logout_now()

    def _on_add_time(self):
        # QTimeEdit 自带格式与范围校验，直接读取规范化后的 HH:MM
        formatted = self.input_new_time.time().toString("HH:mm")
        # 避免重复
        for i in range(self.list_times.count()):
            if self.list_times.item(i).text() == formatted:
                QMessageBox.information(self, "提示", "该时间已存在")
                return
        self.list_times.addItem(QListWidgetItem(formatted))

    def _on_del_time(self):
        row = self.list_times.currentRow()
        if row >= 0:
            self.list_times.takeItem(row)

    def _on_add_alert_rule(self):
        value = self.input_new_alert_rule.value()
        rules = self._get_alert_rules_ui()
        if value in rules:
            QMessageBox.information(self, "提示", "该阈值已存在")
            return
        rules.append(value)
        self._set_alert_rules_ui(rules)

    def _on_del_alert_rule(self):
        row = self.list_alert_rules.currentRow()
        if row >= 0:
            self.list_alert_rules.takeItem(row)

    def _on_save_schedule(self):
        times = []
        for i in range(self.list_times.count()):
            times.append(self.list_times.item(i).text())
        if not times and self.chk_schedule_enabled.isChecked():
            QMessageBox.warning(self, "错误", "请至少添加一个定时时间")
            return

        rules = self._get_alert_rules_ui()
        if not rules and self.chk_flow_alert_enabled.isChecked():
            QMessageBox.warning(self, "错误", "请至少添加一个流量告警阈值")
            return

        self.config_manager.set_global("schedule_enabled", self.chk_schedule_enabled.isChecked())
        self.config_manager.set_global("schedule_times", times)
        self.config_manager.set_global("schedule_login_on_launch", self.chk_login_on_launch.isChecked())
        self.config_manager.set_global("schedule_auto_reconnect", self.chk_auto_reconnect.isChecked())
        self.config_manager.set_global("schedule_check_interval", self.input_check_interval.value())
        self.config_manager.set_global("schedule_retry_times", self.input_retry_times.value())
        self.config_manager.set_global("schedule_retry_interval", self.input_retry_interval.value())
        self.config_manager.set_global(
            "flow_refresh_interval", self.input_flow_refresh_interval.value()
        )
        self.config_manager.set_global("flow_alert_enabled", self.chk_flow_alert_enabled.isChecked())
        self.config_manager.set_global("flow_alert_rules", rules)

        # 重启调度器以应用新配置；流量监控改用信号通知新间隔
        self.scheduler.stop()
        self.scheduler.start()
        self.flow_interval_changed.emit(self.input_flow_refresh_interval.value())
        QMessageBox.information(self, "成功", "定时设置与流量告警规则已保存并生效")

    def _on_clear_log(self):
        self.logs.clear()
        self.log_view.clear()

    def _on_check_network(self):
        """v1.0.2：手动触发外网联通测试"""
        # 防止重复点击
        self.btn_check_net.setEnabled(False)
        self.lbl_net_status.setText("外网: 检测中...")
        self.lbl_net_status.setStyleSheet("font-size: 12px; color: #999999;")
        self._run_net_check()

    def _run_net_check(self):
        """启动子线程执行网络检测"""
        from PySide6.QtCore import QThread
        account = self.config_manager.get_active_account()
        if not account:
            self.btn_check_net.setEnabled(True)
            self.lbl_net_status.setText("外网: 未配置账号")
            self.lbl_net_status.setStyleSheet("font-size: 12px; color: #D88888;")
            return

        class _CheckThread(QThread):
            from PySide6.QtCore import Signal as _Signal
            done = _Signal(bool, str)

            def __init__(self, acc):
                super().__init__()
                self.acc = acc

            def run(self):
                ok, msg = check_network(self.acc)
                self.done.emit(ok, msg)

        self._net_thread = _CheckThread(account)
        self._net_thread.done.connect(self._on_net_check_done)
        self._net_thread.start()

    def _on_net_check_done(self, ok, msg):
        """网络检测完成回调"""
        self.btn_check_net.setEnabled(True)
        if ok:
            self.lbl_net_status.setText("外网: ✓ 已联通")
            self.lbl_net_status.setStyleSheet("font-size: 12px; color: #7FBF8E; font-weight: bold;")
            self._on_log_message("", f"[网络] ✓ 外网联通正常: {msg}")
        else:
            self.lbl_net_status.setText("外网: ✗ 未联通")
            self.lbl_net_status.setStyleSheet("font-size: 12px; color: #D88888; font-weight: bold;")
            self._on_log_message("", f"[网络] ✗ 外网未联通: {msg}")

    # ---------------- 信号回调 ----------------
    def _on_status_changed(self, account_id, status):
        self.status_label.setText(f"状态: {STATUS_TEXT.get(status, status)}")

    def _on_log_message(self, account_id, message):
        """记录并显示日志"""
        # message 已包含时间戳（由 auth_worker / scheduler 添加）
        self.logs.append(message)
        # 限制日志长度
        if len(self.logs) > 2000:
            self.logs = self.logs[-1000:]
        self.log_view.append(message)

    def append_log(self, message):
        """追加一条已带时间戳的日志（供 FlowMonitor 调用）。"""
        self._on_log_message("", message)
