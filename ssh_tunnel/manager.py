# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""隧道管理器：统一管理所有隧道工作线程

移植自 ssh_tunnel_manager/tunnel_manager.py，仅调整导入路径。
"""
from PySide6.QtCore import QObject, Signal

from ssh_tunnel.worker import TunnelWorker, get_bundled_plink, STATUS_CONNECTED


class TunnelManager(QObject):
    """管理所有隧道工作线程

    信号:
        status_changed(str, str): tunnel_id, status
        log_message(str, str):    tunnel_id, message
        all_stopped():            所有隧道已停止
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    all_stopped = Signal()

    def __init__(self, config_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.workers = {}  # {tunnel_id: TunnelWorker}
        self.plink_path = get_bundled_plink()

    def set_plink_path(self, path):
        self.plink_path = path

    def start_tunnel(self, tunnel_id):
        """启动指定隧道"""
        if tunnel_id in self.workers and self.workers[tunnel_id].isRunning():
            return False
        config = self.config_manager.get_tunnel(tunnel_id)
        if not config:
            return False
        worker = TunnelWorker(config, self.plink_path, parent=self)
        worker.status_changed.connect(self._on_status_changed)
        worker.log_message.connect(self._on_log_message)
        self.workers[tunnel_id] = worker
        worker.start()
        return True

    def stop_tunnel(self, tunnel_id):
        """停止指定隧道"""
        if tunnel_id not in self.workers:
            return False
        worker = self.workers[tunnel_id]
        if worker.isRunning():
            worker.stop()
            worker.wait(5000)
        if tunnel_id in self.workers:
            del self.workers[tunnel_id]
        self.status_changed.emit(tunnel_id, "stopped")
        return True

    def restart_tunnel(self, tunnel_id):
        """重启隧道"""
        self.stop_tunnel(tunnel_id)
        return self.start_tunnel(tunnel_id)

    def start_all(self):
        """启动所有启用的隧道"""
        for t in self.config_manager.get_tunnels():
            if t.get("enabled", True):
                self.start_tunnel(t["id"])

    def stop_all(self):
        """停止所有隧道"""
        ids = list(self.workers.keys())
        for tid in ids:
            self.stop_tunnel(tid)
        self.all_stopped.emit()

    def is_running(self, tunnel_id):
        return (
            tunnel_id in self.workers
            and self.workers[tunnel_id].isRunning()
        )

    def get_status(self, tunnel_id):
        if tunnel_id not in self.workers:
            return "stopped"
        worker = self.workers[tunnel_id]
        if not worker.isRunning():
            return "stopped"
        # 状态由信号维护，这里返回最近一次状态
        return getattr(worker, "_last_status", "connecting")

    def get_connected_count(self):
        """返回已连接的隧道数量"""
        count = 0
        for tid, worker in self.workers.items():
            if worker.isRunning() and getattr(worker, "_last_status", "") == STATUS_CONNECTED:
                count += 1
        return count

    def get_total_count(self):
        return len(self.workers)

    def cleanup(self):
        """清理所有资源（退出前调用）"""
        self.stop_all()

    def _on_status_changed(self, tunnel_id, status):
        # 缓存最新状态
        if tunnel_id in self.workers:
            self.workers[tunnel_id]._last_status = status
        self.status_changed.emit(tunnel_id, status)

    def _on_log_message(self, tunnel_id, message):
        self.log_message.emit(tunnel_id, message)
