# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 连接标签页 UI（客户端）：net use 映射网络驱动器，连接其他机器的 SMB 共享

页面结构（与服务页同风格）：
- 连接列表（smb_connections 模块，多配置管理：增删选 + 每条表单）
- 条目动作（保存 / 连接 / 断开；守门防误断别人的连接）+ 批量动作（全部连接/断开）
- 运行日志（Consolas 只读）

字段与 Linux 端 SMB 挂载页对齐：备注 / 服务器路径 / 盘符（用户指定）/
用户名 / 密码 / 启用 / 断线自动重连。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QPushButton, QGroupBox, QTextEdit, QMessageBox,
    QListWidget, QListWidgetItem, QCheckBox,
)

from config import create_smb_connection_template
from smb_connection.worker import (
    STATUS_CONNECTED, STATUS_DISCONNECTED, STATUS_CONNECTING,
    STATUS_RECONNECTING, STATUS_ERROR, STATUS_EXTERNAL,
)
from theme import (
    primary_button_style, success_button_style, danger_button_style,
    COLOR_GRAY_SOLID, COLOR_GREEN_SOLID, COLOR_CORAL_SOLID, COLOR_BLUE_SOLID,
)

STATUS_TEXT = {
    STATUS_CONNECTED: "已连接",
    STATUS_DISCONNECTED: "未连接",
    STATUS_CONNECTING: "连接中",
    STATUS_RECONNECTING: "重连中",
    STATUS_ERROR: "错误",
    STATUS_EXTERNAL: "外部连接",
}
STATUS_COLOR = {
    STATUS_CONNECTED: COLOR_GREEN_SOLID,
    STATUS_DISCONNECTED: COLOR_GRAY_SOLID,
    STATUS_CONNECTING: COLOR_BLUE_SOLID,
    STATUS_RECONNECTING: COLOR_BLUE_SOLID,
    STATUS_ERROR: COLOR_CORAL_SOLID,
    STATUS_EXTERNAL: COLOR_CORAL_SOLID,
}


