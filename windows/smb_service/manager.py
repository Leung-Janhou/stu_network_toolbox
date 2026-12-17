# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务管理器：周期状态轮询 + 提权动作调度（规则实体模型）

动作前置校验（validate_share_plan / validate_rule_plan / 引用计数）把问题
拦在 UAC 弹窗之前；禁用规则被启用共享引用时直接拒绝并写日志。
"""
from PySide6.QtCore import QObject, QTimer, Signal

from smb_service.worker import (
    SmbQueryThread, SmbActionWorker,
    validate_share_plan, validate_rule_plan, resolve_share_rule,
    normalize_share_name, query_fw_rule,
)


class SmbManager(QObject):
    """管理 SMB 服务状态轮询与提权操作（多共享 + 规则实体）

    信号:
        status_ready(dict):  状态查询结果
        log_message(str):    过程日志
        op_done(str, bool, str): 操作名, 是否成功, 消息
    """

    status_ready = Signal(dict)
    log_message = Signal(str)
    op_done = Signal(str, bool, str)

    def __init__(self, config_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.status = {}          # 最近一次查询结果
        self._query_thread = None
        self._action_worker = None

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status)
        self.status_timer.start(5000)
        QTimer.singleShot(300, self.refresh_status)

    # ---------------- 配置读取 ----------------
    def get_service_cfg(self):
        """全局服务参数（专用账号）"""
        g = self.config_manager.get_global()
        return {
            "smb_user": g.get("smb_user", ""),
            "smb_pass": g.get("smb_pass", ""),
        }

    def get_share_cfgs(self):
        return self.config_manager.get_smb_shares() or []

    def get_enabled_share_cfgs(self):
        return [s for s in self.get_share_cfgs() if s.get("enabled", True)]

    def get_rule_cfgs(self):
        return self.config_manager.get_smb_rules() or []

    def get_global_rule(self):
        """被标记 is_global 的规则条目（至多一条，互斥由保存侧保证）"""
        for r in self.get_rule_cfgs():
            if r.get("is_global", False):
                return r
        return None

    def _query_cfg(self):
        return {"shares": self.get_share_cfgs(), "rules": self.get_rule_cfgs()}

    # ---------------- 校验 ----------------
    def validate_enabled_plan(self):
        ok, errors = validate_share_plan(
            self.get_enabled_share_cfgs(),
            self.get_rule_cfgs(),
            self.config_manager.get_smb_accounts(),
        )
        for e in errors:
            self.log_message.emit(f"[校验] {e}")
        return ok, errors

    # ---------------- 状态轮询 ----------------
    def refresh_status(self):
        if self._query_thread is not None and self._query_thread.isRunning():
            return
        self._query_thread = SmbQueryThread(self._query_cfg(), parent=self)
        self._query_thread.result_ready.connect(self._on_query_result)
        self._query_thread.start()

    def _on_query_result(self, status):
        self.status = status
        self.status_ready.emit(status)

    # ---------------- 提权动作 ----------------
    def _start_action(self, cfg):
        if self._action_worker is not None and self._action_worker.isRunning():
            self.log_message.emit("已有 SMB 操作在执行中，请稍候…")
            return False
        cfg["query_cfg"] = self._query_cfg()
        self._action_worker = SmbActionWorker(cfg, parent=self)
        self._action_worker.log_message.connect(self.log_message.emit)
        self._action_worker.op_done.connect(self._on_op_done)
        self._action_worker.start()
        return True

    def apply_start(self):
        """启动 SMB 服务（服务 + 专用账号 + 全部启用共享的规则与共享）"""
        shares = self.get_enabled_share_cfgs()
        if not shares:
            self.log_message.emit("没有启用的共享条目，请先在共享列表中添加并启用")
            return False
        ok, _ = self.validate_enabled_plan()
        if not ok:
            return False
        return self._start_action({
            "action": "start",
            "shares": shares,
            "rules": self.get_rule_cfgs(),
            "accounts": self.config_manager.get_smb_accounts(),
            "global": self.get_service_cfg(),
        })

    def apply_stop(self, disable_rules=False):
        """关闭 SMB 服务（停用系统中的全部共享 + 停服务）

        配置条目永远保留；disable_rules=True 时同时从系统删除本工具管理的
        防火墙规则实例（关闭确认框勾选「同时禁用规则」时启用）。
        """
        return self._start_action({
            "action": "stop",
            "shares": self.get_enabled_share_cfgs(),
            "rules": self.get_rule_cfgs(),
            "disable_rules": disable_rules,
            "global": self.get_service_cfg(),
        })

    def apply_enable_share(self, share_id):
        """单条启用共享"""
        share = self.config_manager.get_smb_share(share_id)
        if not share:
            self.log_message.emit("共享条目不存在")
            return False
        ok, errors = validate_share_plan(
            [share],
            self.get_rule_cfgs(),
            self.config_manager.get_smb_accounts(),
        )
        if not ok:
            for e in errors:
                self.log_message.emit(f"[校验] {e}")
            return False
        return self._start_action({
            "action": "enable_share",
            "share": share,
            "rules": self.get_rule_cfgs(),
            "accounts": self.config_manager.get_smb_accounts(),
            "global": self.get_service_cfg(),
        })

    def apply_disable_share(self, share_id):
        """单条禁用共享（规则引用计数清理在脚本内）"""
        share = self.config_manager.get_smb_share(share_id)
        if not share:
            self.log_message.emit("共享条目不存在")
            return False
        others = [
            s for s in self.get_enabled_share_cfgs() if s.get("id") != share_id
        ]
        return self._start_action({
            "action": "disable_share",
            "share": share,
            "other_enabled_shares": others,
            "rules": self.get_rule_cfgs(),
            "global": self.get_service_cfg(),
        })

    def apply_enable_rule(self, rule_id):
        """单条启用防火墙规则（系统中创建/重建）"""
        rule = self.config_manager.get_smb_rule(rule_id)
        if not rule:
            self.log_message.emit("规则条目不存在")
            return False
        ok, errors = validate_rule_plan(rule, self.get_rule_cfgs())
        if not ok:
            for e in errors:
                self.log_message.emit(f"[校验] {e}")
            return False
        return self._start_action({
            "action": "enable_rule",
            "rule": rule,
            "rules": self.get_rule_cfgs(),
            "global": self.get_service_cfg(),
        })

    def apply_disable_rule(self, rule_id):
        """单条禁用防火墙规则（从系统删除）

        引用计数拦截以**系统实际状态**为准：只有系统中仍在运行的共享才
        构成引用（配置 enabled 标志不作为依据——关闭服务后共享已全部
        停用，此时规则允许禁用）。
        """
        rule = self.config_manager.get_smb_rule(rule_id)
        if not rule:
            self.log_message.emit("规则条目不存在")
            return False
        rule_name = normalize_share_name(rule.get("name"))
        from smb_service.worker import query_shares
        shares_now = query_shares()
        blockers = []
        for s in self.get_enabled_share_cfgs():
            sname = normalize_share_name(s.get("name"))
            ref = resolve_share_rule(s, [rule])
            if ref and sname and sname in shares_now:
                ref_mode = "（显式引用）" if (s.get("fw_rule", "") or "").strip() \
                    else "（置空引用全局）"
                blockers.append(f"{sname}{ref_mode}")
        if blockers:
            self.log_message.emit(
                f"[守门] 规则 {rule_name} 仍被系统中运行中的共享引用，拒绝禁用："
                + "、".join(blockers)
                + "。请先停用对应共享或修改其规则引用。"
            )
            return False
        return self._start_action({
            "action": "disable_rule",
            "rule": rule,
            "rules": self.get_rule_cfgs(),
            "global": self.get_service_cfg(),
        })

    def rule_exists_in_system(self, rule_id):
        """规则条目当前是否已在系统中创建（供删除配置前校验）"""
        rule = self.config_manager.get_smb_rule(rule_id)
        if not rule:
            return False
        return query_fw_rule(normalize_share_name(rule.get("name")))

    def _on_op_done(self, action, ok, message):
        self.refresh_status()
        self.op_done.emit(action, ok, message)

    # ---------------- 清理 ----------------
    def cleanup(self):
        try:
            self.status_timer.stop()
        except Exception:
            pass
        try:
            if self._query_thread is not None and self._query_thread.isRunning():
                self._query_thread.wait(3000)
        except Exception:
            pass
