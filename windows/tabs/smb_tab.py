# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务标签页 UI（四象限版）：防火墙规则实体 + 多共享管理

页面结构：
- 实时状态区（服务 / 445 / 防火墙规则 / 共享状态），manager 5 秒轮询，常驻
- 全局专用账号（一份账号服务所有共享）
- 服务级动作（▶ 启动全部 / ■ 关闭服务）
- QTabWidget：
  · 「规则与共享」= 四象限：
      上左 防火墙规则列表（新增/删除/设为全局/启用/禁用）
      上右 规则配置（规则名 / 允许子网 / 备注）
      下左 共享列表（新增/删除）
      下右 共享配置（共享名 / 路径 / 备注 / 防火墙规则引用(置空=全局) / 启用）
  · 「运行日志」
语义：
- 恰有一条规则条目标记 is_global（互斥）；共享的规则引用置空 → 全局规则
- 删除规则条目双重校验：系统存在 → 警告先禁用；被启用共享引用 → 警告先改引用
- 删除共享条目：系统存在 → 警告先停用；均不提供强制删除键
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QGroupBox, QTextEdit, QMessageBox,
    QListWidget, QListWidgetItem, QCheckBox, QComboBox, QTabWidget,
)

from config import create_smb_share_template, create_smb_rule_template, \
    create_smb_account_template
from smb_service.worker import (
    STATUS_RUNNING, STATUS_STOPPED, STATUS_UNKNOWN,
    resolve_share_rule, validate_rule_plan, normalize_share_name,
)
from theme import (
    primary_button_style, success_button_style, danger_button_style,
    COLOR_GRAY_SOLID, COLOR_GREEN_SOLID, COLOR_CORAL_SOLID,
)

SHARE_NAME_FORBID = " \\/:"