class SmbConnectionTab(QWidget):
    """SMB 连接标签页（多配置客户端）

    信号:
        log_message(str): 透传 manager 日志
    """

    log_message = Signal(str)

    def __init__(self, config_manager, conn_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.conn_manager = conn_manager
        self.current_conn_id = None

        self._build_ui()
        self._refresh_conn_list()

        self.conn_manager.status_changed.connect(self._on_status_changed)
        self.conn_manager.log_message.connect(self._on_log)
        self.conn_manager.log_message.connect(self.log_message.emit)
        self.conn_manager.op_done.connect(self._on_op_done)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        conn_box = QGroupBox("连接列表（映射网络驱动器：net use）")
        conn_layout = QVBoxLayout(conn_box)

        self.conn_list = QListWidget()
        self.conn_list.setMaximumHeight(130)
        self.conn_list.currentItemChanged.connect(self._on_conn_selected)
        conn_layout.addWidget(self.conn_list)

        list_btn_row = QHBoxLayout()
        self.btn_add = QPushButton("+ 添加连接")
        self.btn_add.clicked.connect(self._on_add_conn)
        self.btn_del = QPushButton("- 删除连接")
        self.btn_del.clicked.connect(self._on_delete_conn)
        list_btn_row.addWidget(self.btn_add)
        list_btn_row.addWidget(self.btn_del)
        list_btn_row.addStretch()
        conn_layout.addLayout(list_btn_row)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.input_name = QLineEdit()
        self.input_name.setPlaceholderText("备注，便于识别（如 项目盘-VM）")
        form.addRow("备注:", self.input_name)

        self.input_server = QLineEdit()
        self.input_server.setPlaceholderText(r"远端共享路径，如 \\192.168.82.1\ProjectWoking")
        form.addRow("服务器路径:", self.input_server)

        self.input_drive = QLineEdit()
        self.input_drive.setPlaceholderText("单字母，如 Z（映射为 Z: 盘）")
        self.input_drive.setMaximumWidth(80)
        form.addRow("盘符:", self.input_drive)

        self.input_username = QLineEdit()
        self.input_username.setPlaceholderText("远端账号（留空用当前 Windows 会话凭据）")
        form.addRow("用户名:", self.input_username)

        self.input_password = QLineEdit()
        self.input_password.setEchoMode(QLineEdit.Password)
        self.input_password.setPlaceholderText("远端密码（用户名非空时使用）")
        form.addRow("密码:", self.input_password)

        self.chk_enabled = QCheckBox("启用此连接（参与状态监控与自动重连）")
        self.chk_enabled.setChecked(True)
        form.addRow("", self.chk_enabled)

        self.chk_auto_reconnect = QCheckBox("断线自动重连")
        self.chk_auto_reconnect.setChecked(True)
        form.addRow("", self.chk_auto_reconnect)
        conn_layout.addLayout(form)

        entry_btn_row = QHBoxLayout()
        self.btn_save = QPushButton("保存条目")
        self.btn_save.clicked.connect(self._on_save_conn)
        self.btn_save.setStyleSheet(success_button_style())
        self.btn_connect = QPushButton("连接")
        self.btn_connect.clicked.connect(self._on_connect)
        self.btn_connect.setStyleSheet(primary_button_style())
        self.btn_disconnect = QPushButton("断开")
        self.btn_disconnect.clicked.connect(self._on_disconnect)
        self.btn_disconnect.setStyleSheet(danger_button_style())
        entry_btn_row.addWidget(self.btn_save)
        entry_btn_row.addWidget(self.btn_connect)
        entry_btn_row.addWidget(self.btn_disconnect)
        entry_btn_row.addStretch()
        conn_layout.addLayout(entry_btn_row)

        batch_btn_row = QHBoxLayout()
        self.btn_connect_all = QPushButton("全部连接")
        self.btn_connect_all.clicked.connect(self._on_connect_all)
        self.btn_connect_all.setStyleSheet(primary_button_style())
        self.btn_disconnect_all = QPushButton("全部断开")
        self.btn_disconnect_all.clicked.connect(self._on_disconnect_all)
        self.btn_disconnect_all.setStyleSheet(danger_button_style())
        batch_btn_row.addWidget(self.btn_connect_all)
        batch_btn_row.addWidget(self.btn_disconnect_all)
        batch_btn_row.addStretch()
        conn_layout.addLayout(batch_btn_row)

        layout.addWidget(conn_box)

        # ===== 日志区 =====
        log_box = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        log_layout.addWidget(self.log_view)

        log_btn_row = QHBoxLayout()
        self.btn_clear_log = QPushButton("清空日志")
        self.btn_clear_log.clicked.connect(self.log_view.clear)
        log_btn_row.addStretch()
        log_btn_row.addWidget(self.btn_clear_log)
        log_layout.addLayout(log_btn_row)
        layout.addWidget(log_box, 1)

        self._set_actions_enabled(True)

    # ---------------- 列表 ----------------
    def _refresh_conn_list(self):
        self.conn_list.blockSignals(True)
        self.conn_list.clear()
        for c in self.config_manager.get_smb_connections():
            cid = c["id"]
            st = self.conn_manager.get_status(cid)
            enabled = c.get("enabled", True)
            text = (f"{c.get('name', '')}  [{STATUS_TEXT.get(st, st)}]  "
                    f"{c.get('server_path', '')} -> {c.get('drive_letter', '')}:")
            item = QListWidgetItem(text)
            item.setForeground(QColor(
                STATUS_COLOR.get(st, COLOR_GRAY_SOLID) if enabled else COLOR_GRAY_SOLID
            ))
            if not enabled:
                f = item.font()
                f.setItalic(True)
                item.setFont(f)
            item.setData(Qt.UserRole, cid)
            self.conn_list.addItem(item)
        if self.current_conn_id:
            for i in range(self.conn_list.count()):
                if self.conn_list.item(i).data(Qt.UserRole) == self.current_conn_id:
                    self.conn_list.setCurrentRow(i)
                    break
        self.conn_list.blockSignals(False)

    def _on_conn_selected(self, current, previous):
        if current is None:
            return
        self.current_conn_id = current.data(Qt.UserRole)
        self._load_conn_to_form(self.current_conn_id)

    def _load_conn_to_form(self, conn_id):
        c = self.config_manager.get_smb_connection(conn_id)
        if not c:
            return
        self.input_name.setText(c.get("name", ""))
        self.input_server.setText(c.get("server_path", ""))
        self.input_drive.setText(c.get("drive_letter", "Z"))
        self.input_username.setText(c.get("username", ""))
        self.input_password.setText(c.get("password", ""))
        self.chk_enabled.setChecked(c.get("enabled", True))
        self.chk_auto_reconnect.setChecked(c.get("auto_reconnect", True))

    def _collect_conn_form(self):
        return {
            "name": self.input_name.text().strip() or "未命名连接",
            "server_path": self.input_server.text().strip(),
            "drive_letter": self.input_drive.text().strip().rstrip(":").upper(),
            "username": self.input_username.text().strip(),
            "password": self.input_password.text(),
            "enabled": self.chk_enabled.isChecked(),
            "auto_reconnect": self.chk_auto_reconnect.isChecked(),
        }

    # ---------------- 条目操作 ----------------
    def _on_add_conn(self):
        c = create_smb_connection_template()
        self.config_manager.add_smb_connection(c)
        self.current_conn_id = c["id"]
        self._refresh_conn_list()
        for i in range(self.conn_list.count()):
            if self.conn_list.item(i).data(Qt.UserRole) == c["id"]:
                self.conn_list.setCurrentRow(i)
                break

    def _on_delete_conn(self):
        if not self.current_conn_id:
            return
        c = self.config_manager.get_smb_connection(self.current_conn_id) or {}
        if self.conn_manager.get_status(self.current_conn_id) == STATUS_CONNECTED:
            answer = QMessageBox.question(
                self, "连接仍处于已连接状态",
                f"{c.get('server_path', '')} → {c.get('drive_letter', '')}: 当前已连接。\n"
                "建议先「断开」再删除配置；直接删除配置不会断开已映射的盘符。\n\n"
                "仍要删除吗？",
                QMessageBox.Yes | QMessageBox.No
            )
            if answer != QMessageBox.Yes:
                return
        elif QMessageBox.question(
                self, "确认删除",
                f"确定删除连接配置「{c.get('name', '')}」吗？此操作不可撤销。",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.config_manager.delete_smb_connection(self.current_conn_id)
        self.current_conn_id = None
        self._refresh_conn_list()
        if self.conn_list.count() > 0:
            self.conn_list.setCurrentRow(0)

    def _on_save_conn(self):
        if not self.current_conn_id:
            QMessageBox.information(self, "提示", "请先选择或添加一个连接")
            return
        c = self._collect_conn_form()
        if not c["server_path"].startswith("\\\\"):
            QMessageBox.warning(self, "错误", "服务器路径不能为空，且须以 \\\\ 开头（如 \\\\192.168.82.1\\ProjectWoking）")
            return
        drive = c["drive_letter"]
        if len(drive) != 1 or not drive.isalpha() or not drive.isascii():
            QMessageBox.warning(self, "错误", "盘符须为单个字母（A-Z），映射后为 <盘符>: 盘")
            return
        # 盘符冲突检查（排除自己）
        for other in self.config_manager.get_smb_connections():
            if other.get("id") != self.current_conn_id \
                    and other.get("enabled", True) \
                    and other.get("drive_letter", "").upper() == drive:
                QMessageBox.warning(
                    self, "错误",
                    f"盘符 {drive}: 已被连接「{other.get('name', '')}」使用，请换一个盘符"
                )
                return
        self.config_manager.update_smb_connection(self.current_conn_id, c)
        self._refresh_conn_list()
        QMessageBox.information(self, "成功", "连接条目已保存")

    # ---------------- 动作 ----------------
    def _on_connect(self):
        if not self.current_conn_id:
            return
        updates = self._collect_conn_form()
        if not updates["server_path"].startswith("\\\\"):
            QMessageBox.warning(self, "错误", "服务器路径须以 \\\\ 开头")
            return
        self.config_manager.update_smb_connection(self.current_conn_id, updates)
        self._refresh_conn_list()
        self._set_actions_enabled(False)
        self.conn_manager.connect_share(self.current_conn_id)

    def _on_disconnect(self):
        if not self.current_conn_id:
            return
        c = self.config_manager.get_smb_connection(self.current_conn_id) or {}
        if QMessageBox.question(
            self, "确认断开",
            f"确定断开 {c.get('server_path', '')} → {c.get('drive_letter', '')}: 吗？\n\n"
            "安全守门：盘符上的远端路径与配置不一致时会拒绝执行（防误断别人的连接）。",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.conn_manager.disconnect_share(self.current_conn_id)

    def _on_connect_all(self):
        cfgs = [c for c in self.conn_manager.get_conn_cfgs() if c.get("enabled", True)]
        if not cfgs:
            QMessageBox.information(self, "提示", "没有启用的连接")
            return
        if QMessageBox.question(
            self, "确认全部连接",
            f"依次连接 {len(cfgs)} 条启用的连接吗？（服务器不可达时每条最多等待约 60 秒）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        for c in cfgs:
            self.conn_manager.connect_share(c["id"])

    def _on_disconnect_all(self):
        cfgs = [c for c in self.conn_manager.get_conn_cfgs() if c.get("enabled", True)]
        if not cfgs:
            QMessageBox.information(self, "提示", "没有启用的连接")
            return
        if QMessageBox.question(
            self, "确认全部断开",
            f"依次断开 {len(cfgs)} 条启用的连接吗？\n"
            "每条都经过安全守门（远端路径与配置一致才断开）。",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        for c in cfgs:
            self.conn_manager.disconnect_share(c["id"])

    def _set_actions_enabled(self, enabled):
        for b in (self.btn_connect, self.btn_disconnect, self.btn_connect_all,
                  self.btn_disconnect_all, self.btn_add, self.btn_del, self.btn_save):
            b.setEnabled(enabled)

    # ---------------- 信号回调 ----------------
    def _on_status_changed(self, conn_id, status):
        self._refresh_conn_list()

    def _on_log(self, message):
        self.log_view.append(message)

    def _on_op_done(self, conn_id, action, ok, message):
        if ok:
            self.log_view.append(f"[完成] {message}")
            QMessageBox.information(self, "成功", message or "操作成功")
        else:
            self.log_view.append(f"[失败] {message}")
            QMessageBox.warning(self, "失败", message or "操作失败")
        self._set_actions_enabled(True)
