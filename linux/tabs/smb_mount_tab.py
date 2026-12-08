# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 网络磁盘挂载标签页 UI

通过 pkexec + mount.cifs 把 SMB 共享挂载到指定路径（挂载点支持含空格路径）。
布局与交互模式与 SSHFS 挂载页一致（左列表 + 右配置/日志）。
"""
import shutil
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QLabel, QLineEdit, QSpinBox,
    QCheckBox, QPushButton, QGroupBox, QTextEdit,
    QTabWidget, QMessageBox, QComboBox, QSplitter,
)

from config import create_smb_mount_template
from smb_mount.worker import (
    STATUS_STOPPED, STATUS_MOUNTING, STATUS_MOUNTED,
    STATUS_REMOUNTING, STATUS_ERROR, STATUS_EXTERNAL,
    check_ownership, normalize_mount_point,
)
from theme import (
    primary_button_style, success_button_style, danger_button_style,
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

# SMB 协议版本选项（auto 由内核协商，推荐）
SMB_VERSIONS = [
    ("auto", "auto (自动协商，推荐)"),
    ("3.1.1", "3.1.1 (SMB3 最新)"),
    ("3.0", "3.0 (SMB3)"),
    ("2.1", "2.1"),
    ("2.0", "2.0"),
    ("1.0", "1.0 (老旧设备，不推荐)"),
]


class SmbMountTab(QWidget):
    """SMB 网络磁盘挂载标签页

    信号:
        status_changed(str, str): mount_id, status（透传 manager 信号）
        log_message(str, str):    mount_id, message（透传 manager 信号）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    def __init__(self, config_manager, smb_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.smb_manager = smb_manager
        self.current_mount_id = None
        self.mount_status = {}  # {mount_id: status}
        self.mount_logs = {}    # {mount_id: [log lines]}

        self._build_ui()
        self._refresh_mount_list()

        # 连接信号
        self.smb_manager.status_changed.connect(self._on_status_changed)
        self.smb_manager.status_changed.connect(self.status_changed.emit)
        self.smb_manager.log_message.connect(self._on_log_message)
        self.smb_manager.log_message.connect(self.log_message.emit)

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
        self.btn_force_stop = QPushButton("强制卸载")
        self.btn_force_stop.clicked.connect(self._on_force_stop_mount)
        self.btn_force_stop.setStyleSheet(danger_button_style())
        btn_row2.addWidget(self.btn_start)
        btn_row2.addWidget(self.btn_stop)
        btn_row2.addWidget(self.btn_force_stop)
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
        form_box = QGroupBox("SMB 挂载配置")
        form = QFormLayout(form_box)
        form.setLabelAlignment(Qt.AlignRight)

        self.input_name = QLineEdit()
        form.addRow("名称:", self.input_name)

        self.input_server_path = QLineEdit()
        self.input_server_path.setPlaceholderText("//服务器/共享名，如 //192.168.82.1/ProjectWoking")
        form.addRow("服务器路径:", self.input_server_path)

        self.input_username = QLineEdit()
        self.input_username.setPlaceholderText("SMB 账号（Windows 登录用户名）")
        form.addRow("用户名:", self.input_username)

        self.input_password = QLineEdit()
        self.input_password.setEchoMode(QLineEdit.Password)
        self.input_password.setPlaceholderText("SMB 密码（写入临时凭据文件，挂载后即删）")
        form.addRow("密码:", self.input_password)

        self.input_domain = QLineEdit()
        self.input_domain.setPlaceholderText("可选，一般留空")
        form.addRow("域 / 工作组:", self.input_domain)

        self.input_mount_point = QLineEdit()
        self.input_mount_point.setPlaceholderText(
            "本地目录，支持含空格路径，如 /run/media/<user>/Project Woking"
        )
        form.addRow("挂载点:", self.input_mount_point)

        self.combo_vers = QComboBox()
        for value, label in SMB_VERSIONS:
            self.combo_vers.addItem(label, value)
        form.addRow("SMB 版本:", self.combo_vers)

        self.input_extra_options = QLineEdit()
        self.input_extra_options.setPlaceholderText(
            "追加到 -o 的选项，逗号分隔，如 mfsymlinks,uid=1000"
        )
        form.addRow("额外选项:", self.input_extra_options)

        self.input_check_path = QLineEdit()
        self.input_check_path.setPlaceholderText("如 projects（留空仅检测挂载点）")
        form.addRow("挂载验证路径:", self.input_check_path)

        self.chk_enabled = QCheckBox("启用此挂载")
        self.chk_enabled.setChecked(True)
        form.addRow("", self.chk_enabled)

        self.chk_auto_remount = QCheckBox("断线自动重挂载（需重新认证）")
        self.chk_auto_remount.setChecked(True)
        form.addRow("", self.chk_auto_remount)

        self.chk_auto_adopt = QCheckBox("启动时自动接管已存在的挂载（配置匹配才接管）")
        self.chk_auto_adopt.setChecked(True)
        form.addRow("", self.chk_auto_adopt)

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

        layout.addWidget(form_box)

        hint = QLabel(
            "提示：挂载/卸载需要管理员权限，操作时系统会弹出 polkit 认证框。\n"
            "依赖 mount.cifs（cifs-utils 包）。挂载点含空格（如 Project Woking）完全支持。"
        )
        hint.setStyleSheet("color: gray; font-size: 12px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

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
        for m in self.config_manager.get_smb_mounts():
            status = self.mount_status.get(m["id"], STATUS_STOPPED)
            text = f"{m['name']}  [{STATUS_TEXT.get(status, status)}]  "
            text += f"{m.get('server_path', '')} -> {m.get('mount_point', '')}"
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
        total = len(self.config_manager.get_smb_mounts())
        # 已挂载 + 外部挂载 都算作"已挂载"
        connected = sum(
            1 for s in self.mount_status.values()
            if s in (STATUS_MOUNTED, STATUS_EXTERNAL)
        )
        self.status_label.setText(f"状态: {connected}/{total} 已挂载")

    def _load_config_to_form(self, mount_id):
        m = self.config_manager.get_smb_mount(mount_id)
        if not m:
            return
        # 阻塞 combo 信号，避免 setCurrentIndex 触发 currentIndexChanged
        self.combo_vers.blockSignals(True)

        self.input_name.setText(m.get("name", ""))
        self.input_server_path.setText(m.get("server_path", ""))
        self.input_username.setText(m.get("username", ""))
        self.input_password.setText(m.get("password", ""))
        self.input_domain.setText(m.get("domain", ""))
        self.input_mount_point.setText(m.get("mount_point", ""))
        vers = m.get("vers", "auto")
        idx = self.combo_vers.findData(vers)
        if idx >= 0:
            self.combo_vers.setCurrentIndex(idx)
        self.input_extra_options.setText(m.get("extra_options", ""))
        self.input_check_path.setText(m.get("check_path", ""))
        self.chk_enabled.setChecked(m.get("enabled", True))
        self.chk_auto_remount.setChecked(m.get("auto_remount", True))
        self.chk_auto_adopt.setChecked(m.get("auto_adopt", True))
        self.input_remount_interval.setValue(m.get("remount_interval", 5))
        self.input_max_remount.setValue(m.get("max_remount", 0))

        # 恢复信号
        self.combo_vers.blockSignals(False)

    def _collect_form_config(self):
        return {
            "name": self.input_name.text().strip() or "未命名挂载",
            "server_path": self.input_server_path.text().strip(),
            "username": self.input_username.text().strip(),
            "password": self.input_password.text(),
            "domain": self.input_domain.text().strip(),
            "mount_point": self.input_mount_point.text().strip(),
            "vers": self.combo_vers.currentData(),
            "extra_options": self.input_extra_options.text().strip(),
            "check_path": self.input_check_path.text().strip(),
            "enabled": self.chk_enabled.isChecked(),
            "auto_remount": self.chk_auto_remount.isChecked(),
            "auto_adopt": self.chk_auto_adopt.isChecked(),
            "remount_interval": self.input_remount_interval.value(),
            "max_remount": self.input_max_remount.value(),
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
        m = create_smb_mount_template()
        self.config_manager.add_smb_mount(m)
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
            "确定要删除此 SMB 挂载配置吗？\n\n"
            "删除前会先卸载该挂载（安全校验通过时才执行卸载）。\n此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        # 先卸载
        if self.smb_manager.is_running(self.current_mount_id):
            self.smb_manager.stop_mount(self.current_mount_id)
        self.config_manager.delete_smb_mount(self.current_mount_id)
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
        if not updates["server_path"] or not updates["server_path"].startswith("//"):
            QMessageBox.warning(self, "错误", "服务器路径不能为空，且须以 // 开头（如 //192.168.82.1/ProjectWoking）")
            return
        if not updates["mount_point"] or not updates["mount_point"].startswith("/"):
            QMessageBox.warning(self, "错误", "挂载点不能为空，且须为绝对路径（支持含空格）")
            return
        if not shutil.which("mount.cifs"):
            QMessageBox.warning(
                self, "错误",
                "系统未安装 mount.cifs，请先安装：\n"
                "  Debian/Ubuntu: sudo apt install cifs-utils\n"
                "  Fedora: sudo dnf install cifs-utils\n"
                "  Arch: sudo pacman -S cifs-utils"
            )
            return

        self.config_manager.update_smb_mount(self.current_mount_id, updates)
        self._refresh_mount_list()
        QMessageBox.information(self, "成功", "配置已保存")

    def _on_start_mount(self):
        if not self.current_mount_id:
            return
        # 挂载前先保存配置
        updates = self._collect_form_config()
        self.config_manager.update_smb_mount(self.current_mount_id, updates)
        self._refresh_mount_list()
        if self.smb_manager.is_running(self.current_mount_id):
            QMessageBox.information(self, "提示", "该挂载已在运行")
            return
        # 挂载点已有 cifs 挂载且与本配置匹配 → 三选一（接管 / 卸载后重挂 / 取消）
        cfg = self.config_manager.get_smb_mount(self.current_mount_id)
        ok, reason, mp = check_ownership(cfg)
        if ok:
            box = QMessageBox(self)
            box.setWindowTitle("检测到已存在的匹配挂载")
            box.setText(
                f"挂载点 {mp}\n"
                "已存在与本配置匹配的挂载（可能为上次运行遗留）。\n\n如何处理？"
            )
            btn_adopt = box.addButton("接管监控", QMessageBox.AcceptRole)
            btn_remount = box.addButton("卸载后重新挂载", QMessageBox.ActionRole)
            btn_cancel = box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked == btn_adopt:
                self.smb_manager.start_mount(self.current_mount_id, adopt=True)
            elif clicked == btn_remount:
                self.smb_manager.remount_after_unmount(self.current_mount_id)
            # 取消：不动作
            return
        self.smb_manager.start_mount(self.current_mount_id)

    def _on_stop_mount(self):
        if not self.current_mount_id:
            return
        cfg = self.config_manager.get_smb_mount(self.current_mount_id) or {}
        mp = normalize_mount_point(cfg.get("mount_point", ""))
        reply = QMessageBox.question(
            self, "确认卸载",
            f"确定要卸载「{cfg.get('name', '')}」吗？\n\n挂载点: {mp}\n\n"
            "卸载需要管理员认证；挂载点被占用时自动惰性卸载。\n"
            "安全校验不通过（非本应用挂载）时会拒绝执行。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self.smb_manager.stop_mount(self.current_mount_id)

    def _on_force_stop_mount(self):
        """强制卸载当前选中挂载：仅单条入口，红字确认 + 三重守门后走 -f 递进"""
        if not self.current_mount_id:
            return
        cfg = self.config_manager.get_smb_mount(self.current_mount_id)
        if not cfg:
            return
        ok, reason, mp = check_ownership(cfg)
        if not ok:
            QMessageBox.warning(
                self, "无法强制卸载",
                f"安全校验未通过，已拒绝操作：\n\n{reason}\n\n"
                "强制卸载仅对「本应用配置匹配的挂载」生效，\n"
                "绝不触碰物理磁盘和其他渠道挂载的 SMB 盘。"
            )
            return
        reply = QMessageBox.warning(
            self, "确认强制卸载",
            f"将对以下挂载执行强制卸载（umount → -f → -l 递进）：\n\n"
            f"  名称: {cfg.get('name', '')}\n"
            f"  挂载点: {mp}\n"
            f"  服务器: {cfg.get('server_path', '')}\n\n"
            "强制卸载会立刻掐断与服务器的连接，正在读写此盘的程序可能报错。\n\n"
            "确定继续吗？",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self.smb_manager.stop_mount(self.current_mount_id, force=True)

    def _on_start_all(self):
        self.smb_manager.start_all()

    def _on_stop_all(self):
        total = self.smb_manager.get_total_count()
        if total == 0:
            QMessageBox.information(self, "提示", "当前没有正在监控的挂载")
            return
        reply = QMessageBox.question(
            self, "确认全部卸载",
            f"确定要卸载全部 {total} 条挂载吗？\n\n"
            "每条都会先通过安全校验（仅限本应用配置匹配的挂载），\n"
            "物理磁盘和外部挂载不会被触碰；需要管理员认证。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        self.smb_manager.stop_all(unmount=True)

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
