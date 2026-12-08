# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 挂载管理器：统一管理所有 SMB 挂载工作线程与卸载动作

与 sshfs_mount/manager.py 同构（QObject + workers 字典 + 信号转发），差异：
- mount.cifs 是瞬时进程，卸载不能靠杀线程——由 _UnmountThread 阻塞执行
  模块级 unmount_cifs（umount → -f → -l 三级递进），不占用 GUI 线程。
- 卸载前必须通过 check_ownership 三重守门（fs=cifs + 挂载点在配置 +
  //服务器/共享 与配置一致），任何入口都无法绕过，绝不误卸物理盘/外部挂载。
- 应用退出（cleanup）只停监控、不卸载——挂载留给系统，下次启动由
  adopt_existing_mounts 按配置（auto_adopt）静默接管。
"""
import time

from PySide6.QtCore import QObject, QThread, Signal

from smb_mount.worker import (
    SmbMountWorker, check_ownership, unmount_cifs,
    STATUS_MOUNTED, STATUS_EXTERNAL, STATUS_STOPPED,
)


def _stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class _UnmountThread(QThread):
    """一次性卸载线程（pkexec 认证可能长时间等待，绝不占用 GUI 线程）"""

    log_line = Signal(str, str)                 # mount_id, message
    finished_unmount = Signal(str, bool, str)   # mount_id, ok, detail

    def __init__(self, mount_id, mp, force, parent=None):
        super().__init__(parent)
        self.mount_id = mount_id
        self.mp = mp
        self.force = force

    def run(self):
        ok, detail = unmount_cifs(
            self.mp, force=self.force,
            log_fn=lambda m: self.log_line.emit(
                self.mount_id, f"[{_stamp()}] {m}"
            ),
        )
        self.finished_unmount.emit(self.mount_id, ok, detail)


class SmbMountManager(QObject):
    """管理所有 SMB 挂载工作线程与卸载动作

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
        self.workers = {}            # {mount_id: SmbMountWorker}
        self._unmount_threads = {}   # {mount_id: _UnmountThread}
        self._pending_start = set()  # 卸载完成后需要重新挂载的 mount_id

    # ---------------- 启动/收养 ----------------
    def start_mount(self, mount_id, adopt=False):
        """启动指定挂载；adopt=True 时遇到配置匹配的已有挂载直接接管监控"""
        if mount_id in self.workers and self.workers[mount_id].isRunning():
            return False
        if mount_id in self._unmount_threads and self._unmount_threads[mount_id].isRunning():
            self.log_message.emit(
                mount_id, f"[{_stamp()}] 该挂载正在卸载中，请稍后再挂载"
            )
            return False
        config = self.config_manager.get_smb_mount(mount_id)
        if not config:
            return False
        worker = SmbMountWorker(config, parent=self)
        worker._adopt = adopt
        worker.status_changed.connect(self._on_status_changed)
        worker.log_message.connect(self._on_log_message)
        self.workers[mount_id] = worker
        worker.start()
        return True

    def adopt_existing_mounts(self):
        """启动时扫描：配置开启 auto_adopt 且已存在匹配挂载的，静默接管监控

        返回接管数量。绝不主动挂载：仅收养内核里已存在的匹配挂载。
        """
        adopted = 0
        for m in self.config_manager.get_smb_mounts():
            mid = m.get("id", "")
            if not mid or mid in self.workers or not m.get("enabled", True):
                continue
            if not m.get("auto_adopt", True):
                continue
            ok, reason, _ = check_ownership(m)
            if ok and self.start_mount(mid, adopt=True):
                adopted += 1
                self.log_message.emit(
                    mid, f"[{_stamp()}] 启动接管: {reason}，已纳入监控"
                )
        return adopted

    # ---------------- 停止/卸载 ----------------
    def stop_mount(self, mount_id, unmount=True, force=False):
        """停止指定挂载；unmount=True 时先过三重守门再真正卸载内核挂载

        force=True：普通 umount 失败后追加 umount -f 真强制（仅单条入口，
        UI 侧逐条红字确认后才调用；守门在 force 路径上同样生效）。
        守门不通过时什么都不动并记录原因（绝不误卸物理盘/外部挂载）。
        """
        config = self.config_manager.get_smb_mount(mount_id)
        worker = self.workers.get(mount_id)
        if not config and not worker:
            return False
        cfg = config or worker.config

        if unmount:
            ok, reason, mp = check_ownership(cfg)
            if not ok and "未处于挂载状态" in reason:
                # 内核里已无挂载：仅停监控
                self.log_message.emit(
                    mount_id, f"[{_stamp()}] 挂载点已无挂载，仅停止监控"
                )
                return self._detach(mount_id, worker)
            if not ok:
                self.log_message.emit(
                    mount_id, f"[{_stamp()}] 拒绝卸载（安全守门）: {reason}"
                )
                return False
            # 守门通过：停监控线程（防止卸载过程中 auto_remount 抢先重挂）
            if worker and worker.isRunning():
                worker.stop()
                worker.wait(3000)
            if mount_id in self.workers:
                del self.workers[mount_id]
            return self._start_unmount(mount_id, mp, force)

        return self._detach(mount_id, worker)

    def detach_mount(self, mount_id):
        """仅停止监控线程、保留内核挂载（应用退出路径使用）"""
        return self.stop_mount(mount_id, unmount=False)

    def remount_after_unmount(self, mount_id, force=False):
        """卸载完成后自动重新挂载（「卸载后重新挂载」三选一路径）"""
        self._pending_start.add(mount_id)
        return self.stop_mount(mount_id, unmount=True, force=force)

    def restart_mount(self, mount_id):
        """重启挂载（卸载旧挂载后重新挂载）"""
        self.remount_after_unmount(mount_id)
        return True

    def _start_unmount(self, mount_id, mp, force):
        if mount_id in self._unmount_threads and self._unmount_threads[mount_id].isRunning():
            self.log_message.emit(
                mount_id, f"[{_stamp()}] 该挂载已在卸载中，忽略重复请求"
            )
            return False
        thread = _UnmountThread(mount_id, mp, force, parent=self)
        thread.log_line.connect(self.log_message)
        thread.finished_unmount.connect(self._on_unmount_finished)
        self._unmount_threads[mount_id] = thread
        thread.start()
        return True

    def _on_unmount_finished(self, mount_id, ok, detail):
        thread = self._unmount_threads.pop(mount_id, None)
        if thread:
            thread.deleteLater()
        if not ok:
            self.log_message.emit(
                mount_id, f"[{_stamp()}] 卸载未完成: {detail}"
            )
            self.status_changed.emit(mount_id, STATUS_ERROR)
            self._pending_start.discard(mount_id)
            return
        self.status_changed.emit(mount_id, STATUS_STOPPED)
        if mount_id in self._pending_start:
            self._pending_start.discard(mount_id)
            self.log_message.emit(
                mount_id, f"[{_stamp()}] 卸载完成，按请求重新挂载…"
            )
            self.start_mount(mount_id, adopt=False)

    # ---------------- 批量/查询 ----------------
    def start_all(self):
        """启动所有启用的挂载；已存在匹配挂载的直接接管（不重复挂载）"""
        for m in self.config_manager.get_smb_mounts():
            mid = m.get("id", "")
            if not mid or (mid in self.workers and self.workers[mid].isRunning()):
                continue
            if not m.get("enabled", True):
                continue
            ok, _, _ = check_ownership(m)
            self.start_mount(mid, adopt=ok)

    def stop_all(self, unmount=False):
        """停止全部监控；unmount=True 时逐条真正卸载（默认仅停止监控）"""
        ids = list(self.workers.keys())
        for mid in ids:
            if unmount:
                self.stop_mount(mid, unmount=True)
            else:
                self.detach_mount(mid)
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
        """清理所有资源（应用退出前调用）——只停监控，不卸载内核挂载"""
        self.stop_all(unmount=False)

    # ---------------- 内部 ----------------
    def _detach(self, mount_id, worker):
        """仅停止监控线程并移除记录（不触碰内核挂载）"""
        if worker and worker.isRunning():
            worker.stop()
            worker.wait(3000)
        if mount_id in self.workers:
            del self.workers[mount_id]
        self.status_changed.emit(mount_id, STATUS_STOPPED)
        return True

    def _on_status_changed(self, mount_id, status):
        if mount_id in self.workers:
            self.workers[mount_id]._last_status = status
        self.status_changed.emit(mount_id, status)

    def _on_log_message(self, mount_id, message):
        self.log_message.emit(mount_id, message)
