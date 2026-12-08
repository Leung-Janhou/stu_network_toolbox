# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 挂载管理器：统一管理所有 SMB 挂载工作线程

与 sshfs_mount/manager.py 同构（QObject + workers 字典 + 信号转发）。
"""
from PySide6.QtCore import QObject, Signal

from smb_mount.worker import SmbMountWorker, STATUS_MOUNTED, STATUS_EXTERNAL, STATUS_STOPPED


class SmbMountManager(QObject):
    """管理所有 SMB 挂载工作线程

    信号:
        status_changed(str, str): mount_id, status
        log_message(str, str):    mount_id, message
        all_stopped():            所有挂载已停止
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    all_stopped = Signal()

    def __init__(self, config_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.workers = {}  # {mount_id: SmbMountWorker}

    def start_mount(self, mount_id):
        """启动指定挂载"""
        if mount_id in self.workers and self.workers[mount_id].isRunning():
            return False
        config = self.config_manager.get_smb_mount(mount_id)
        if not config:
            return False
        worker = SmbMountWorker(config, parent=self)
        worker.status_changed.connect(self._on_status_changed)
        worker.log_message.connect(self._on_log_message)
        self.workers[mount_id] = worker
        worker.start()
        return True

    def stop_mount(self, mount_id):
        """停止指定挂载（触发卸载）"""
        if mount_id not in self.workers:
            return False
        worker = self.workers[mount_id]
        if worker.isRunning():
            worker.stop()
            worker.wait(5000)
        if mount_id in self.workers:
            del self.workers[mount_id]
        self.status_changed.emit(mount_id, "stopped")
        return True

    def restart_mount(self, mount_id):
        """重启挂载"""
        self.stop_mount(mount_id)
        return self.start_mount(mount_id)

    def start_all(self):
        """启动所有启用的挂载"""
        for m in self.config_manager.get_smb_mounts():
            if m.get("enabled", True):
                self.start_mount(m["id"])

    def stop_all(self):
        """停止所有挂载"""
        ids = list(self.workers.keys())
        for mid in ids:
            self.stop_mount(mid)
        self.all_stopped.emit()

    def is_running(self, mount_id):
        return (
            mount_id in self.workers
            and self.workers[mount_id].isRunning()
        )

    def get_status(self, mount_id):
        if mount_id not in self.workers:
            return STATUS_STOPPED
        worker = self.workers[mount_id]
        if not worker.isRunning():
            # 线程已退出：外部挂载保留状态，其余视为已停止
            last = getattr(worker, "_last_status", "")
            if last == STATUS_EXTERNAL:
                return STATUS_EXTERNAL
            return STATUS_STOPPED
        return getattr(worker, "_last_status", "mounting")

    def get_mounted_count(self):
        """返回已挂载的数量（含外部挂载）"""
        count = 0
        for mid, worker in self.workers.items():
            last = getattr(worker, "_last_status", "")
            if last in (STATUS_MOUNTED, STATUS_EXTERNAL):
                count += 1
        return count

    def get_total_count(self):
        return len(self.workers)

    def cleanup(self):
        """清理所有资源（退出前调用）"""
        self.stop_all()

    def _on_status_changed(self, mount_id, status):
        if mount_id in self.workers:
            self.workers[mount_id]._last_status = status
        self.status_changed.emit(mount_id, status)

    def _on_log_message(self, mount_id, message):
        self.log_message.emit(mount_id, message)
