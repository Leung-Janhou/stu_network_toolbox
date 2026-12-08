# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务标签页 UI：启动/关闭宿主机 SMB 服务（供 VMware 虚拟机通过网络挂载）

页面结构：
- 顶部：实时状态区（服务 / 445 端口 / 共享 / 防火墙规则），由 manager 的 QTimer 周期刷新
- 中部：服务配置表单（共享名 / 共享路径 / 允许子网 / 防火墙规则名），持久化到全局配置
- 底部：运行日志（Consolas 只读）
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QPushButton, QGroupBox, QTextEdit, QMessageBox,
)

from smb_service.worker import (
    STATUS_RUNNING, STATUS_STOPPED, STATUS_UNKNOWN,
)
from theme import (
    primary_button_style, success_button_style, danger_button_style,
    COLOR_GRAY_SOLID, COLOR_GREEN_SOLID, COLOR_CORAL_SOLID,
)


class SmbTab(QWidget):
    """SMB 服务标签页（单服务，无列表）

    信号:
        log_message(str): 透传 manager 日志（供主窗口联动日志使用）
    """

    log_message = Signal(str)

    def __init__(self, config_manager, smb_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.smb_manager = smb_manager

        self._build_ui()
        self._load_config_to_form()

        # 连接 manager 信号
        self.smb_manager.status_ready.connect(self._on_status_ready)
        self.smb_manager.log_message.connect(self._on_log)
        self.smb_manager.log_message.connect(self.log_message.emit)
        self.smb_manager.op_done.connect(self._on_op_done)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # ===== 状态区 =====
        status_box = QGroupBox("实时状态（每 5 秒自动刷新）")
        status_layout = QFormLayout(status_box)
        status_layout.setLabelAlignment(Qt.AlignRight)

        self.lbl_service = QLabel("检测中…")
        self.lbl_port = QLabel("检测中…")
        self.lbl_share = QLabel("检测中…")
        self.lbl_fw = QLabel("检测中…")
        status_layout.addRow("SMB 服务 (LanmanServer):", self.lbl_service)
        status_layout.addRow("445 端口:", self.lbl_port)
        status_layout.addRow("共享:", self.lbl_share)
        status_layout.addRow("防火墙规则:", self.lbl_fw)
        layout.addWidget(status_box)

        # ===== 配置区 =====
        config_box = QGroupBox("服务配置（保存后生效于下次启动操作）")
        form = QFormLayout(config_box)
        form.setLabelAlignment(Qt.AlignRight)

        self.input_share_name = QLineEdit()
        self.input_share_name.setPlaceholderText("共享名（如 ProjectWoking，仅字母数字）")
        form.addRow("共享名:", self.input_share_name)

        self.input_share_path = QLineEdit()
        self.input_share_path.setPlaceholderText("要共享的本地目录，如 F:\\")
        form.addRow("共享路径:", self.input_share_path)

        self.input_subnet = QLineEdit()
        self.input_subnet.setPlaceholderText("仅允许该网段访问 445 端口，如 192.168.82.0/24")
        form.addRow("允许子网:", self.input_subnet)

        self.input_fw_rule = QLineEdit()
        self.input_fw_rule.setPlaceholderText("防火墙规则名（仅字母数字与连字符）")
        form.addRow("防火墙规则名:", self.input_fw_rule)

        self.input_smb_user = QLineEdit()
        self.input_smb_user.setPlaceholderText("SMB 专用本地账号（启动共享时自动创建，推荐）")
        self.input_smb_user.setToolTip(
            "微软账号的 PIN 对 SMB 认证无效，微软账号密码也不一定可用。\n"
            "配置专用账号后，「启动 SMB 服务」会自动创建/更新此本地账号，\n"
            "并只授权该账号访问共享——凭据固定，与登录方式解耦。\n"
            "虚拟机挂载时用户名/密码就填这里设定的一对。留空则退回 Everyone 授权。"
        )
        form.addRow("SMB 专用账号:", self.input_smb_user)

        self.input_smb_pass = QLineEdit()
        self.input_smb_pass.setEchoMode(QLineEdit.Password)
        self.input_smb_pass.setPlaceholderText("专用账号密码（≥8 位，含字母和数字；启动时自动设定）")
        form.addRow("专用账号密码:", self.input_smb_pass)

        layout.addWidget(config_box)

        # 配置保存 + 动作按钮
        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("保存配置")
        self.btn_save.clicked.connect(self._on_save_config)
        self.btn_save.setStyleSheet(success_button_style())
        btn_row.addWidget(self.btn_save)
        btn_row.addStretch()

        self.btn_stop = QPushButton("■ 关闭 SMB 服务（删共享）")
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_stop.setStyleSheet(danger_button_style())
        btn_row.addWidget(self.btn_stop)

        self.btn_start = QPushButton("▶ 启动 SMB 服务（建共享）")
        self.btn_start.clicked.connect(self._on_start)
        self.btn_start.setStyleSheet(primary_button_style())
        btn_row.addWidget(self.btn_start)

        layout.addLayout(btn_row)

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

    # ---------------- 配置加载/保存 ----------------
    def _load_config_to_form(self):
        cfg = self.smb_manager.get_cfg()
        self.input_share_name.setText(cfg.get("share_name", ""))
        self.input_share_path.setText(cfg.get("share_path", ""))
        self.input_subnet.setText(cfg.get("fw_subnet", ""))
        self.input_fw_rule.setText(cfg.get("fw_rule", ""))
        self.input_smb_user.setText(cfg.get("smb_user", ""))
        self.input_smb_pass.setText(cfg.get("smb_pass", ""))

    def _collect_form_config(self):
        return {
            "share_name": self.input_share_name.text().strip(),
            "share_path": self.input_share_path.text().strip(),
            "fw_subnet": self.input_subnet.text().strip(),
            "fw_rule": self.input_fw_rule.text().strip(),
            "smb_user": self.input_smb_user.text().strip(),
            "smb_pass": self.input_smb_pass.text(),
        }

    def _on_save_config(self):
        cfg = self._collect_form_config()
        # 简单校验
        if not cfg["share_name"] or not cfg["share_name"].isascii() \
                or any(ch in cfg["share_name"] for ch in " \\/:"):
            QMessageBox.warning(self, "错误", "共享名不能为空，且只能包含字母、数字、连字符、下划线、点")
            return
        if not cfg["share_path"] or "\\" not in cfg["share_path"]:
            QMessageBox.warning(self, "错误", "共享路径不能为空，且须为本地目录（如 F:\\）")
            return
        if not cfg["fw_subnet"] or "/" not in cfg["fw_subnet"]:
            QMessageBox.warning(self, "错误", "允许子网不能为空，格式如 192.168.82.0/24")
            return
        if not cfg["fw_rule"] or not cfg["fw_rule"].isascii() \
                or any(ch in cfg["fw_rule"] for ch in " /\\"):
            QMessageBox.warning(self, "错误", "防火墙规则名不能为空，且只能包含字母、数字、连字符、下划线、点")
            return
        if cfg["smb_user"]:
            if not cfg["smb_user"].isascii() or any(ch in cfg["smb_user"] for ch in " /\\:'\""):
                QMessageBox.warning(self, "错误", "专用账号名只能包含字母、数字、连字符、下划线、点")
                return
        if cfg["smb_pass"]:
            if "'" in cfg["smb_pass"] or "\\" in cfg["smb_pass"]:
                QMessageBox.warning(self, "错误", "专用账号密码不能包含单引号或反斜杠")
                return
            if len(cfg["smb_pass"]) < 8 or not any(c.isalpha() for c in cfg["smb_pass"]) \
                    or not any(c.isdigit() for c in cfg["smb_pass"]):
                QMessageBox.warning(self, "错误", "专用账号密码至少 8 位，且需同时包含字母和数字")
                return
        # 逐键写入全局配置
        self.config_manager.set_global("smb_share_name", cfg["share_name"])
        self.config_manager.set_global("smb_share_path", cfg["share_path"])
        self.config_manager.set_global("smb_fw_subnet", cfg["fw_subnet"])
        self.config_manager.set_global("smb_fw_rule", cfg["fw_rule"])
        self.config_manager.set_global("smb_user", cfg["smb_user"])
        self.config_manager.set_global("smb_pass", cfg["smb_pass"])
        self.smb_manager.refresh_status()
        QMessageBox.information(self, "成功", "SMB 服务配置已保存")

    # ---------------- 动作 ----------------
    def _on_start(self):
        cfg = self._collect_form_config()
        if cfg["smb_user"]:
            grant_desc = f"创建/更新专用账号 {cfg['smb_user']} 并只授权该账号访问共享"
        else:
            grant_desc = "以 Everyone 授权共享（未配置专用账号）"
        if QMessageBox.question(
            self, "确认启动",
            f"将以管理员权限执行以下操作：\n"
            f"· 启动服务 LanmanServer 并设为自启\n"
            f"· 创建防火墙规则（仅允许 {cfg['fw_subnet']} 访问 445）\n"
            f"· 共享 {cfg['share_path']} 为 \\\\localhost\\{cfg['share_name']}\n"
            f"· {grant_desc}\n\n"
            f"继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._save_silent(cfg)
        self._set_actions_enabled(False)
        self.smb_manager.apply_start()

    def _on_stop(self):
        cfg = self._collect_form_config()
        if QMessageBox.question(
            self, "确认关闭",
            f"将以管理员权限执行以下操作：\n"
            f"· 删除共享 {cfg['share_name']}\n"
            f"· 停止 SMB 服务（445 端口随之关闭）\n\n"
            f"虚拟机将无法继续访问共享目录，继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_stop()

    def _save_silent(self, cfg):
        self.config_manager.set_global("smb_share_name", cfg["share_name"])
        self.config_manager.set_global("smb_share_path", cfg["share_path"])
        self.config_manager.set_global("smb_fw_subnet", cfg["fw_subnet"])
        self.config_manager.set_global("smb_fw_rule", cfg["fw_rule"])
        self.config_manager.set_global("smb_user", cfg["smb_user"])
        self.config_manager.set_global("smb_pass", cfg["smb_pass"])

    def _set_actions_enabled(self, enabled):
        self.btn_start.setEnabled(enabled)
        self.btn_stop.setEnabled(enabled)

    # ---------------- 信号回调 ----------------
    def _on_status_ready(self, st):
        service = st.get("service", STATUS_UNKNOWN)
        if service == STATUS_RUNNING:
            self.lbl_service.setText("● 运行中")
            self.lbl_service.setStyleSheet(f"color: {COLOR_GREEN_SOLID}; font-weight: bold;")
        elif service == STATUS_STOPPED:
            self.lbl_service.setText("● 已停止")
            self.lbl_service.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")
        else:
            self.lbl_service.setText("● 未知")
            self.lbl_service.setStyleSheet(f"color: {COLOR_CORAL_SOLID};")

        if st.get("port445"):
            self.lbl_port.setText("● 已开放（仅限允许子网）")
            self.lbl_port.setStyleSheet(f"color: {COLOR_GREEN_SOLID}; font-weight: bold;")
        else:
            self.lbl_port.setText("● 未开放")
            self.lbl_port.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")

        share_name = st.get("share_name", "")
        if st.get("share_present"):
            resource = (st.get("shares", {}) or {}).get(share_name, "")
            self.lbl_share.setText(f"● 已创建: \\\\localhost\\{share_name} → {resource}")
            self.lbl_share.setStyleSheet(f"color: {COLOR_GREEN_SOLID}; font-weight: bold;")
        else:
            self.lbl_share.setText(f"● 未创建（{share_name}）")
            self.lbl_share.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")

        if st.get("fw_rule"):
            self.lbl_fw.setText("● 已配置")
            self.lbl_fw.setStyleSheet(f"color: {COLOR_GREEN_SOLID};")
        else:
            self.lbl_fw.setText("● 未配置")
            self.lbl_fw.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")

        # 动作完成（状态复核已出结果）→ 恢复按钮
        if not (self.smb_manager._action_worker and self.smb_manager._action_worker.isRunning()):
            self._set_actions_enabled(True)

    def _on_log(self, message):
        self.log_view.append(message)

    def _on_op_done(self, action, ok, message):
        if ok:
            self.log_view.append(f"[完成] {message}")
            QMessageBox.information(self, "成功", message or "操作成功")
        else:
            self.log_view.append(f"[失败] {message}")
            QMessageBox.warning(self, "失败", message or "操作失败")
        self._set_actions_enabled(True)
