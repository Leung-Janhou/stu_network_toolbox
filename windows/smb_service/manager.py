# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务管理器：周期状态轮询 + 提权动作调度

参照 sshfs_mount/manager.py 的 QObject+信号模式；
因 SMB 服务是系统级单例（非多实例进程），采用 QTimer 周期查询 + 一次性 QThread 的轻量模式
（参照 net_auth/scheduler.py 的轮询先例），而非常驻 worker 字典。
"""
from PySide6.QtCore import QObject, QTimer, Signal

from smb_service.worker import SmbQueryThread, SmbActionWorker


class SmbManager(QObject):
    """管理 SMB 服务状态轮询与提权操作

    信号:
        status_ready(dict):  状态查询结果（service/port445/shares/...）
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

        # 状态轮询定时器（5 秒）
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status)
        self.status_timer.start(5000)
        # 构造后立即查询一次（延迟 300ms，等 UI 建好再发信号）
        QTimer.singleShot(300, self.refresh_status)

    # ---------------- 配置读取 ----------------
    def get_cfg(self):
        """从全局配置组装 worker 所需参数"""
        g = self.config_manager.get_global()
        return {
            "share_name": g.get("smb_share_name", "ProjectWoking"),
            "share_path": g.get("smb_share_path", "F:\\"),
            "fw_rule": g.get("smb_fw_rule", "SMB-Toolbox-VMnet8"),
            "fw_subnet": g.get("smb_fw_subnet", "192.168.82.0/24"),
            "smb_user": g.get("smb_user", ""),
            "smb_pass": g.get("smb_pass", ""),
        }

    # ---------------- 状态轮询 ----------------
    def refresh_status(self):
        """立即触发一次状态查询（非提权，不阻塞 UI）"""
        if self._query_thread is not None and self._query_thread.isRunning():
            return
        cfg = self.get_cfg()
        self._query_thread = SmbQueryThread(cfg, parent=self)
        self._query_thread.result_ready.connect(self._on_query_result)
        self._query_thread.start()

    def _on_query_result(self, status):
        self.status = status
        self.status_ready.emit(status)

    # ---------------- 提权动作 ----------------
    def _start_action(self, action):
        if self._action_worker is not None and self._action_worker.isRunning():
            self.log_message.emit("已有 SMB 操作在执行中，请稍候…")
            return False
        cfg = self.get_cfg()
        self._action_worker = SmbActionWorker(action, cfg, parent=self)
        self._action_worker.log_message.connect(self.log_message.emit)
        self._action_worker.op_done.connect(self._on_op_done)
        self._action_worker.start()
        return True

    def apply_start(self):
        """启动 SMB 服务（提权：服务 + 防火墙 + 共享）"""
        return self._start_action("start")

    def apply_stop(self):
        """关闭 SMB 服务（提权：删共享 + 停服务）"""
        return self._start_action("stop")

    def _on_op_done(self, action, ok, message):
        # 动作完成即刷新一次状态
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
        # 提权操作进程由系统管理，退出时不强行中断（避免留下半完成状态）
