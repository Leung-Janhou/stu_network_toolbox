# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 连接管理器：周期轮询 net use + 连接/断开调度 + 断线自动重连

状态模型（与 Linux smb_mount 管理理念对齐，但 net use 是用户会话级持久
状态——无需显式「收养」动作，轮询天然识别已有映射）：
- 盘符已映射且远端路径与配置一致 → connected
- 已映射但不一致 → external（别人的连接，只展示不操作）
- 未映射 → disconnected；此前是 connected 且开启自动重连 → 重连调度
"""
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from smb_connection.worker import (
    SmbConnectWorker, query_connections, check_ownership,
    STATUS_CONNECTED, STATUS_DISCONNECTED, STATUS_CONNECTING,
    STATUS_RECONNECTING, STATUS_ERROR, STATUS_EXTERNAL,
)


def _stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class _QueryThread(QThread):
    """一次性 net use 查询线程（服务器不可达时 net use 可能短暂卡顿）"""

    result_ready = Signal(dict)

    def run(self):
        try:
            self.result_ready.emit(query_connections())
        except Exception:
            self.result_ready.emit({})


class SmbConnectionManager(QObject):
    """管理 SMB 连接（net use 客户端）状态轮询与动作

    信号:
        status_changed(str, str): conn_id, status
        log_message(str, str):    conn_id, message
        op_done(str, bool, str):  conn_id, 是否成功, 消息
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    op_done = Signal(str, bool, str)

    def __init__(self, config_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.status = {}              # conn_id -> 状态
        self._ops = {}                # conn_id -> SmbConnectWorker
        self._query_thread = None
        self._reconnect_attempts = {} # conn_id -> 本轮断线以来的重连次数
        self._last_attempt = {}       # conn_id -> 上次重连尝试时间戳

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status)
        self.status_timer.start(5000)
        QTimer.singleShot(300, self.refresh_status)

    # ---------------- 配置 ----------------
    def get_conn_cfgs(self):
        return self.config_manager.get_smb_connections() or []

    def _log(self, conn_id, message):
        self.log_message.emit(conn_id, f"[{_stamp()}] {message}")

    # ---------------- 状态轮询 ----------------
    def refresh_status(self):
        if self._query_thread is not None and self._query_thread.isRunning():
            return
        self._query_thread = _QueryThread(parent=self)
        self._query_thread.result_ready.connect(self._on_query_result)
        self._query_thread.start()

    def _on_query_result(self, conns):
        for cfg in self.get_conn_cfgs():
            cid = cfg.get("id", "")
            if not cid or not cfg.get("enabled", True):
                continue
            drive = (cfg.get("drive_letter", "") or "").strip().rstrip(":").upper()
            drive_colon = f"{drive}:"
            prev = self.status.get(cid, STATUS_DISCONNECTED)
            if drive_colon in conns:
                ok, _ = check_ownership(cfg, connections=conns)
                new = STATUS_CONNECTED if ok else STATUS_EXTERNAL
            else:
                if prev == STATUS_CONNECTED and cfg.get("auto_reconnect", True):
                    new = STATUS_RECONNECTING
                elif prev == STATUS_RECONNECTING:
                    new = STATUS_RECONNECTING  # 保持重连态，由下方调度处理
                else:
                    new = STATUS_DISCONNECTED
            if new != prev:
                self.status[cid] = new
                self.status_changed.emit(cid, new)
            # 断线重连调度
            if self.status.get(cid) == STATUS_RECONNECTING:
                self._maybe_reconnect(cfg, conns)

    def _maybe_reconnect(self, cfg, conns):
        cid = cfg.get("id", "")
        interval = max(3, int(cfg.get("reconnect_interval", 5)))
        max_reconnect = int(cfg.get("max_reconnect", 0))  # 0=无限
        attempts = self._reconnect_attempts.get(cid, 0)
        if max_reconnect and attempts >= max_reconnect:
            self.status[cid] = STATUS_ERROR
            self.status_changed.emit(cid, STATUS_ERROR)
            self._log(cid, f"已达最大重连次数（{max_reconnect}），停止重连")
            return
        now = time.time()
        last = self._last_attempt.get(cid, 0)
        if now - last < interval:
            return
        self._reconnect_attempts[cid] = attempts + 1
        self._last_attempt[cid] = now
        self._log(cid, f"检测到连接断开，第 {attempts + 1} 次自动重连…")
        self._start_op(cfg, "connect")

    # ---------------- 动作 ----------------
    def _start_op(self, cfg, action):
        cid = cfg.get("id", "")
        if cid in self._ops and self._ops[cid].isRunning():
            self._log(cid, "该连接已有操作在执行中，忽略本次请求")
            return False
        worker = SmbConnectWorker(dict(cfg, action=action), parent=self)
        worker.log_message.connect(lambda m, c=cid: self._log(c, m))
        worker.op_done.connect(self._on_op_done)
        self._ops[cid] = worker
        worker.start()
        return True

    def connect_share(self, conn_id):
        """连接（映射盘符）"""
        cfg = self.config_manager.get_smb_connection(conn_id)
        if not cfg:
            return False
        if not (cfg.get("server_path", "") or "").strip().startswith("\\\\"):
            self._log(conn_id, "服务器路径无效，须以 \\\\ 开头（如 \\\\192.168.82.1\\ProjectWoking）")
            return False
        return self._start_op(cfg, "connect")

    def disconnect_share(self, conn_id):
        """断开（守门在 worker 内强制校验）"""
        cfg = self.config_manager.get_smb_connection(conn_id)
        if not cfg:
            return False
        return self._start_op(cfg, "disconnect")

    def _on_op_done(self, conn_id, action, ok, message):
        worker = self._ops.pop(conn_id, None)
        if worker:
            worker.deleteLater()
        cfg = self.config_manager.get_smb_connection(conn_id)
        if action == "connect":
            if ok:
                self._reconnect_attempts[conn_id] = 0
                new = STATUS_CONNECTED
            else:
                auto = bool(cfg and cfg.get("auto_reconnect", True))
                max_reconnect = int((cfg or {}).get("max_reconnect", 0))
                attempts = self._reconnect_attempts.get(conn_id, 0)
                new = STATUS_RECONNECTING if (auto and (not max_reconnect or attempts < max_reconnect)) \
                    else STATUS_ERROR
        else:  # disconnect
            new = STATUS_DISCONNECTED if ok else STATUS_ERROR
            if ok:
                self._reconnect_attempts[conn_id] = 0
        prev = self.status.get(conn_id)
        if new != prev:
            self.status[conn_id] = new
            self.status_changed.emit(conn_id, new)
        self.op_done.emit(conn_id, ok, message)

    def get_status(self, conn_id):
        return self.status.get(conn_id, STATUS_DISCONNECTED)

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