class SmbTab(QWidget):
    """SMB 服务标签页（规则实体 + 多共享）

    信号:
        log_message(str): 透传 manager 日志
    """

    log_message = Signal(str)

    def __init__(self, config_manager, smb_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.smb_manager = smb_manager
        self.current_rule_id = None
        self.current_share_id = None
        self.current_acct_id = None

        self._build_ui()
        self._refresh_rule_list()
        self._refresh_share_list()
        self._refresh_acct_combo()
        self._refresh_share_account_combo()

        self.smb_manager.status_ready.connect(self._on_status_ready)
        self.smb_manager.log_message.connect(self._on_log)
        self.smb_manager.log_message.connect(self.log_message.emit)
        self.smb_manager.op_done.connect(self._on_op_done)

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # ===== 顶部并列（1:1）：实时状态（含服务级动作） ∥ 专用账号 =====
        top_row = QHBoxLayout()

        # 左：实时状态区（常驻；内部两列——左状态右按钮）
        status_box = QGroupBox("实时状态（每 5 秒自动刷新）")
        status_h = QHBoxLayout(status_box)
        status_form = QFormLayout()
        status_form.setLabelAlignment(Qt.AlignRight)

        self.lbl_service = QLabel("检测中…")
        self.lbl_port = QLabel("检测中…")
        self.lbl_fw = QLabel("检测中…")
        self.lbl_shares = QLabel("检测中…")
        status_form.addRow("SMB 服务 (LanmanServer):", self.lbl_service)
        status_form.addRow("445 端口:", self.lbl_port)
        status_form.addRow("防火墙规则:", self.lbl_fw)
        status_form.addRow("共享状态:", self.lbl_shares)
        status_h.addLayout(status_form, 1)

        # 右：服务级动作按钮列（启动=加载共享配置及其规则；关闭=停用全部共享）
        smb_btn_col = QVBoxLayout()
        self.btn_stop = QPushButton("■ 关闭 SMB 服务")
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_stop.setStyleSheet(danger_button_style())
        smb_btn_col.addWidget(self.btn_stop)
        self.btn_start = QPushButton("▶ 启动 SMB 服务")
        self.btn_start.clicked.connect(self._on_start)
        self.btn_start.setStyleSheet(primary_button_style())
        smb_btn_col.addWidget(self.btn_start)
        smb_btn_col.addStretch()
        status_h.addLayout(smb_btn_col)
        top_row.addWidget(status_box, 1)

        # 右：专用账号管理（三行两列：左=账号列表/账号名/密码，右=新建/保存/删除）
        account_box = QGroupBox("专用账号（共享未指定账号时以 Everyone 授权；可建多个）")
        acct_grid = QGridLayout(account_box)
        acct_grid.setContentsMargins(8, 4, 8, 4)
        acct_grid.addWidget(QLabel("账号列表:"), 0, 0)
        self.combo_acct = QComboBox()
        self.combo_acct.addItem("（尚未创建专属账号）", "")
        self.combo_acct.currentIndexChanged.connect(self._on_acct_entry_selected)
        acct_grid.addWidget(self.combo_acct, 0, 1)
        acct_grid.addWidget(QLabel("账号名:"), 1, 0)
        self.input_acct_user = QLineEdit()
        self.input_acct_user.setPlaceholderText("账号名（仅字母数字-_.，全列表唯一）")
        acct_grid.addWidget(self.input_acct_user, 1, 1)
        acct_grid.addWidget(QLabel("密码:"), 2, 0)
        self.input_acct_pass = QLineEdit()
        self.input_acct_pass.setEchoMode(QLineEdit.Password)
        self.input_acct_pass.setPlaceholderText("密码（≥8 位，含字母和数字）")
        acct_grid.addWidget(self.input_acct_pass, 2, 1)

        btn_col = QVBoxLayout()
        self.btn_acct_add = QPushButton("+ 新建账号")
        self.btn_acct_add.clicked.connect(self._on_add_account_entry)
        self.btn_acct_save = QPushButton("💾 保存账号")
        self.btn_acct_save.clicked.connect(self._on_save_account_entry)
        self.btn_acct_save.setStyleSheet(success_button_style())
        self.btn_acct_del = QPushButton("- 删除账号")
        self.btn_acct_del.clicked.connect(self._on_delete_account_entry)
        self.btn_acct_del.setStyleSheet(danger_button_style())
        btn_col.addWidget(self.btn_acct_add)
        btn_col.addWidget(self.btn_acct_save)
        btn_col.addWidget(self.btn_acct_del)
        acct_grid.addLayout(btn_col, 0, 2, 3, 1)
        acct_grid.setColumnStretch(1, 1)
        top_row.addWidget(account_box, 1)
        layout.addLayout(top_row)

        # ===== 规则与共享（四象限） / 日志 =====
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        grid_tab = QWidget()
        grid = QGridLayout(grid_tab)
        grid.setSpacing(8)

        # --- 上左：防火墙规则列表 ---
        rule_list_box = QGroupBox("防火墙规则列表")
        rule_list_layout = QVBoxLayout(rule_list_box)
        self.rule_list = QListWidget()
        self.rule_list.setMaximumHeight(150)
        self.rule_list.currentItemChanged.connect(self._on_rule_selected)
        rule_list_layout.addWidget(self.rule_list)
        rule_btn_row1 = QHBoxLayout()
        self.btn_rule_add = QPushButton("+ 新增配置")
        self.btn_rule_add.clicked.connect(self._on_add_rule)
        self.btn_rule_del = QPushButton("- 删除配置")
        self.btn_rule_del.clicked.connect(self._on_delete_rule)
        self.btn_rule_del.setStyleSheet(danger_button_style())
        rule_btn_row1.addWidget(self.btn_rule_add)
        rule_btn_row1.addWidget(self.btn_rule_del)
        rule_btn_row1.addStretch()
        rule_list_layout.addLayout(rule_btn_row1)
        rule_btn_row2 = QHBoxLayout()
        self.btn_rule_set_global = QPushButton("设为全局配置")
        self.btn_rule_set_global.clicked.connect(self._on_set_global_rule)
        self.btn_rule_enable = QPushButton("启用配置")
        self.btn_rule_enable.clicked.connect(self._on_enable_rule)
        self.btn_rule_enable.setStyleSheet(primary_button_style())
        self.btn_rule_disable = QPushButton("禁用配置")
        self.btn_rule_disable.clicked.connect(self._on_disable_rule)
        self.btn_rule_disable.setStyleSheet(danger_button_style())
        rule_btn_row2.addWidget(self.btn_rule_set_global)
        rule_btn_row2.addWidget(self.btn_rule_enable)
        rule_btn_row2.addWidget(self.btn_rule_disable)
        rule_btn_row2.addStretch()
        rule_list_layout.addLayout(rule_btn_row2)
        grid.addWidget(rule_list_box, 0, 0)

        # --- 上右：规则配置 ---
        rule_form_box = QGroupBox("规则配置（规则名为第一列；恰有一条可标记为全局配置）")
        rule_form = QFormLayout(rule_form_box)
        rule_form.setLabelAlignment(Qt.AlignRight)
        self.input_rule_name = QLineEdit()
        self.input_rule_name.setPlaceholderText("防火墙规则名（仅字母数字-_.，全列表唯一）")
        rule_form.addRow("规则名:", self.input_rule_name)
        self.input_rule_subnet = QLineEdit()
        self.input_rule_subnet.setPlaceholderText("允许子网，如 192.168.82.0/24")
        rule_form.addRow("允许子网:", self.input_rule_subnet)
        self.input_rule_remark = QLineEdit()
        self.input_rule_remark.setPlaceholderText("可选，便于识别")
        rule_form.addRow("备注:", self.input_rule_remark)
        self.btn_rule_save = QPushButton("保存规则条目")
        self.btn_rule_save.clicked.connect(self._on_save_rule)
        self.btn_rule_save.setStyleSheet(success_button_style())
        rule_form.addRow("", self.btn_rule_save)
        grid.addWidget(rule_form_box, 0, 1)

        # --- 下左：共享列表 ---
        share_list_box = QGroupBox("共享列表")
        share_list_layout = QVBoxLayout(share_list_box)
        self.share_list = QListWidget()
        self.share_list.setMaximumHeight(150)
        self.share_list.currentItemChanged.connect(self._on_share_selected)
        share_list_layout.addWidget(self.share_list)
        share_btn_row1 = QHBoxLayout()
        self.btn_share_add = QPushButton("+ 新增条目")
        self.btn_share_add.clicked.connect(self._on_add_share)
        self.btn_share_del = QPushButton("- 删除条目")
        self.btn_share_del.clicked.connect(self._on_delete_share)
        self.btn_share_del.setStyleSheet(danger_button_style())
        share_btn_row1.addWidget(self.btn_share_add)
        share_btn_row1.addWidget(self.btn_share_del)
        share_btn_row1.addStretch()
        share_list_layout.addLayout(share_btn_row1)
        share_btn_row2 = QHBoxLayout()
        self.btn_share_enable = QPushButton("启用共享")
        self.btn_share_enable.clicked.connect(self._on_enable_share)
        self.btn_share_enable.setStyleSheet(primary_button_style())
        self.btn_share_disable = QPushButton("停用共享")
        self.btn_share_disable.clicked.connect(self._on_disable_share)
        self.btn_share_disable.setStyleSheet(danger_button_style())
        share_btn_row2.addWidget(self.btn_share_enable)
        share_btn_row2.addWidget(self.btn_share_disable)
        share_btn_row2.addStretch()
        share_list_layout.addLayout(share_btn_row2)
        grid.addWidget(share_list_box, 1, 0)

        # --- 下右：共享配置 ---
        share_form_box = QGroupBox("共享配置（规则引用置空时使用全局配置）")
        share_form = QFormLayout(share_form_box)
        share_form.setLabelAlignment(Qt.AlignRight)
        self.input_share_name = QLineEdit()
        self.input_share_name.setPlaceholderText("共享名（如 ProjectWoking，仅字母数字-_.）")
        share_form.addRow("共享名:", self.input_share_name)
        self.input_share_path = QLineEdit()
        self.input_share_path.setPlaceholderText("要共享的本地目录，如 F:\\data")
        share_form.addRow("共享路径:", self.input_share_path)
        self.input_share_remark = QLineEdit()
        self.input_share_remark.setPlaceholderText("可选，便于识别")
        share_form.addRow("备注:", self.input_share_remark)
        self.combo_share_rule = QComboBox()
        self.combo_share_rule.addItem("（全局配置：未选择具体规则）", "")
        share_form.addRow("防火墙规则:", self.combo_share_rule)
        self.combo_share_account = QComboBox()
        self.combo_share_account.addItem("（不指定账号：Everyone 授权）", "")
        share_form.addRow("专用账号:", self.combo_share_account)
        self.chk_share_enabled = QCheckBox("启用此共享（启动 SMB 服务时创建）")
        self.chk_share_enabled.setChecked(True)
        share_form.addRow("", self.chk_share_enabled)
        self.btn_share_save = QPushButton("保存条目")
        self.btn_share_save.clicked.connect(self._on_save_share)
        self.btn_share_save.setStyleSheet(success_button_style())
        share_form.addRow("", self.btn_share_save)
        grid.addWidget(share_form_box, 1, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 2)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        self.tabs.addTab(grid_tab, "规则与共享")

        # --- 日志（独立一块） ---
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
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
        self.tabs.addTab(log_tab, "运行日志")

        self._set_actions_enabled(True)

    # ---------------- 规则列表 ----------------
    def _refresh_rule_list(self):
        """渲染规则列表（含系统存在状态：来自 manager 5 秒轮询）"""
        fw_rules = (self.smb_manager.status or {}).get("fw_rules", {}) or {}
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        for r in self.config_manager.get_smb_rules():
            name = normalize_share_name(r.get("name"))
            is_global = r.get("is_global", False)
            exists = fw_rules.get(name)
            if exists:
                state_mark, state_color = "● 已创建", COLOR_GREEN_SOLID
            elif exists is None:
                state_mark, state_color = "○ 未轮询", COLOR_GRAY_SOLID
            else:
                state_mark, state_color = "○ 未创建", COLOR_GRAY_SOLID
            star = " ★全局" if is_global else ""
            text = f"{state_mark} {name}{star}  [{r.get('subnet', '')}]"
            if r.get("remark"):
                text += f"  {r.get('remark')}"
            item = QListWidgetItem(text)
            item.setForeground(QColor(
                COLOR_GREEN_SOLID if is_global else state_color
            ))
            item.setData(Qt.UserRole, r["id"])
            self.rule_list.addItem(item)
        if self.current_rule_id:
            for i in range(self.rule_list.count()):
                if self.rule_list.item(i).data(Qt.UserRole) == self.current_rule_id:
                    self.rule_list.setCurrentRow(i)
                    break
        self.rule_list.blockSignals(False)

    def _on_rule_selected(self, current, previous):
        if current is None:
            return
        self.current_rule_id = current.data(Qt.UserRole)
        self._load_rule_to_form(self.current_rule_id)

    def _load_rule_to_form(self, rule_id):
        r = self.config_manager.get_smb_rule(rule_id)
        if not r:
            return
        self.input_rule_name.setText(r.get("name", ""))
        self.input_rule_subnet.setText(r.get("subnet", ""))
        self.input_rule_remark.setText(r.get("remark", ""))

    def _refresh_share_rule_combo(self):
        """共享配置的规则下拉：置空(全局) + 各规则条目名"""
        self.combo_share_rule.blockSignals(True)
        self.combo_share_rule.clear()
        global_rule = self.smb_manager.get_global_rule()
        global_desc = f"全局配置：{normalize_share_name(global_rule.get('name'))}（@ {global_rule.get('subnet', '')}）" \
            if global_rule else "全局配置：（尚未设置——请先在规则列表标记一条）"
        self.combo_share_rule.addItem(global_desc, "")
        for r in self.config_manager.get_smb_rules():
            self.combo_share_rule.addItem(
                f"{normalize_share_name(r.get('name'))}（@ {r.get('subnet', '')}）",
                normalize_share_name(r.get("name")),
            )
        self.combo_share_rule.blockSignals(False)

    # ---------------- 共享列表 ----------------
    def _refresh_share_list(self):
        self.share_list.blockSignals(True)
        self.share_list.clear()
        for s in self.config_manager.get_smb_shares():
            enabled = s.get("enabled", True)
            mark = "●" if enabled else "○"
            text = f"{mark} {s.get('name', '')}  →  {s.get('path', '')}"
            if s.get("fw_rule"):
                text += f"  [规则: {s.get('fw_rule')}]"
            else:
                text += "  [规则: 全局]"
            item = QListWidgetItem(text)
            item.setForeground(QColor(COLOR_GREEN_SOLID if enabled else COLOR_GRAY_SOLID))
            if not enabled:
                f = item.font()
                f.setItalic(True)
                item.setFont(f)
            item.setData(Qt.UserRole, s["id"])
            self.share_list.addItem(item)
        if self.current_share_id:
            for i in range(self.share_list.count()):
                if self.share_list.item(i).data(Qt.UserRole) == self.current_share_id:
                    self.share_list.setCurrentRow(i)
                    break
        self.share_list.blockSignals(False)

    def _on_share_selected(self, current, previous):
        if current is None:
            return
        self.current_share_id = current.data(Qt.UserRole)
        self._load_share_to_form(self.current_share_id)

    def _load_share_to_form(self, share_id):
        s = self.config_manager.get_smb_share(share_id)
        if not s:
            return
        self._refresh_share_rule_combo()
        self._refresh_share_account_combo()
        self.input_share_name.setText(s.get("name", ""))
        self.input_share_path.setText(s.get("path", ""))
        self.input_share_remark.setText(s.get("remark", ""))
        idx = self.combo_share_rule.findData(s.get("fw_rule", "") or "")
        self.combo_share_rule.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.combo_share_account.findData(s.get("account", "") or "")
        self.combo_share_account.setCurrentIndex(idx if idx >= 0 else 0)
        self.chk_share_enabled.setChecked(s.get("enabled", True))

    def _collect_share_form(self):
        return {
            "name": self.input_share_name.text().strip(),
            "path": self.input_share_path.text().strip(),
            "remark": self.input_share_remark.text().strip(),
            "fw_rule": self.combo_share_rule.currentData() or "",
            "account": self.combo_share_account.currentData() or "",
            "enabled": self.chk_share_enabled.isChecked(),
        }

    # ---------------- 专属账号管理（可建多个） ----------------
    def _load_acct_fields(self, account):
        """把账号条目同步到账号名/密码输入框"""
        self.input_acct_user.setText(account.get("username", "") if account else "")
        self.input_acct_pass.setText(account.get("password", "") if account else "")

    def _refresh_acct_combo(self):
        """重建账号下拉，保证选中态确定性（无有效选中 → 选中第一条并同步输入框）

        修复：此前下拉只是「显示」第一条但从未发出选中信号，current_acct_id
        一直为 None，导致删除/保存误报「请先选择账号」。
        """
        self.combo_acct.blockSignals(True)
        self.combo_acct.clear()
        accts = self.config_manager.get_smb_accounts()
        if not accts:
            self.combo_acct.addItem("（尚未创建专属账号）", "")
        else:
            for a in accts:
                self.combo_acct.addItem(a.get("username", ""), a["id"])
        ids = [self.combo_acct.itemData(i) for i in range(self.combo_acct.count())]
        if self.current_acct_id in ids:
            self.combo_acct.setCurrentIndex(ids.index(self.current_acct_id))
        elif accts:
            self.current_acct_id = accts[0]["id"]
            self.combo_acct.setCurrentIndex(0)
            self._load_acct_fields(accts[0])
        else:
            self.current_acct_id = None
            self._load_acct_fields(None)
        self.combo_acct.blockSignals(False)
        self._refresh_share_account_combo()

    def _refresh_share_account_combo(self):
        cur = self.combo_share_account.currentData() or ""
        self.combo_share_account.blockSignals(True)
        self.combo_share_account.clear()
        global_user = self.smb_manager.get_service_cfg()["smb_user"]
        self.combo_share_account.addItem("（不指定账号：Everyone 授权）", "")
        for a in self.config_manager.get_smb_accounts():
            desc = a.get("username", "")
            if a.get("remark"):
                desc += f"（{a.get('remark')}）"
            self.combo_share_account.addItem(desc, a.get("username", ""))
        if cur:
            idx = self.combo_share_account.findData(cur)
            self.combo_share_account.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_share_account.blockSignals(False)

    def _on_acct_entry_selected(self, index):
        aid = self.combo_acct.itemData(index) if index >= 0 else None
        self.current_acct_id = aid or None
        a = self.config_manager.get_smb_account(self.current_acct_id) \
            if self.current_acct_id else None
        self.input_acct_user.setText(a.get("username", "") if a else "")
        self.input_acct_pass.setText(a.get("password", "") if a else "")

    def _validate_acct_fields(self, username, password, exclude_self=False):
        if not username or not username.isascii() \
                or any(ch in username for ch in " /\\:'\""):
            QMessageBox.warning(self, "错误", "账号名不能为空，且只能包含字母、数字、连字符、下划线、点")
            return False
        for a in self.config_manager.get_smb_accounts():
            if exclude_self and a.get("id") == self.current_acct_id:
                continue
            if a.get("username", "").strip().lower() == username.lower():
                QMessageBox.warning(self, "错误", f"账号名 {username} 已存在")
                return False
        if password and ("'" in password or "\\" in password):
            QMessageBox.warning(self, "错误", "密码不能包含单引号或反斜杠")
            return False
        if len(password) < 8 or not any(c.isalpha() for c in password) \
                or not any(c.isdigit() for c in password):
            QMessageBox.warning(self, "错误", "密码至少 8 位，且需同时包含字母和数字")
            return False
        return True

    def _on_add_account_entry(self):
        username = self.input_acct_user.text().strip()
        password = self.input_acct_pass.text()
        if not self._validate_acct_fields(username, password):
            return
        a = create_smb_account_template()
        a.update({"username": username, "password": password})
        self.config_manager.add_smb_account(a)
        self.current_acct_id = a["id"]
        self._refresh_acct_combo()
        QMessageBox.information(self, "成功",
                                f"专属账号 {username} 已创建（启动共享时自动在系统中创建）")

    def _on_delete_account_entry(self):
        """删除专属账号：被启用共享引用 → 拦截"""
        if not self.current_acct_id:
            QMessageBox.information(self, "提示", "请先在专属账号下拉中选择一个账号")
            return
        a = self.config_manager.get_smb_account(self.current_acct_id) or {}
        uname = a.get("username", "")
        blockers = [
            normalize_share_name(s.get("name"))
            for s in self.smb_manager.get_enabled_share_cfgs()
            if (s.get("account", "") or "").strip().lower() == uname.lower()
        ]
        if blockers:
            QMessageBox.warning(
                self, "无法删除",
                f"专属账号 {uname} 仍被启用中的共享引用：{'、'.join(blockers)}\n"
                "请先在共享配置中改用全局账号或其他专属账号。"
            )
            return
        if QMessageBox.question(self, "确认删除",
                                f"确定删除专属账号「{uname}」吗？此操作不可撤销。",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.config_manager.delete_smb_account(self.current_acct_id)
        self.current_acct_id = None
        self.input_acct_user.clear()
        self.input_acct_pass.clear()
        self._refresh_acct_combo()

    def _on_save_account_entry(self):
        if not self.current_acct_id:
            QMessageBox.information(self, "提示", "请先选择一个专属账号（或先「新增账号」）")
            return
        username = self.input_acct_user.text().strip()
        password = self.input_acct_pass.text()
        if not self._validate_acct_fields(username, password, exclude_self=True):
            return
        self.config_manager.update_smb_account(self.current_acct_id,
                                               {"username": username, "password": password})
        self._refresh_acct_combo()
        self._refresh_share_list()
        QMessageBox.information(self, "成功", f"专属账号 {username} 已保存")

    # ---------------- 规则条目操作 ----------------
    def _on_add_rule(self):
        r = create_smb_rule_template()
        self.config_manager.add_smb_rule(r)
        self.current_rule_id = r["id"]
        self._refresh_rule_list()
        self._refresh_share_rule_combo()
        for i in range(self.rule_list.count()):
            if self.rule_list.item(i).data(Qt.UserRole) == r["id"]:
                self.rule_list.setCurrentRow(i)
                break

    def _on_delete_rule(self):
        """删除规则条目：双重校验（系统存在性 + 被启用共享引用），无强制删除"""
        if not self.current_rule_id:
            return
        r = self.config_manager.get_smb_rule(self.current_rule_id) or {}
        name = normalize_share_name(r.get("name"))
        # 校验①：系统中仍存在该规则 → 必须先禁用
        if self.smb_manager.rule_exists_in_system(self.current_rule_id):
            QMessageBox.warning(
                self, "无法删除",
                f"防火墙规则 {name} 仍存在于系统中。\n\n"
                "请先在列表中「禁用配置」（从系统删除该规则）后再删除条目。"
            )
            return
        # 校验②：被启用中的共享引用（显式或全局置空）→ 必须先改引用
        blockers = []
        for s in self.smb_manager.get_enabled_share_cfgs():
            ref = resolve_share_rule(s, [r])
            if ref:
                mode = "（显式引用）" if (s.get("fw_rule", "") or "").strip() \
                    else "（置空引用全局）"
                blockers.append(f"{normalize_share_name(s.get('name'))}{mode}")
        if blockers:
            QMessageBox.warning(
                self, "无法删除",
                f"防火墙规则 {name} 仍被启用中的共享引用：\n"
                + "\n".join(f"· {b}" for b in blockers)
                + "\n\n请先修改对应共享的规则引用或停用共享。"
            )
            return
        if QMessageBox.question(
                self, "确认删除",
                f"确定删除规则条目「{name}」吗？此操作不可撤销。",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        was_global = r.get("is_global", False)
        self.config_manager.delete_smb_rule(self.current_rule_id)
        if was_global:
            self._refresh_share_rule_combo()
        self.current_rule_id = None
        self._refresh_rule_list()
        if self.rule_list.count() > 0:
            self.rule_list.setCurrentRow(0)

    def _on_save_rule(self):
        """保存规则条目：新建或更新；全局标记互斥在这里保证"""
        if not self.current_rule_id:
            QMessageBox.information(self, "提示", "请先「新增配置」或选择一条规则")
            return
        rule = {
            "id": self.current_rule_id,
            "name": self.input_rule_name.text().strip(),
            "subnet": self.input_rule_subnet.text().strip(),
            "remark": self.input_rule_remark.text().strip(),
            "is_global": False,  # 先按非全局校验当前内容
        }
        # 保留原条目的 is_global 标记（全局切换走「设为全局配置」按钮）
        old = self.config_manager.get_smb_rule(self.current_rule_id) or {}
        rule["is_global"] = old.get("is_global", False)
        ok, errors = validate_rule_plan(rule, self.config_manager.get_smb_rules())
        if not ok:
            QMessageBox.warning(self, "校验未通过", "\n".join(f"· {e}" for e in errors))
            return
        self.config_manager.update_smb_rule(self.current_rule_id, {
            "name": rule["name"], "subnet": rule["subnet"], "remark": rule["remark"],
        })
        self._refresh_rule_list()
        self._refresh_share_rule_combo()
        QMessageBox.information(self, "成功", "规则条目已保存")

    def _on_set_global_rule(self):
        """设为全局配置（互斥；取消全局时若有置空引用共享则提示）"""
        if not self.current_rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则")
            return
        r = self.config_manager.get_smb_rule(self.current_rule_id) or {}
        if r.get("is_global", False):
            # 取消全局：检查是否有共享置空引用（将失去解析目标）
            empty_ref_shares = [
                s for s in self.smb_manager.get_enabled_share_cfgs()
                if not (s.get("fw_rule", "") or "").strip()
            ]
            if empty_ref_shares:
                names = "、".join(normalize_share_name(s.get("name"))
                                  for s in empty_ref_shares)
                QMessageBox.warning(
                    self, "无法取消全局标记",
                    f"以下启用中的共享未指定规则（引用全局配置）：{names}\n\n"
                    "请先为它们指定具体规则，或先将全局标记转移到其他规则条目。"
                )
                return
            self.config_manager.update_smb_rule(self.current_rule_id, {"is_global": False})
            self._refresh_rule_list()
            self._refresh_share_rule_combo()
            QMessageBox.information(self, "成功", "已取消全局标记（当前没有全局配置）")
            return
        # 标记为全局：互斥，自动清除其他条目的全局标记
        for other in self.config_manager.get_smb_rules():
            if other.get("id") != self.current_rule_id and other.get("is_global", False):
                self.config_manager.update_smb_rule(other["id"], {"is_global": False})
        self.config_manager.update_smb_rule(self.current_rule_id, {"is_global": True})
        self._refresh_rule_list()
        self._refresh_share_rule_combo()
        QMessageBox.information(
            self, "成功",
            f"规则 {normalize_share_name(r.get('name'))} 已设为全局配置"
            "（共享条目的规则置空时引用它）"
        )

    def _on_enable_rule(self):
        if not self.current_rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则")
            return
        r = self.config_manager.get_smb_rule(self.current_rule_id) or {}
        if QMessageBox.question(
            self, "确认启用规则",
            f"将在系统中创建/重建防火墙规则：\n"
            f"· {normalize_share_name(r.get('name'))}（放行 {r.get('subnet', '')} 访问 445）\n\n"
            f"继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_enable_rule(self.current_rule_id)

    def _on_disable_rule(self):
        if not self.current_rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则")
            return
        r = self.config_manager.get_smb_rule(self.current_rule_id) or {}
        if QMessageBox.question(
            self, "确认禁用规则",
            f"将从系统删除防火墙规则 {normalize_share_name(r.get('name'))}。\n\n"
            "若仍被启用中的共享引用，操作会被安全守门拒绝。\n"
            "继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_disable_rule(self.current_rule_id)

    # ---------------- 共享条目操作 ----------------
    def _on_add_share(self):
        s = create_smb_share_template()
        self.config_manager.add_smb_share(s)
        self.current_share_id = s["id"]
        self._refresh_share_list()
        self._refresh_share_rule_combo()
        for i in range(self.share_list.count()):
            if self.share_list.item(i).data(Qt.UserRole) == s["id"]:
                self.share_list.setCurrentRow(i)
                break

    def _on_delete_share(self):
        """删除共享条目：系统存在 → 警告先停用（无强制删除）"""
        if not self.current_share_id:
            return
        s = self.config_manager.get_smb_share(self.current_share_id) or {}
        st = self.smb_manager.status or {}
        share_states = st.get("share_states", {})
        if share_states.get(s.get("name", ""), {}).get("present"):
            QMessageBox.warning(
                self, "无法删除",
                f"共享 {s.get('name')} 仍在系统中运行。\n\n"
                "请先「停用共享」（从系统删除该共享）后再删除条目。"
            )
            return
        if QMessageBox.question(
                self, "确认删除",
                f"确定删除共享配置「{s.get('name', '')}」吗？此操作不可撤销。",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.config_manager.delete_smb_share(self.current_share_id)
        self.current_share_id = None
        self._refresh_share_list()
        self._refresh_share_rule_combo()
        if self.share_list.count() > 0:
            self.share_list.setCurrentRow(0)

    def _on_save_share(self):
        if not self.current_share_id:
            QMessageBox.information(self, "提示", "请先选择或新增一个共享条目")
            return
        s = self._collect_share_form()
        if not s["name"] or not s["name"].isascii() \
                or any(ch in s["name"] for ch in SHARE_NAME_FORBID):
            QMessageBox.warning(self, "错误", "共享名不能为空，且只能包含字母、数字、连字符、下划线、点")
            return
        if not s["path"] or "\\" not in s["path"]:
            QMessageBox.warning(self, "错误", "共享路径不能为空，且须为本地目录（如 F:\\data）")
            return
        # 同名检查（排除自己）
        for other in self.config_manager.get_smb_shares():
            if other.get("id") != self.current_share_id \
                    and other.get("name", "").strip().lower() == s["name"].lower():
                QMessageBox.warning(self, "错误", f"共享名 {s['name']} 已被其他条目使用")
                return
        # 规则引用有效性：显式规则名必须存在于规则列表
        if s["fw_rule"]:
            names = {normalize_share_name(r.get("name")).lower()
                     for r in self.config_manager.get_smb_rules()}
            if s["fw_rule"].lower() not in names:
                QMessageBox.warning(self, "错误", f"引用的规则 {s['fw_rule']} 不存在于规则列表")
                return
        # 账号引用有效性：显式账号必须存在于专属账号列表
        if s["account"]:
            unames = {a.get("username", "").strip().lower()
                      for a in self.config_manager.get_smb_accounts()}
            if s["account"].lower() not in unames:
                QMessageBox.warning(self, "错误", f"引用的专属账号 {s['account']} 不存在")
                return
        self.config_manager.update_smb_share(self.current_share_id, s)
        self._refresh_share_list()
        QMessageBox.information(self, "成功", "共享条目已保存")

    # ---------------- 动作 ----------------
    def _confirm_start_text(self):
        rules = self.smb_manager.get_rule_cfgs()
        lines = []
        for s in self.smb_manager.get_enabled_share_cfgs():
            rule = resolve_share_rule(s, rules)
            rule_desc = f"{normalize_share_name(rule.get('name'))} @ {rule.get('subnet', '')}" \
                if rule else "（未解析到规则！）"
            lines.append(
                f"· {s.get('path')} → \\\\localhost\\{s.get('name')}（规则 {rule_desc}）"
            )
        user = self.smb_manager.get_service_cfg()["smb_user"]
        grant = f"创建/更新专用账号 {user} 并只授权该账号" if user else "以 Everyone 授权（未配置专用账号）"
        return (
            "将以管理员权限执行以下操作：\n"
            "· 启动服务 LanmanServer 并设为自启\n"
            + "\n".join(lines)
            + f"\n· {grant}\n\n继续吗？（UAC 弹窗请选择“是”）"
        )

    def _on_start(self):
        if not self.smb_manager.get_enabled_share_cfgs():
            QMessageBox.warning(self, "提示", "没有启用的共享条目，请先新增并启用")
            return
        if QMessageBox.question(self, "确认启动", self._confirm_start_text(),
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_start()

    def _on_stop(self):
        """关闭 SMB 服务：停用全部共享 + 停服务（开关选择是否同时禁用规则）"""
        shares = self.smb_manager.get_enabled_share_cfgs()
        names = "、".join(normalize_share_name(s.get("name")) for s in shares) or "（无启用共享）"
        box = QMessageBox(self)
        box.setWindowTitle("确认关闭")
        box.setText(
            f"将以管理员权限执行：\n"
            f"· 停用系统中的共享：{names}\n"
            f"· 停止 SMB 服务（445 端口随之关闭）\n\n"
            f"共享与防火墙规则的配置条目全部保留（下次启动可一键重建）。\n"
            f"虚拟机将无法继续访问共享目录。（UAC 弹窗请选择“是”）"
        )
        cb = QCheckBox("同时禁用防火墙规则（从系统删除规则实例；配置保留）")
        box.setCheckBox(cb)
        btn_stop = box.addButton("关闭服务", QMessageBox.YesRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not btn_stop:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_stop(disable_rules=cb.isChecked())
    def _on_enable_share(self):
        if not self.current_share_id:
            QMessageBox.information(self, "提示", "请先选择一个共享条目")
            return
        s = self.config_manager.get_smb_share(self.current_share_id) or {}
        rules = self.smb_manager.get_rule_cfgs()
        rule = resolve_share_rule(s, rules)
        rule_desc = (
            f"{normalize_share_name(rule.get('name'))} @ {rule.get('subnet', '')}"
            if rule else "（未解析到规则，启动将被校验拦截）"
        )
        if QMessageBox.question(
            self, "确认启用共享",
            f"将以管理员权限创建共享：\n"
            f"· {s.get('path')} → \\\\localhost\\{s.get('name')}\n"
            f"· 防火墙规则 {rule_desc}（已存在则按配置重建）\n\n"
            f"继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_enable_share(self.current_share_id)

    def _on_disable_share(self):
        if not self.current_share_id:
            QMessageBox.information(self, "提示", "请先选择一个共享条目")
            return
        s = self.config_manager.get_smb_share(self.current_share_id) or {}
        rules = self.smb_manager.get_rule_cfgs()
        rule = resolve_share_rule(s, rules)
        rule_name = normalize_share_name(rule.get("name")) if rule else "（无）"
        if QMessageBox.question(
            self, "确认停用共享",
            f"将以管理员权限：\n"
            f"· 从系统删除共享 \\\\localhost\\{s.get('name')}\n"
            f"· 规则 {rule_name}：无其他启用共享引用时才删除（引用计数）\n\n"
            f"继续吗？（UAC 弹窗请选择“是”）",
            QMessageBox.Yes | QMessageBox.No
        ) != QMessageBox.Yes:
            return
        self._set_actions_enabled(False)
        self.smb_manager.apply_disable_share(self.current_share_id)

    def _set_actions_enabled(self, enabled):
        for b in (self.btn_start, self.btn_stop, self.btn_rule_add, self.btn_rule_del,
                  self.btn_rule_set_global, self.btn_rule_enable, self.btn_rule_disable,
                  self.btn_rule_save, self.btn_share_add, self.btn_share_del,
                  self.btn_share_enable, self.btn_share_disable, self.btn_share_save):
            b.setEnabled(enabled)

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

        # 防火墙规则状态（多规则逐行）
        fw_rules = st.get("fw_rules", {}) or {}
        if fw_rules:
            lines = []
            for rule, exists in fw_rules.items():
                mark = "● 已创建" if exists else "● 缺失（下次启动自动重建）"
                color = COLOR_GREEN_SOLID if exists else COLOR_CORAL_SOLID
                lines.append(f"<span style='color:{color};'>{mark} {rule}</span>")
            self.lbl_fw.setText("<br>".join(lines))
        else:
            self.lbl_fw.setText("● 无（未配置任何启用共享）")
            self.lbl_fw.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")

        # 共享状态（多行）
        share_states = st.get("share_states", {}) or {}
        all_shares = st.get("shares", {}) or {}
        if share_states:
            lines = []
            for name, info in share_states.items():
                if info.get("present"):
                    lines.append(
                        f"<span style='color:{COLOR_GREEN_SOLID};font-weight:bold;'>● 已创建</span> "
                        f"\\\\localhost\\{name} → {info.get('resource', '')}"
                    )
                else:
                    lines.append(
                        f"<span style='color:{COLOR_GRAY_SOLID};'>● 未创建</span> \\\\localhost\\{name}"
                    )
            extra = [n for n in all_shares if n not in share_states
                     and n.lower() not in ("c$", "d$", "admin$", "ipc$")]
            if extra:
                lines.append(
                    f"<span style='color:{COLOR_GRAY_SOLID};'>○ 系统中还有非本工具管理的共享: "
                    f"{', '.join(extra)}</span>"
                )
            self.lbl_shares.setText("<br>".join(lines))
        else:
            self.lbl_shares.setText("● 无启用共享")
            self.lbl_shares.setStyleSheet(f"color: {COLOR_GRAY_SOLID};")

        # 刷新规则列表的系统状态标记
        self._refresh_rule_list()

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
