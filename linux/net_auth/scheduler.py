# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""定时调度器：多时间点触发、跨天处理、网络监控、断线重连

移植自 stu_net_authenticator/scheduler.py，调整为统一的 ConfigManager。
调度参数存放在 config["global"] 中（前缀 schedule_）。
"""
import time
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal, QThread

from net_auth.auth_worker import AuthWorker, LogoutWorker, STATUS_SUCCESS, STATUS_FAILED
from net_auth.net_monitor import check_network


class AuthScheduler(QObject):
    """定时调度器

    功能:
    1. 每日定时登录（支持多个时间点）
    2. 周期性网络检测（断线自动重连）
    3. 程序启动时自动登录
    4. 休眠唤醒后触发检测

    信号:
        status_changed(str, str): account_id, status
        log_message(str, str):    account_id, message
        auth_result(bool, str):   认证结果（成功与否，消息）
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)
    auth_result = Signal(bool, str)

    def __init__(self, config_manager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.current_worker = None
        self.logout_worker = None
        self.is_running = False
        # 记录今天已触发的时间点（避免同一时间点重复触发）
        self.today_triggered = set()
        self.last_check_date = datetime.now().strftime("%Y-%m-%d")
        # 上次网络检测结果
        self.last_online = None
        # 用户是否刚刚主动登出：为 True 时，流量查询失败不自动触发登录
        self.manual_logout = False
        # 主定时器：每分钟检查一次时间点
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self._check_schedule)
        # 网络检测定时器
        self.net_timer = QTimer(self)
        self.net_timer.timeout.connect(self._check_network)
        # 网络检测子线程引用
        self.net_thread = None

    # ---------------- 生命周期 ----------------
    def start(self):
        """启动调度器"""
        if self.is_running:
            return
        self.is_running = True
        self._log("[调度器] 已启动")

        # 启动定时检查（每 30 秒检查一次是否到达触发时间）
        self.schedule_timer.start(30 * 1000)

        # 启动网络检测
        check_interval = self.config_manager.get_global("schedule_check_interval", 60)
        self.net_timer.start(check_interval * 1000)

        # 程序启动时自动登录
        if self.config_manager.get_global("schedule_login_on_launch", True):
            self._log("[调度器] 程序启动，触发自动登录")
            QTimer.singleShot(2000, self.login_now)  # 延迟 2 秒避免启动冲突

    def stop(self):
        """停止调度器"""
        self.is_running = False
        self.schedule_timer.stop()
        self.net_timer.stop()
        if self.current_worker and self.current_worker.isRunning():
            self.current_worker.cancel()
            self.current_worker.wait(3000)
        if self.logout_worker and self.logout_worker.isRunning():
            self.logout_worker.wait(3000)
        self._log("[调度器] 已停止")

    # ---------------- 账号管理 ----------------
    def set_account(self, account):
        """设置当前激活账号"""
        if account and account.get("id"):
            self.config_manager.set_active_account(account["id"])

    # ---------------- 定时时间点管理 ----------------
    def get_schedule_times(self):
        return list(self.config_manager.get_global("schedule_times", ["06:31"]))

    def add_schedule_time(self, time_str):
        """添加定时时间点（HH:MM）"""
        times = self.get_schedule_times()
        if time_str not in times:
            times.append(time_str)
            times.sort()
            self.config_manager.set_global("schedule_times", times)

    def remove_schedule_time(self, time_str):
        times = self.get_schedule_times()
        if time_str in times:
            times.remove(time_str)
            self.config_manager.set_global("schedule_times", times)

    # ---------------- 触发登录/登出 ----------------
    def login_now(self):
        """手动/自动触发登录"""
        # 任何登录触发（手动/定时/断线重连/流量失败补救）都解除手动登出抑制
        self.manual_logout = False
        # 取带解码密码的账号副本
        account = self.config_manager.get_active_account(decoded=True)
        if not account:
            self._log("[登录] 无激活账号，请先配置并选择一个账号")
            self.auth_result.emit(False, "无激活账号")
            return
        if not account.get("enabled", True):
            self._log(f"[登录] 账号 '{account.get('name')}' 已禁用")
            self.auth_result.emit(False, "账号已禁用")
            return

        # 若已有登录任务在跑，先取消
        if self.current_worker and self.current_worker.isRunning():
            self.current_worker.cancel()
            self.current_worker.wait(2000)

        retry_times = self.config_manager.get_global("schedule_retry_times", 3)
        retry_interval = self.config_manager.get_global("schedule_retry_interval", 5)

        self.current_worker = AuthWorker(account, retry_times, retry_interval)
        self.current_worker.status_changed.connect(self._on_status_changed)
        self.current_worker.log_message.connect(self._on_log_message)
        self.current_worker.auth_result.connect(self._on_auth_result)
        self.current_worker.start()

    def logout_now(self):
        """触发登出"""
        # 主动登出后，即使流量查询失败也不要自动重新登录
        self.manual_logout = True
        account = self.config_manager.get_active_account(decoded=True)
        if not account:
            self._log("[登出] 无激活账号")
            return

        if self.logout_worker and self.logout_worker.isRunning():
            return

        self.logout_worker = LogoutWorker(account)
        self.logout_worker.log_message.connect(self._on_log_message)
        self.logout_worker.status_changed.connect(self._on_status_changed)
        self.logout_worker.start()

    # ---------------- 信号回调 ----------------
    def _on_status_changed(self, account_id, status):
        self.status_changed.emit(account_id, status)

    def _on_log_message(self, account_id, message):
        self.log_message.emit(account_id, message)

    def _on_auth_result(self, success, msg):
        """认证结果回调"""
        if success:
            self.last_online = True
            self._log(f"[结果] 认证成功: {msg}")
        else:
            self.last_online = False
            self._log(f"[结果] 认证失败: {msg}")
        # 转发给外部（主窗口联动）
        self.auth_result.emit(success, msg)

    # ---------------- 内部方法 ----------------
    def _log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit("", f"[{ts}] {msg}")

    def _check_schedule(self):
        """定时检查是否到达触发时间点"""
        if not self.is_running:
            return
        if not self.config_manager.get_global("schedule_enabled", True):
            return

        now = datetime.now()
        today = now.strftime("%Y-%m-%d")

        # 跨天重置：日期变更时清空已触发记录
        if today != self.last_check_date:
            self.today_triggered.clear()
            self.last_check_date = today
            self._log(f"[调度器] 新的一天 {today}，重置定时记录")

        times = self.get_schedule_times()
        current_time = now.strftime("%H:%M")

        for t in times:
            # 精确匹配或过去 1 分钟内未触发过
            if current_time == t and t not in self.today_triggered:
                self.today_triggered.add(t)
                self._log(f"[调度器] 到达定时时间 {t}，触发登录")
                self.login_now()
                break

    def _check_network(self):
        """周期性网络检测，断线自动重连"""
        if not self.is_running:
            return
        if not self.config_manager.get_global("schedule_auto_reconnect", True):
            return

        # 如果正在登录，跳过本次检测
        if self.current_worker and self.current_worker.isRunning():
            return

        account = self.config_manager.get_active_account(decoded=True)
        if not account:
            return

        # 在子线程中检测网络（避免阻塞 UI）
        class NetCheckThread(QThread):
            result = Signal(bool, str)

            def __init__(self, acc):
                super().__init__()
                self.acc = acc

            def run(self):
                online, detail = check_network(self.acc)
                self.result.emit(online, detail)

        self.net_thread = NetCheckThread(account)
        self.net_thread.result.connect(self._on_net_check_result)
        self.net_thread.start()

    def _on_net_check_result(self, online, detail):
        """网络检测结果回调"""
        if self.last_online is None:
            self.last_online = online
            self._log(f"[网络] 初始状态: {detail}")
            return

        if online and not self.last_online:
            self._log(f"[网络] 网络已恢复: {detail}")
            self.last_online = True
        elif not online and self.last_online:
            self._log(f"[网络] 检测到断线: {detail}，触发自动重连")
            self.last_online = False
            self.login_now()

    def on_system_resume(self):
        """系统从休眠唤醒后调用"""
        self._log("[调度器] 检测到系统唤醒，触发网络检测")
        # 重置上次状态，强制重新检测
        self.last_online = None
        # 延迟 3 秒后触发（等待网络适配器就绪）
        QTimer.singleShot(3000, self._check_network)
