# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SSH 隧道标签页 UI

基于参考 ssh_tunnel_manager/main_window.py 的 UI 部分，改为 QWidget（非 QMainWindow）。
"""
import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QLabel, QLineEdit, QSpinBox,
    QCheckBox, QPushButton, QFileDialog, QGroupBox, QTextEdit,
    QTabWidget, QMessageBox, QComboBox, QSplitter,
)

from config import create_tunnel_template
from ssh_tunnel.worker import (
    STATUS_STOPPED, STATUS_CONNECTING, STATUS_CONNECTED,
    STATUS_RECONNECTING, STATUS_ERROR
)
from theme import (
    success_button_style,
    COLOR_GRAY_SOLID, COLOR_BLUE_SOLID, COLOR_GREEN_SOLID,
    COLOR_YELLOW_SOLID, COLOR_CORAL_SOLID,
)


STATUS_TEXT = {
    STATUS_STOPPED: "已停止",
    STATUS_CONNECTING: "连接中",
    STATUS_CONNECTED: "已连接",
    STATUS_RECONNECTING: "重连中",
    STATUS_ERROR: "错误",
}

# 状态颜色：使用马卡龙配色（不透明，用于列表项文字）
STATUS_COLOR = {
    STATUS_STOPPED: COLOR_GRAY_SOLID,
    STATUS_CONNECTING: COLOR_BLUE_SOLID,
    STATUS_CONNECTED: COLOR_GREEN_SOLID,
    STATUS_RECONNECTING: COLOR_YELLOW_SOLID,
    STATUS_ERROR: COLOR_CORAL_SOLID,
}


def _mono_font(point_size=9):
    """等宽字体（日志用），跟随系统等宽字体设置"""
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPointSize(point_size)
    return font


class SshTunnelTab(QWidget):
    """SSH 隧道标签页

    信号:
        status_changed(str, str): tunnel_id, status（透传 manager 信号）
        log_message(str, str):    tunnel_id, message（透传 manager 信号）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    def __init__(self, config_manager, tunnel_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.tunnel_manager = tunnel_manager
        self.current_tunnel_id = None
        self.tunnel_status = {}  # {tunnel_id: status}
        self.tunnel_logs = {}    # {tunnel_id: [log lines]}

        self._build_ui()
        self._refresh_tunnel_list()

        # 连接 manager 信号
        self.tunnel_manager.status_changed.connect(self._on_status_changed)
        self.tunnel_manager.status_changed.connect(self.status_changed.emit)
        self.tunnel_manager.log_message.connect(self._on_log_message)
        self.tunnel_manager.log_message.connect(self.log_message.emit)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter, 1)

        # 左侧：隧道列表 + 操作按钮
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        list_label = QLabel("隧道列表")
        left_layout.addWidget(list_label)

        self.tunnel_list = QListWidget()
        self.tunnel_list.currentItemChanged.connect(self._on_tunnel_selected)
        left_layout.addWidget(self.tunnel_list, 1)

        btn_row1 = QHBoxLayout()
        self.btn_add = QPushButton("+ 添加")
        self.btn_add.clicked.connect(self._on_add_tunnel)
        self.btn_del = QPushButton("- 删除")
        self.btn_del.clicked.connect(self._on_delete_tunnel)
        btn_row1.addWidget(self.btn_add)
        btn_row1.addWidget(self.btn_del)
        left_layout.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        self.btn_start = QPushButton("启动")
        self.btn_start.clicked.connect(self._on_start_tunnel)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.clicked.connect(self._on_stop_tunnel)
        btn_row2.addWidget(self.btn_start)
        btn_row2.addWidget(self.btn_stop)
        left_layout.addLayout(btn_row2)

        btn_row3 = QHBoxLayout()
        self.btn_start_all = QPushButton("全部启动")
        self.btn_start_all.clicked.connect(self._on_start_all)
        self.btn_stop_all = QPushButton("全部停止")
        self.btn_stop_all.clicked.connect(self._on_stop_all)
        btn_row3.addWidget(self.btn_start_all)
        btn_row3.addWidget(self.btn_stop_all)
        left_layout.addLayout(btn_row3)

        self.status_label = QLabel("状态: 0/0 已连接")
        left_layout.addWidget(self.status_label)

        splitter.addWidget(left)

        # 右侧：配置 + 日志（Tab 切换）
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()
        right_layout.addWidget(self.tabs, 1)

        # Tab1: 隧道配置
        config_tab = QWidget()
        config_layout = QVBoxLayout(config_tab)
        self._build_config_form(config_layout)
        self.tabs.addTab(config_tab, "隧道配置")

        # Tab2: 日志
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(_mono_font())
        log_layout.addWidget(self.log_view)

        log_btn_row = QHBoxLayout()
        self.btn_clear_log = QPushButton("清空日志")
        self.btn_clear_log.clicked.connect(self._on_clear_log)
        log_btn_row.addStretch()
        log_btn_row.addWidget(self.btn_clear_log)
        log_layout.addLayout(log_btn_row)
        self.tabs.addTab(log_tab, "运行日志")

        splitter.addWidget(right)
        splitter.setSizes([300, 600])

    def _build_config_form(self, layout):
        form_box = QGroupBox("隧道配置")
        form = QFormLayout(form_box)
        form.setLabelAlignment(Qt.AlignRight)

        self.input_name = QLineEdit()
        form.addRow("名称:", self.input_name)

        self.input_local_port = QSpinBox()
        self.input_local_port.setRange(1, 65535)
        self.input_local_port.setValue(8787)
        form.addRow("本地端口:", self.input_local_port)

        self.input_remote_host = QLineEdit("")
        form.addRow("远程主机:", self.input_remote_host)

        self.input_remote_port = QSpinBox()
        self.input_remote_port.setRange(1, 65535)
        self.input_remote_port.setValue(8787)
        form.addRow("远程端口:", self.input_remote_port)

        self.input_ssh_host = QLineEdit("")
        form.addRow("SSH 服务器:", self.input_ssh_host)

        self.input_ssh_port = QSpinBox()
        self.input_ssh_port.setRange(1, 65535)
        self.input_ssh_port.setValue(22)
        form.addRow("SSH 端口:", self.input_ssh_port)

        self.input_ssh_user = QLineEdit("")
        form.addRow("用户名:", self.input_ssh_user)

        key_row = QHBoxLayout()
        self.input_key_file = QLineEdit()
        self.input_key_file.setPlaceholderText("选择 OpenSSH 私钥文件（如 ~/.ssh/id_ed25519）")
        self.btn_browse_key = QPushButton("浏览...")
        self.btn_browse_key.clicked.connect(self._on_browse_key)
        key_row.addWidget(self.input_key_file, 1)
        key_row.addWidget(self.btn_browse_key)
        form.addRow("私钥文件:", key_row)

        self.chk_enabled = QCheckBox("启用此隧道")
        self.chk_enabled.setChecked(True)
        form.addRow("", self.chk_enabled)

        self.chk_auto_reconnect = QCheckBox("启用自动重连")
        self.chk_auto_reconnect.setChecked(True)
        form.addRow("", self.chk_auto_reconnect)

        rc_row = QHBoxLayout()
        self.input_reconnect_interval = QSpinBox()
        self.input_reconnect_interval.setRange(1, 3600)
        self.input_reconnect_interval.setValue(5)
        self.input_reconnect_interval.setSuffix(" 秒")
        rc_row.addWidget(self.input_reconnect_interval)

        self.input_max_reconnect = QSpinBox()
        self.input_max_reconnect.setRange(0, 9999)
        self.input_max_reconnect.setValue(0)
        self.input_max_reconnect.setSuffix(" 次")
        self.input_max_reconnect.setSpecialValueText("无限")
        rc_row.addWidget(QLabel("最大重连:"))
        rc_row.addWidget(self.input_max_reconnect)
        form.addRow("重连间隔:", rc_row)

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
    def _refresh_tunnel_list(self):
        # 阻塞信号避免 currentItemChanged 触发递归
        self.tunnel_list.blockSignals(True)
        self.tunnel_list.clear()
        for t in self.config_manager.get_tunnels():
            status = self.tunnel_status.get(t["id"], STATUS_STOPPED)
            text = f"{t['name']}  [{STATUS_TEXT.get(status, status)}]  "
            text += f"{t['local_port']} → {t['remote_host']}:{t['remote_port']}"
            item = QListWidgetItem(text)
            color = QColor(STATUS_COLOR.get(status, COLOR_GRAY_SOLID))
            item.setForeground(color)
            if not t.get("enabled", True):
                # 禁用的隧道用斜体表示
                f = item.font()
                f.setItalic(True)
                item.setFont(f)
            item.setData(Qt.UserRole, t["id"])
            self.tunnel_list.addItem(item)
        if self.current_tunnel_id:
            # 恢复选中
            for i in range(self.tunnel_list.count()):
                if self.tunnel_list.item(i).data(Qt.UserRole) == self.current_tunnel_id:
                    self.tunnel_list.setCurrentRow(i)
                    break
        self.tunnel_list.blockSignals(False)
        self._update_status_label()

    def _update_status_label(self):
        total = len(self.config_manager.get_tunnels())
        connected = sum(1 for s in self.tunnel_status.values() if s == STATUS_CONNECTED)
        self.status_label.setText(f"状态: {connected}/{total} 已连接")

    def _load_config_to_form(self, tunnel_id):
        t = self.config_manager.get_tunnel(tunnel_id)
        if not t:
            return
        self.input_name.setText(t.get("name", ""))
        self.input_local_port.setValue(t.get("local_port", 8787))
        self.input_remote_host.setText(t.get("remote_host", ""))
        self.input_remote_port.setValue(t.get("remote_port", 8787))
        self.input_ssh_host.setText(t.get("ssh_host", ""))
        self.input_ssh_port.setValue(t.get("ssh_port", 22))
        self.input_ssh_user.setText(t.get("ssh_user", ""))
        self.input_key_file.setText(t.get("key_file", ""))
        self.chk_enabled.setChecked(t.get("enabled", True))
        self.chk_auto_reconnect.setChecked(t.get("auto_reconnect", True))
        self.input_reconnect_interval.setValue(t.get("reconnect_interval", 5))
        self.input_max_reconnect.setValue(t.get("max_reconnect", 0))

    def _collect_form_config(self):
        return {
            "name": self.input_name.text().strip() or "未命名隧道",
            "local_port": self.input_local_port.value(),
            "remote_host": self.input_remote_host.text().strip(),
            "remote_port": self.input_remote_port.value(),
            "ssh_host": self.input_ssh_host.text().strip(),
            "ssh_port": self.input_ssh_port.value(),
            "ssh_user": self.input_ssh_user.text().strip(),
            "key_file": self.input_key_file.text().strip(),
            "enabled": self.chk_enabled.isChecked(),
            "auto_reconnect": self.chk_auto_reconnect.isChecked(),
            "reconnect_interval": self.input_reconnect_interval.value(),
            "max_reconnect": self.input_max_reconnect.value(),
        }

    # ---------------- 事件处理 ----------------
    def _on_tunnel_selected(self, current, previous):
        if current is None:
            return
        tunnel_id = current.data(Qt.UserRole)
        self.current_tunnel_id = tunnel_id
        self._load_config_to_form(tunnel_id)
        self._show_log_for_tunnel(tunnel_id)

    def _on_add_tunnel(self):
        t = create_tunnel_template()
        self.config_manager.add_tunnel(t)
        self.current_tunnel_id = t["id"]
        self._refresh_tunnel_list()
        # 选中新添加的项
        for i in range(self.tunnel_list.count()):
            if self.tunnel_list.item(i).data(Qt.UserRole) == t["id"]:
                self.tunnel_list.setCurrentRow(i)
                break

    def _on_delete_tunnel(self):
        if not self.current_tunnel_id:
            return
        reply = QMessageBox.question(
            self, "确认删除",
            "确定要删除隧道吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        # 先停止
        if self.tunnel_manager.is_running(self.current_tunnel_id):
            self.tunnel_manager.stop_tunnel(self.current_tunnel_id)
        self.config_manager.delete_tunnel(self.current_tunnel_id)
        self.tunnel_status.pop(self.current_tunnel_id, None)
        self.tunnel_logs.pop(self.current_tunnel_id, None)
        self.current_tunnel_id = None
        self._refresh_tunnel_list()
        if self.tunnel_list.count() > 0:
            self.tunnel_list.setCurrentRow(0)

    def _on_save_config(self):
        if not self.current_tunnel_id:
            QMessageBox.information(self, "提示", "请先选择或添加一个隧道")
            return
        updates = self._collect_form_config()
        # 简单校验
        if not updates["remote_host"]:
            QMessageBox.warning(self, "错误", "远程主机不能为空")
            return
        if not updates["ssh_host"]:
            QMessageBox.warning(self, "错误", "SSH 服务器不能为空")
            return
        if not updates["key_file"]:
            QMessageBox.warning(self, "错误", "请选择私钥文件")
            return
        if not os.path.exists(updates["key_file"]):
            QMessageBox.warning(self, "错误", f"私钥文件不存在:\n{updates['key_file']}")
            return
        # PuTTY .ppk 格式检查：OpenSSH 无法读取，提前拦截
        try:
            with open(updates["key_file"], "r", encoding="utf-8", errors="replace") as f:
                if f.read(64).startswith("PuTTY-User-Key-File"):
                    QMessageBox.warning(
                        self, "错误",
                        "检测到 PuTTY 格式私钥（.ppk），OpenSSH 无法直接读取。\n\n"
                        "请先转换为 OpenSSH 格式：\n"
                        "  sudo apt install putty-tools\n"
                        f"  puttygen {updates['key_file']} -O private-openssh -o {updates['key_file']}.openssh\n\n"
                        "然后把私钥文件改为新生成的文件。"
                    )
                    return
        except OSError:
            pass

        self.config_manager.update_tunnel(self.current_tunnel_id, updates)
        self._refresh_tunnel_list()
        QMessageBox.information(self, "成功", "配置已保存")

    def _on_start_tunnel(self):
        if not self.current_tunnel_id:
            return
        # 启动前先保存配置
        updates = self._collect_form_config()
        self.config_manager.update_tunnel(self.current_tunnel_id, updates)
        self._refresh_tunnel_list()
        if self.tunnel_manager.is_running(self.current_tunnel_id):
            QMessageBox.information(self, "提示", "该隧道已在运行")
            return
        self.tunnel_manager.start_tunnel(self.current_tunnel_id)

    def _on_stop_tunnel(self):
        if not self.current_tunnel_id:
            return
        self.tunnel_manager.stop_tunnel(self.current_tunnel_id)

    def _on_start_all(self):
        self.tunnel_manager.start_all()

    def _on_stop_all(self):
        self.tunnel_manager.stop_all()

    def _on_browse_key(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择私钥文件（OpenSSH 格式）", "", "所有文件 (*.*)"
        )
        if path:
            self.input_key_file.setText(path)

    def _on_clear_log(self):
        if self.current_tunnel_id:
            self.tunnel_logs[self.current_tunnel_id] = []
        self.log_view.clear()

    # ---------------- 信号回调 ----------------
    def _on_status_changed(self, tunnel_id, status):
        self.tunnel_status[tunnel_id] = status
        self._refresh_tunnel_list()

    def _on_log_message(self, tunnel_id, message):
        # 缓存日志
        if tunnel_id not in self.tunnel_logs:
            self.tunnel_logs[tunnel_id] = []
        self.tunnel_logs[tunnel_id].append(message)
        # 限制日志长度
        if len(self.tunnel_logs[tunnel_id]) > 2000:
            self.tunnel_logs[tunnel_id] = self.tunnel_logs[tunnel_id][-1000:]
        # 仅当当前选中的隧道时显示
        if tunnel_id == self.current_tunnel_id:
            self.log_view.append(message)

    def _show_log_for_tunnel(self, tunnel_id):
        self.log_view.clear()
        logs = self.tunnel_logs.get(tunnel_id, [])
        for line in logs:
            self.log_view.append(line)
