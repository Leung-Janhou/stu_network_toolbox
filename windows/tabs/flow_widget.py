# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""流量信息面板：主页与校园网页共享的展示组件。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGroupBox, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton,
)

from net_auth.flow_query import format_mb
from theme import (
    COLOR_TEXT_LIGHT, COLOR_GREEN_SOLID, COLOR_CORAL_SOLID,
)


class FlowPanel(QGroupBox):
    """当天流量展示面板。

    show_details=True 时额外显示过期时间与帐号状态（用于校园网页）。
    """

    refresh_requested = Signal()

    def __init__(self, show_details=False, parent=None):
        super().__init__("📊 当天流量", parent)
        self.show_details = show_details
        self._value_labels = {}
        self._build_ui()
        self._reset_values()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 14, 10, 10)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        self.lbl_status = QLabel("等待查询...")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(
            f"font-size: 11px; color: {COLOR_TEXT_LIGHT};"
        )
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setToolTip("立即查询一次当天流量")
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        top_row.addWidget(self.lbl_status, 1)
        top_row.addWidget(self.btn_refresh)
        layout.addLayout(top_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)

        rows = [
            ("username", "账号"),
            ("used", "当天已用"),
            ("quota", "日流量额"),
            ("remaining", "剩余"),
            ("percent", "使用率"),
        ]
        if self.show_details:
            rows.append(("detail", "过期/状态"))
        rows.append(("updated", "更新时间"))

        for row, (key, title) in enumerate(rows):
            title_label = QLabel(f"{title}：")
            title_label.setStyleSheet("font-weight: bold;")
            value_label = QLabel("—")
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(title_label, row, 0, Qt.AlignTop)
            grid.addWidget(value_label, row, 1)
            self._value_labels[key] = value_label

        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)

    # ---------------- 界面辅助 ----------------
    def _set_status(self, text, color):
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"font-size: 11px; color: {color};")

    def _reset_values(self):
        for label in self._value_labels.values():
            label.setText("—")
            label.setToolTip("")

    @staticmethod
    def _quantity_text(raw, mb):
        if raw and mb is not None:
            return f"{raw}（{mb:,.2f} MB）"
        if raw:
            return str(raw)
        if mb is not None:
            return f"{mb:,.2f} MB"
        return "—"

    # ---------------- FlowMonitor 槽 ----------------
    def on_query_started(self):
        self.btn_refresh.setEnabled(False)
        self._set_status("查询中...", COLOR_TEXT_LIGHT)

    def on_query_finished(self):
        self.btn_refresh.setEnabled(True)

    def on_flow_updated(self, info):
        for key in ("used", "quota", "remaining"):
            self._value_labels[key].setToolTip("")
        used_raw = info.get("used_raw")
        used_mb = info.get("used_mb")
        quota_raw = info.get("quota_raw")
        quota_mb = info.get("quota_mb")
        self._value_labels["username"].setText(info.get("username") or "—")
        self._value_labels["used"].setText(self._quantity_text(used_raw, used_mb))
        self._value_labels["quota"].setText(self._quantity_text(quota_raw, quota_mb))

        remaining_mb = info.get("remaining_mb")
        remaining_pct = info.get("remaining_percent")
        if remaining_mb is None:
            self._value_labels["remaining"].setText("—（额度未知）")
        elif remaining_mb < 0:
            self._value_labels["remaining"].setText(
                f"已超额 {format_mb(abs(remaining_mb))}"
            )
        elif remaining_pct is not None:
            self._value_labels["remaining"].setText(
                f"{format_mb(remaining_mb)}（{remaining_pct:.1f}% 可用）"
            )
        else:
            self._value_labels["remaining"].setText(format_mb(remaining_mb))

        used_pct = info.get("used_percent")
        self._value_labels["percent"].setText(
            f"{used_pct:.1f}%" if used_pct is not None else "—"
        )

        if "detail" in self._value_labels:
            expiration = info.get("expiration") or "—"
            status = info.get("status") or "—"
            self._value_labels["detail"].setText(f"{expiration} / {status}")

        self._value_labels["updated"].setText(info.get("updated_at") or "—")
        self._set_status("✓ 查询正常", COLOR_GREEN_SOLID)

        # 悬浮提示：给出 MB 原始换算值，方便核对
        if used_raw and used_mb is not None:
            self._value_labels["used"].setToolTip(f"原始值：{used_raw}，约 {used_mb:.2f} MB")
        if quota_raw and quota_mb is not None:
            self._value_labels["quota"].setToolTip(f"原始值：{quota_raw}，约 {quota_mb:.2f} MB")
        if remaining_mb is not None:
            self._value_labels["remaining"].setToolTip(f"约 {remaining_mb:.2f} MB")

    def on_flow_failed(self, message, not_authenticated):
        self._reset_values()
        if not_authenticated:
            self._set_status(
                message or "未登录，无法获取当天流量", COLOR_CORAL_SOLID
            )
            self.lbl_status.setToolTip("请先在「校园网认证」页登录校园网")
        else:
            self._set_status(f"查询失败：{message}", COLOR_CORAL_SOLID)
            self.lbl_status.setToolTip(message)
