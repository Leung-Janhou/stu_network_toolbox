# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""网络状态检测模块

移植自 stu_net_authenticator/net_monitor.py，并按整合规范添加 NetMonitor(QThread)。
"""
import socket
import time
import urllib.request
import urllib.error

from PySide6.QtCore import QThread, Signal


def is_internet_online(host="223.5.5.5", port=53, timeout=3):
    """检测外网连通性（通过 TCP 连接阿里 DNS）

    返回: True 表示可访问外网
    """
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except (socket.timeout, OSError):
        return False


def is_portal_reachable(account, timeout=5):
    """检测认证服务器是否可达"""
    check_url = account.get("check_url", "")
    if not check_url:
        check_url = account.get("login_url", "")
    if not check_url:
        return False
    try:
        req = urllib.request.Request(check_url, method="HEAD")
        urllib.request.urlopen(req, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        # HTTP 错误（如 404）说明服务器可达，只是路径问题
        return True
    except (urllib.error.URLError, socket.timeout, OSError):
        return False


def check_network(account):
    """综合网络检测

    返回: (is_online: bool, detail: str)
    """
    if is_internet_online():
        return True, "外网连通"
    if is_portal_reachable(account):
        return False, "未认证（认证服务器可达）"
    return False, "网络不可用"


class NetMonitor(QThread):
    """网络监控线程：定期检测网络连通性

    信号:
        online_status_changed(bool): 在线状态变化时触发
        log_message(str):            日志消息
    """

    online_status_changed = Signal(bool)
    log_message = Signal(str)

    def __init__(self, account=None, interval=60, parent=None):
        super().__init__(parent)
        self.account = account
        self.interval = max(5, int(interval))
        self._stop_flag = False
        self._last_online = None

    def set_account(self, account):
        self.account = account

    def set_interval(self, interval):
        self.interval = max(5, int(interval))

    def stop(self):
        """请求停止监控"""
        self._stop_flag = True

    def log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(f"[{ts}] {msg}")

    def run(self):
        """线程主循环：定期检测网络"""
        self._stop_flag = False
        self.log("[网络监控] 已启动")
        while not self._stop_flag:
            online = False
            detail = ""
            try:
                if self.account:
                    online, detail = check_network(self.account)
                else:
                    online = is_internet_online()
                    detail = "外网连通" if online else "网络不可用"
            except Exception as e:
                detail = f"检测异常: {e}"
                online = False

            # 状态变化时发信号
            if self._last_online is None or online != self._last_online:
                if self._last_online is not None:
                    if online:
                        self.log(f"[网络监控] 网络已恢复: {detail}")
                    else:
                        self.log(f"[网络监控] 检测到断线: {detail}")
                self._last_online = online
                self.online_status_changed.emit(online)
            elif self._last_online is None:
                self._last_online = online

            # 分段 sleep 以便及时响应停止
            slept = 0
            while slept < self.interval and not self._stop_flag:
                time.sleep(1)
                slept += 1

        self.log("[网络监控] 已停止")
