# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SSHFS 挂载标签页 UI

基于参考 sshfs_auto_mount/main_window.py，改为 QWidget（非 QMainWindow）。
"""
import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QLabel, QLineEdit, QSpinBox,
    QCheckBox, QPushButton, QFileDialog, QGroupBox, QTextEdit,
    QTabWidget, QMessageBox, QComboBox, QSplitter,
)

from config import create_mount_template
from sshfs_mount.worker import (
    STATUS_STOPPED, STATUS_MOUNTING, STATUS_MOUNTED,
    STATUS_REMOUNTING, STATUS_ERROR, STATUS_EXTERNAL
)
from theme import (
    success_button_style,
    COLOR_GRAY_SOLID, COLOR_BLUE_SOLID, COLOR_GREEN_SOLID,
    COLOR_YELLOW_SOLID, COLOR_CORAL_SOLID, COLOR_PURPLE_SOLID,
)


STATUS_TEXT = {
    STATUS_STOPPED: "已停止",
    STATUS_MOUNTING: "挂载中",
    STATUS_MOUNTED: "已挂载",
    STATUS_REMOUNTING: "重挂载中",
    STATUS_ERROR: "错误",
    STATUS_EXTERNAL: "外部挂载",
}

# 状态颜色：使用马卡龙配色（不透明，用于列表项文字）
STATUS_COLOR = {
    STATUS_STOPPED: COLOR_GRAY_SOLID,
    STATUS_MOUNTING: COLOR_BLUE_SOLID,
    STATUS_MOUNTED: COLOR_GREEN_SOLID,
    STATUS_REMOUNTING: COLOR_YELLOW_SOLID,
    STATUS_ERROR: COLOR_CORAL_SOLID,
    STATUS_EXTERNAL: COLOR_PURPLE_SOLID,  # 淡紫（外部挂载）
}

# 可选盘符 A-Z
DRIVE_LETTERS = [chr(c) for c in range(ord("A"), ord("Z") + 1)]

# UNC 前缀选项
UNC_PREFIXES = [
    ("sshfs.k", "sshfs.k (密钥认证 + 相对home)"),
    ("sshfs.kr", "sshfs.kr (密钥认证 + 相对root)"),
    ("sshfs", "sshfs (密码认证 + 相对home)"),
    ("sshfs.r", "sshfs.r (密码认证 + 相对root)"),
]


class SshfsMountTab(QWidget):
    """SSHFS 挂载标签页

    信号:
        status_changed(str, str): mount_id, status（透传 manager 信号）
        log_message(str, str):    mount_id, message（透传 manager 信号）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    def __init__(self, config_manager, mount_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.mount_manager = mount_manager
        self.current_mount_id = None
        self.mount_status = {}  # {mount_id: status}
        self.mount_logs = {}    # {mount_id: [log lines]}

        self._build_ui()
        self._refresh_mount_list()

        # 连接信号
        self.mount_manager.status_changed.connect(self._on_status_changed)
        self.mount_manager.status_changed.connect(self.status_changed.emit)
        self.mount_manager.log_message.connect(self._on_log_message)
        self.mount_manager.log_message.connect(self.log_message.emit)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter, 1)

        # 左侧：挂载列表 + 操作按钮
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        list_label = QLabel("挂载列表")
        left_layout.addWidget(list_label)

        self.mount_list = QListWidget()
        self.mount_list.currentItemChanged.connect(self._on_mount_selected)
        left_layout.addWidget(self.mount_list, 1)

        btn_row1 = QHBoxLayout()
        self.btn_add = QPushButton("+ 添加")
        self.btn_add.clicked.connect(self._on_add_mount)
        self.btn_del = QPushButton("- 删除")
        self.btn_del.clicked.connect(self._on_delete_mount)
        btn_row1.addWidget(self.btn_add)
        btn_row1.addWidget(self.btn_del)
        left_layout.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        self.btn_start = QPushButton("挂载")
        self.btn_start.clicked.connect(self._on_start_mount)
        self.btn_stop = QPushButton("卸载")
        self.btn_stop.clicked.connect(self._on_stop_mount)
        btn_row2.addWidget(self.btn_start)
        btn_row2.addWidget(self.btn_stop)
        left_layout.addLayout(btn_row2)

        btn_row3 = QHBoxLayout()
        self.btn_start_all = QPushButton("全部挂载")
        self.btn_start_all.clicked.connect(self._on_start_all)
        self.btn_stop_all = QPushButton("全部卸载")
        self.btn_stop_all.clicked.connect(self._on_stop_all)
        btn_row3.addWidget(self.btn_start_all)
        btn_row3.addWidget(self.btn_stop_all)
        left_layout.addLayout(btn_row3)

        self.status_label = QLabel("状态: 0/0 已挂载")
        left_layout.addWidget(self.status_label)

        splitter.addWidget(left)

        # 右侧：配置 + 日志（Tab 切换）
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()
        right_layout.addWidget(self.tabs, 1)

        # Tab1: 挂载配置
        config_tab = QWidget()
        config_layout = QVBoxLayout(config_tab)
        self._build_config_form(config_layout)
        self.tabs.addTab(config_tab, "挂载配置")

        # Tab2: 日志
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        log_layout.addWidget(self.log_view)

        log_btn_row = QHBoxLayout()
        self.btn_clear_log = QPushButton("清空日志")
        self.btn_clear_log.clicked.connect(self._on_clear_log)
        log_btn_row.addStretch()
        log_btn_row.addWidget(self.btn_clear_log)
        log_layout.addLayout(log_btn_row)
        self.tabs.addTab(log_tab, "运行日志")

        splitter.addWidget(right)
        splitter.setSizes([300, 660])

    def _build_config_form(self, layout):
        form_box = QGroupBox("挂载配置")
        form = QFormLayout(form_box)
        form.setLabelAlignment(Qt.AlignRight)

        self.input_name = QLineEdit()
        form.addRow("名称:", self.input_name)

        sshfs_row = QHBoxLayout()
        self.input_sshfs_path = QLineEdit()
        self.input_sshfs_path.setPlaceholderText("sshfs-win.exe 路径")
        self.btn_browse_sshfs = QPushButton("浏览...")
        self.btn_browse_sshfs.clicked.connect(self._on_browse_sshfs)
        sshfs_row.addWidget(self.input_sshfs_path, 1)
        sshfs_row.addWidget(self.btn_browse_sshfs)
        form.addRow("SSHFS-Win路径:", sshfs_row)

        self.combo_auth_mode = QComboBox()
        self.combo_auth_mode.addItem("密钥认证", "key")
        self.combo_auth_mode.addItem("密码认证", "password")
        form.addRow("认证模式:", self.combo_auth_mode)

        self.combo_unc_prefix = QComboBox()
        for value, label in UNC_PREFIXES:
            self.combo_unc_prefix.addItem(label, value)
        form.addRow("UNC 前缀:", self.combo_unc_prefix)

        self.input_ssh_user = QLineEdit("")
        form.addRow("SSH 用户:", self.input_ssh_user)

        self.input_ssh_host = QLineEdit("")
        form.addRow("SSH 主机:", self.input_ssh_host)

        self.input_remote_path = QLineEdit("")
        form.addRow("远程路径:", self.input_remote_path)

        self.combo_drive_letter = QComboBox()
        for letter in DRIVE_LETTERS:
            self.combo_drive_letter.addItem(letter, letter)
        form.addRow("盘符:", self.combo_drive_letter)

        self.input_password = QLineEdit()
        self.input_password.setEchoMode(QLineEdit.Password)
        self.input_password.setPlaceholderText("密码认证模式下填写")
        form.addRow("密码:", self.input_password)

        key_row = QHBoxLayout()
        self.input_key_file = QLineEdit()
        self.input_key_file.setPlaceholderText("选择私钥文件（密钥认证模式）")
        self.btn_browse_key = QPushButton("浏览...")
        self.btn_browse_key.clicked.connect(self._on_browse_key)
        key_row.addWidget(self.input_key_file, 1)
        key_row.addWidget(self.btn_browse_key)
        form.addRow("私钥文件:", key_row)

        self.chk_enabled = QCheckBox("启用此挂载")
        self.chk_enabled.setChecked(True)
        form.addRow("", self.chk_enabled)

        self.chk_auto_remount = QCheckBox("启用自动重挂载")
        self.chk_auto_remount.setChecked(True)
        form.addRow("", self.chk_auto_remount)

        rc_row = QHBoxLayout()
        self.input_remount_interval = QSpinBox()
        self.input_remount_interval.setRange(1, 3600)
        self.input_remount_interval.setValue(5)
        self.input_remount_interval.setSuffix(" 秒")
        rc_row.addWidget(self.input_remount_interval)

        self.input_max_remount = QSpinBox()
        self.input_max_remount.setRange(0, 9999)
        self.input_max_remount.setValue(0)
        self.input_max_remount.setSuffix(" 次")
        self.input_max_remount.setSpecialValueText("无限")
        rc_row.addWidget(QLabel("最大重挂载:"))
        rc_row.addWidget(self.input_max_remount)
        form.addRow("重挂载间隔:", rc_row)

        self.input_check_path = QLineEdit()
        self.input_check_path.setPlaceholderText("如 backup_20260717（留空仅检测盘符根目录）")
        form.addRow("挂载验证路径:", self.input_check_path)

        # 盘符被占用时是否视为已挂载（处理 UAC 会话隔离导致的检测失败）
        self.chk_skip_if_occupied = QCheckBox("盘符已被占用则视为已挂载（推荐）")
        self.chk_skip_if_occupied.setChecked(True)
        self.chk_skip_if_occupied.setToolTip(
            "当 sshfs-win 报告 Status=80070050（盘符已被占用）时，\n"
            "直接视为挂载成功（因为盘符被占用必然意味着已挂载到正确位置）。\n"
            "如需挂载到其他网络位置，请取消勾选并选择其他盘符。"
        )
        form.addRow("", self.chk_skip_if_occupied)

        layout.addWidget(form_box)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("保存配置")
        self.btn_save.clicked.connect(self._on_save_config)
        self.btn_save.setStyleSheet(success_button_style())
        btn_row.addStretch()
        btn_row.addWidget(self.btn_save)
        layout.addLayout(btn_row)

        layout.addStretch()

    # ---------------- 配置加载/保存 ----------------
    def _refresh_mount_list(self):
        # 阻塞信号避免 currentItemChanged 触发递归
        self.mount_list.blockSignals(True)
        self.mount_list.clear()
        for m in self.config_manager.get_mounts():
            status = self.mount_status.get(m["id"], STATUS_STOPPED)
            text = f"{m['name']}  [{STATUS_TEXT.get(status, status)}]  "
            text += f"{m.get('ssh_user', '')}@{m.get('ssh_host', '')} -> {m.get('drive_letter', '')}:"
            item = QListWidgetItem(text)
            color = QColor(STATUS_COLOR.get(status, COLOR_GRAY_SOLID))
            item.setForeground(color)
            if not m.get("enabled", True):
                # 禁用的挂载用斜体表示
                f = item.font()
                f.setItalic(True)
                item.setFont(f)
            item.setData(Qt.UserRole, m["id"])
            self.mount_list.addItem(item)
        if self.current_mount_id:
            # 恢复选中
            for i in range(self.mount_list.count()):
                if self.mount_list.item(i).data(Qt.UserRole) == self.current_mount_id:
                    self.mount_list.setCurrentRow(i)
                    break
        self.mount_list.blockSignals(False)
        self._update_status_label()

    def _update_status_label(self):
        total = len(self.config_manager.get_mounts())
        # 已挂载 + 外部挂载 都算作"已挂载"
        connected = sum(
            1 for s in self.mount_status.values()
            if s in (STATUS_MOUNTED, STATUS_EXTERNAL)
        )
        self.status_label.setText(f"状态: {connected}/{total} 已挂载")

    def _load_config_to_form(self, mount_id):
        m = self.config_manager.get_mount(mount_id)
        if not m:
            return
        # 阻塞 combo 信号，避免 setCurrentIndex 触发 currentIndexChanged
        self.combo_auth_mode.blockSignals(True)
        self.combo_unc_prefix.blockSignals(True)
        self.combo_drive_letter.blockSignals(True)

        self.input_name.setText(m.get("name", ""))
        self.input_sshfs_path.setText(m.get("sshfs_path", ""))
        # 认证模式
        auth_mode = m.get("auth_mode", "key")
        idx = self.combo_auth_mode.findData(auth_mode)
        if idx >= 0:
            self.combo_auth_mode.setCurrentIndex(idx)
        # UNC 前缀
        unc_prefix = m.get("unc_prefix", "sshfs.k")
        idx = self.combo_unc_prefix.findData(unc_prefix)
        if idx >= 0:
            self.combo_unc_prefix.setCurrentIndex(idx)
        self.input_ssh_user.setText(m.get("ssh_user", ""))
        self.input_ssh_host.setText(m.get("ssh_host", ""))
        self.input_remote_path.setText(m.get("remote_path", ""))
        # 盘符
        drive_letter = m.get("drive_letter", "Z")
        idx = self.combo_drive_letter.findData(drive_letter)
        if idx >= 0:
            self.combo_drive_letter.setCurrentIndex(idx)
        self.input_password.setText(m.get("password", ""))
        self.input_key_file.setText(m.get("key_file", ""))
        self.chk_enabled.setChecked(m.get("enabled", True))
        self.chk_auto_remount.setChecked(m.get("auto_remount", True))
        self.input_remount_interval.setValue(m.get("remount_interval", 5))
        self.input_max_remount.setValue(m.get("max_remount", 0))
        self.input_check_path.setText(m.get("check_path", ""))
        self.chk_skip_if_occupied.setChecked(m.get("skip_if_occupied", True))

        # 恢复信号
        self.combo_auth_mode.blockSignals(False)
        self.combo_unc_prefix.blockSignals(False)
        self.combo_drive_letter.blockSignals(False)

    def _collect_form_config(self):
        return {
            "name": self.input_name.text().strip() or "未命名挂载",
            "sshfs_path": self.input_sshfs_path.text().strip(),
            "auth_mode": self.combo_auth_mode.currentData(),
            "unc_prefix": self.combo_unc_prefix.currentData(),
            "ssh_user": self.input_ssh_user.text().strip(),
            "ssh_host": self.input_ssh_host.text().strip(),
            "remote_path": self.input_remote_path.text().strip(),
            "drive_letter": self.combo_drive_letter.currentData(),
            "password": self.input_password.text(),
            "key_file": self.input_key_file.text().strip(),
            "enabled": self.chk_enabled.isChecked(),
            "auto_remount": self.chk_auto_remount.isChecked(),
            "remount_interval": self.input_remount_interval.value(),
            "max_remount": self.input_max_remount.value(),
            "check_path": self.input_check_path.text().strip().replace("/", "\\").strip("\\"),
            "skip_if_occupied": self.chk_skip_if_occupied.isChecked(),
        }

    # ---------------- 事件处理 ----------------
    def _on_mount_selected(self, current, previous):
        if current is None:
            return
        mount_id = current.data(Qt.UserRole)
        self.current_mount_id = mount_id
        self._load_config_to_form(mount_id)
        self._show_log_for_mount(mount_id)

    def _on_add_mount(self):
        m = create_mount_template()
        # 继承全局 sshfs_path
        g = self.config_manager.get_global()
        m["sshfs_path"] = g.get("sshfs_path", m["sshfs_path"])
        self.config_manager.add_mount(m)
        self.current_mount_id = m["id"]
        self._refresh_mount_list()
        # 选中新添加的项
        for i in range(self.mount_list.count()):
            if self.mount_list.item(i).data(Qt.UserRole) == m["id"]:
                self.mount_list.setCurrentRow(i)
                break

    def _on_delete_mount(self):
        if not self.current_mount_id:
            return
        reply = QMessageBox.question(
            self, "确认删除",
            "确定要删除挂载吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        # 先卸载
        if self.mount_manager.is_running(self.current_mount_id):
            self.mount_manager.stop_mount(self.current_mount_id)
        self.config_manager.delete_mount(self.current_mount_id)
        self.mount_status.pop(self.current_mount_id, None)
        self.mount_logs.pop(self.current_mount_id, None)
        self.current_mount_id = None
        self._refresh_mount_list()
        if self.mount_list.count() > 0:
            self.mount_list.setCurrentRow(0)

    def _on_save_config(self):
        if not self.current_mount_id:
            QMessageBox.information(self, "提示", "请先选择或添加一个挂载")
            return
        updates = self._collect_form_config()
        # 简单校验
        if not updates["ssh_host"]:
            QMessageBox.warning(self, "错误", "SSH 主机不能为空")
            return
        if not updates["ssh_user"]:
            QMessageBox.warning(self, "错误", "SSH 用户不能为空")
            return
        if not updates["remote_path"]:
            QMessageBox.warning(self, "错误", "远程路径不能为空")
            return
        if not updates["sshfs_path"]:
            QMessageBox.warning(self, "错误", "SSHFS-Win 路径不能为空")
            return
        if not os.path.exists(updates["sshfs_path"]):
            QMessageBox.warning(self, "错误", f"sshfs-win.exe 不存在:\n{updates['sshfs_path']}")
            return
        if updates["auth_mode"] == "key":
            if not updates["key_file"]:
                QMessageBox.warning(self, "错误", "密钥认证模式下请选择私钥文件")
                return
            if not os.path.exists(updates["key_file"]):
                QMessageBox.warning(self, "错误", f"私钥文件不存在:\n{updates['key_file']}")
                return

        self.config_manager.update_mount(self.current_mount_id, updates)
        self._refresh_mount_list()
        QMessageBox.information(self, "成功", "配置已保存")

    def _on_start_mount(self):
        if not self.current_mount_id:
            return
        # 挂载前先保存配置
        updates = self._collect_form_config()
        self.config_manager.update_mount(self.current_mount_id, updates)
        self._refresh_mount_list()
        if self.mount_manager.is_running(self.current_mount_id):
            QMessageBox.information(self, "提示", "该挂载已在运行")
            return
        self.mount_manager.start_mount(self.current_mount_id)

    def _on_stop_mount(self):
        if not self.current_mount_id:
            return
        self.mount_manager.stop_mount(self.current_mount_id)

    def _on_start_all(self):
        self.mount_manager.start_all()

    def _on_stop_all(self):
        self.mount_manager.stop_all()

    def _on_browse_sshfs(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 sshfs-win.exe", "", "可执行文件 (*.exe);;所有文件 (*.*)"
        )
        if path:
            self.input_sshfs_path.setText(path)

    def _on_browse_key(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择私钥文件", "", "所有文件 (*.*)"
        )
        if path:
            self.input_key_file.setText(path)

    def _on_clear_log(self):
        if self.current_mount_id:
            self.mount_logs[self.current_mount_id] = []
        self.log_view.clear()

    # ---------------- 信号回调 ----------------
    def _on_status_changed(self, mount_id, status):
        self.mount_status[mount_id] = status
        self._refresh_mount_list()

    def _on_log_message(self, mount_id, message):
        # 缓存日志
        if mount_id not in self.mount_logs:
            self.mount_logs[mount_id] = []
        self.mount_logs[mount_id].append(message)
        # 限制日志长度
        if len(self.mount_logs[mount_id]) > 2000:
            self.mount_logs[mount_id] = self.mount_logs[mount_id][-1000:]
        # 仅当当前选中的挂载时显示
        if mount_id == self.current_mount_id:
            self.log_view.append(message)

    def _show_log_for_mount(self, mount_id):
        self.log_view.clear()
        logs = self.mount_logs.get(mount_id, [])
        for line in logs:
            self.log_view.append(line)
