# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""认证工作线程：发送 HTTP 登录/登出请求

移植自 stu_net_authenticator/auth_worker.py，调整为支持统一的 ConfigManager
（账号的 password 字段已统一为 "b64:" 前缀 + base64 编码）。
"""
import time
import urllib.request
import urllib.parse
import urllib.error

from PySide6.QtCore import QThread, Signal

from config import decode_password


# 认证状态常量
STATUS_IDLE = "idle"
STATUS_AUTHENTICATING = "authenticating"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
# v1.0.2 新增状态：用户已在线（视为已认证）/ 被冻结（不重试）
STATUS_ALREADY_ONLINE = "already_online"   # 用户已在线，不需要再次认证 → 视为已认证
STATUS_FROZEN = "frozen"                   # 用户被冻结，不重试，等待解冻


def _resolve_password(account):
    """从账号配置解析出明文密码"""
    pwd = account.get("password", "")
    if pwd.startswith("b64:"):
        return decode_password(pwd[4:])
    return pwd


def do_login(account, timeout=10):
    """执行登录请求

    account: 账号配置 dict
    返回: (success: bool, message: str, status: str)
        status 取值：
            STATUS_SUCCESS         - 登录成功
            STATUS_ALREADY_ONLINE  - 用户已在线（视为已认证，不重试）
            STATUS_FROZEN          - 用户被冻结（不重试，等待解冻）
            STATUS_FAILED          - 普通失败（可重试）
    """
    login_url = account.get("login_url", "")
    username = account.get("username", "")
    password = _resolve_password(account)
    remember = account.get("remember_pwd", "0")
    # remember 字段统一为字符串
    if not isinstance(remember, str):
        remember = "1" if remember else "0"

    if not login_url or not username or not password:
        return False, "账号配置不完整（URL/用户名/密码缺失）", STATUS_FAILED

    data = urllib.parse.urlencode({
        "opr": "pwdLogin",
        "userName": username,
        "pwd": password,
        "rememberPwd": str(remember),
    }).encode("utf-8")

    req = urllib.request.Request(
        login_url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            # 汕头大学 Portal 通常返回 JSON
            if '"success"' in body or "'success'" in body:
                if "true" in body.lower():
                    return True, "登录成功", STATUS_SUCCESS
                # v1.0.2：识别特殊响应
                # 1. "用户已在线，不需要再次认证" → 视为已认证，不重试
                if "用户已在线" in body or "不需要再次认证" in body:
                    return True, "用户已在线，不需要再次认证", STATUS_ALREADY_ONLINE
                # 2. "用户 XXX 被冻结" / "冻结剩余 XX 秒" → 不重试，等待解冻
                if "被冻结" in body or "冻结剩余" in body:
                    # 提取冻结剩余时间（如果有）
                    import re
                    m = re.search(r"冻结剩余\s*(\d+)\s*s", body)
                    if m:
                        return False, f"用户已被冻结，剩余 {m.group(1)} 秒", STATUS_FROZEN
                    return False, "用户已被冻结，请稍后再试", STATUS_FROZEN
                # 其他拒绝原因：普通失败，可重试
                return False, f"服务器拒绝: {body[:200]}", STATUS_FAILED
            # 某些情况返回 HTML 或空
            if resp.status == 200:
                return True, "登录请求已发送（HTTP 200）", STATUS_SUCCESS
            return False, f"HTTP {resp.status}: {body[:200]}", STATUS_FAILED
    except urllib.error.URLError as e:
        return False, f"网络错误: {e.reason}", STATUS_FAILED
    except Exception as e:
        return False, f"登录异常: {e}", STATUS_FAILED


def do_logout(account, timeout=10):
    """执行登出请求"""
    logout_url = account.get("logout_url", "") or account.get("login_url", "")
    if not logout_url:
        return False, "未配置登出 URL"

    data = urllib.parse.urlencode({"opr": "logout"}).encode("utf-8")
    req = urllib.request.Request(
        logout_url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, "登出请求已发送"
    except urllib.error.URLError as e:
        return False, f"登出网络错误: {e.reason}"
    except Exception as e:
        return False, f"登出异常: {e}"


class AuthWorker(QThread):
    """认证工作线程

    信号:
        status_changed(str, str): account_id, status
        log_message(str, str):    account_id, message
        auth_result(bool, str):   登录结果（成功与否，消息）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    auth_result = Signal(bool, str)

    def __init__(self, account, retry_times=3, retry_interval=5, parent=None):
        super().__init__(parent)
        self.account = account
        self.account_id = account.get("id", "")
        self.retry_times = max(1, int(retry_times))
        self.retry_interval = max(1, int(retry_interval))
        self._cancel = False

    def cancel(self):
        """取消正在进行的登录"""
        self._cancel = True

    def log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(self.account_id, f"[{ts}] {msg}")

    def run(self):
        """执行登录（带重试）

        v1.0.2：识别 STATUS_ALREADY_ONLINE（视为已认证，立即成功，不重试）
                       STATUS_FROZEN（不重试，直接返回失败）
        """
        self._cancel = False
        self.status_changed.emit(self.account_id, STATUS_AUTHENTICATING)
        name = self.account.get("name", "未命名")
        self.log(f"[登录] 正在使用账号 '{name}' 进行认证...")

        last_msg = ""
        for attempt in range(1, self.retry_times + 1):
            if self._cancel:
                self.log("[登录] 已取消")
                self.status_changed.emit(self.account_id, STATUS_IDLE)
                self.auth_result.emit(False, "已取消")
                return

            self.log(f"[登录] 第 {attempt}/{self.retry_times} 次尝试")
            success, msg, status = do_login(self.account)
            last_msg = msg

            if success:
                # v1.0.2：STATUS_ALREADY_ONLINE 视为已认证
                if status == STATUS_ALREADY_ONLINE:
                    self.log(f"[登录] ✓ {msg}（视为已认证）")
                    self.status_changed.emit(self.account_id, STATUS_SUCCESS)
                    self.auth_result.emit(True, msg)
                    return
                # 普通成功
                self.log(f"[登录] ✓ {msg}")
                self.status_changed.emit(self.account_id, STATUS_SUCCESS)
                self.auth_result.emit(True, msg)
                return
            else:
                self.log(f"[登录] ✗ {msg}")
                # v1.0.2：被冻结不重试
                if status == STATUS_FROZEN:
                    self.log(f"[登录] 用户被冻结，不重试，等待解冻")
                    self.status_changed.emit(self.account_id, STATUS_FROZEN)
                    self.auth_result.emit(False, msg)
                    return
                # 普通失败：继续重试
                if attempt < self.retry_times:
                    self.log(f"[登录] {self.retry_interval} 秒后重试...")
                    for _ in range(self.retry_interval):
                        if self._cancel:
                            break
                        time.sleep(1)

        # 全部失败
        self.log(f"[登录] ✗ 全部 {self.retry_times} 次尝试均失败: {last_msg}")
        self.status_changed.emit(self.account_id, STATUS_FAILED)
        self.auth_result.emit(False, last_msg)


class LogoutWorker(QThread):
    """登出工作线程"""

    log_message = Signal(str, str)
    status_changed = Signal(str, str)
    logout_result = Signal(bool, str)

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        self.account_id = account.get("id", "")

    def log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(self.account_id, f"[{ts}] {msg}")

    def run(self):
        self.status_changed.emit(self.account_id, STATUS_IDLE)
        self.log("[登出] 正在登出...")
        success, msg = do_logout(self.account)
        if success:
            self.log(f"[登出] ✓ {msg}")
            self.status_changed.emit(self.account_id, STATUS_IDLE)
        else:
            self.log(f"[登出] ✗ {msg}")
            self.status_changed.emit(self.account_id, STATUS_FAILED)
        self.logout_result.emit(success, msg)
