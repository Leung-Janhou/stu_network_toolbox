# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""流量监控：每 30 秒查询一次当天已用流量，并按剩余百分比规则告警。

- 查询在独立 QThread 中执行，不阻塞 UI；
- 不静默登录、不保存密码，未登录时只显示状态并在状态变化时记一次日志；
- 告警规则放在 global.flow_alert_rules（剩余百分比，1–99，默认 20/10/5）；
- 同一「日期 + 在线账号 + 档位」每天只提醒一次，状态持久化到
  global.flow_alert_state，重启程序后不重复提醒；跨天或换账号自动重置。
"""
from datetime import datetime

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from config import FLOW_ALERT_RULES_DEFAULT
from net_auth.flow_query import (
    DEFAULT_FLOW_TIMEOUT,
    FlowNotAuthenticated,
    FlowQueryError,
    fetch_flow,
)

# 默认查询间隔（毫秒）
FLOW_POLL_INTERVAL_MS = 30 * 1000

# 每日时段提示：到点后 30 分钟内触发（程序在该时段内启动也能补发；同一事件每天仅一次）
TIME_REMINDER_GRACE_SECONDS = 30 * 60
TIME_REMINDER_TITLE = "流量时段提示"
DAILY_TIME_REMINDERS = (
    ("free_start", 23, 30, "今天已进入免费流量时段（至次日 06:30）"),
    ("free_end", 6, 30, "免费流量时段已结束，请重新登录"),
)


def normalize_rules(rules):
    """清洗告警规则：只保留 1–99 的整数，去重并保持输入顺序。"""
    out = []
    for rule in rules or []:
        try:
            value = int(rule)
        except (TypeError, ValueError):
            continue
        if 1 <= value <= 99 and value not in out:
            out.append(value)
    return out


def select_crossed_rules(rules, remaining_percent, fired):
    """返回本次新跨过的告警档位（按从高到低）；已提醒过的档位忽略。"""
    if remaining_percent is None:
        return []
    fired_set = {int(x) for x in (fired or []) if str(x).lstrip("-").isdigit()}
    return sorted(
        (r for r in normalize_rules(rules) if r not in fired_set and remaining_percent <= r),
        reverse=True,
    )


class _FetchThread(QThread):
    """一次流量查询的工作线程。"""

    done = Signal(dict)
    failed = Signal(str, bool)

    def __init__(self, timeout=DEFAULT_FLOW_TIMEOUT, allow_tls_fallback=True, parent=None):
        super().__init__(parent)
        self.timeout = timeout
        self.allow_tls_fallback = allow_tls_fallback

    def run(self):
        try:
            info = fetch_flow(
                timeout=self.timeout, allow_tls_fallback=self.allow_tls_fallback
            )
        except FlowNotAuthenticated as exc:
            self.failed.emit(str(exc), True)
        except FlowQueryError as exc:
            self.failed.emit(str(exc), False)
        except Exception as exc:  # noqa: BLE001 - 兜底，保证线程一定给出结果
            self.failed.emit(f"查询异常: {exc}", False)
        else:
            self.done.emit(info)


class FlowMonitor(QObject):
    """流量监控控制器（主线程 QTimer + 子线程查询）。

    信号:
        flow_updated(dict):        查询成功（含 updated_at）
        flow_failed(str, bool):    查询失败；bool 表示是否未登录
        query_started():           一轮查询开始（用于禁用刷新按钮）
        query_finished():          一轮查询结束（无论成功失败）
        log_message(str):          带时间戳的查询/告警日志（写入运行日志）
        linkage_log(str):          仅状态变化与告警（写入主页联动日志）
        alert_triggered(str, str): 告警标题、内容（用于托盘气泡）
    """

    flow_updated = Signal(dict)
    flow_failed = Signal(str, bool)
    query_started = Signal()
    query_finished = Signal()
    log_message = Signal(str)
    linkage_log = Signal(str)
    alert_triggered = Signal(str, str)

    def __init__(self, config_manager, parent=None,
                 interval_ms=FLOW_POLL_INTERVAL_MS,
                 timeout=DEFAULT_FLOW_TIMEOUT):
        super().__init__(parent)
        self.config_manager = config_manager
        self.interval_ms = max(1000, int(interval_ms))
        self.timeout = timeout
        self._thread = None
        self._stopping = False
        self._last_state = "unknown"  # unknown / ok / not_auth / error
        self._last_tls_fallback = None  # None / False / True，用于状态变化日志
        self._timer = QTimer(self)
        self._timer.setInterval(self.interval_ms)
        self._timer.timeout.connect(self._on_timer)
        # 每日时段提示使用独立定时器，不受手动刷新重置查询计时的影响
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(30 * 1000)
        self._reminder_timer.timeout.connect(self._check_time_reminders)

    # ---------------- 生命周期 ----------------
    def start(self):
        """启动定时查询，并立即查询一次。"""
        self._stopping = False
        self._timer.start(self.interval_ms)
        self._reminder_timer.start()
        self._check_time_reminders()
        QTimer.singleShot(0, self._start_query)

    def stop(self):
        """停止轮询并等待正在进行的查询结束。"""
        self._stopping = True
        self._timer.stop()
        self._reminder_timer.stop()
        thread = self._thread
        if thread is not None:
            if thread.isRunning():
                # 查询自身有 timeout；留出额外余量等待线程退出，避免销毁运行中的 QThread
                thread.wait((self.timeout + 3) * 1000)
            if not thread.isRunning():
                self._thread = None

    def set_interval_seconds(self, seconds):
        """更新自动查询间隔（秒，最小 10）；正在轮询时立即按新间隔重启计时。"""
        seconds = max(10, int(seconds))
        self.interval_ms = seconds * 1000
        if self._timer.isActive():
            self._timer.start(self.interval_ms)

    def refresh(self):
        """手动刷新：立即查询一次并重置 30 秒计时；已有查询进行中则忽略。"""
        if self._stopping:
            return
        if self._timer.isActive():
            self._timer.start(self.interval_ms)
        self._start_query()

    def _on_timer(self):
        self._start_query()

    # ---------------- 每日时段提示 ----------------
    def _check_time_reminders(self, now=None):
        """到点提示：23:30 免费流量时段开始，06:30 结束并请重新登录。

        到点后 TIME_REMINDER_GRACE_SECONDS 秒内允许触发（程序刚启动也能提示），
        同一日期同一事件只触发一次，状态持久化到 global.flow_time_reminder_state。
        """
        if self._stopping:
            return
        now = now or datetime.now()
        today = now.strftime("%Y-%m-%d")
        now_seconds = (
            now.hour * 3600 + now.minute * 60 + now.second
            + now.microsecond / 1_000_000
        )

        state = self.config_manager.get_global("flow_time_reminder_state", {}) or {}
        if not isinstance(state, dict) or state.get("date") != today:
            fired = set()
        else:
            raw_fired = state.get("fired") or []
            fired = (
                {str(x) for x in raw_fired}
                if isinstance(raw_fired, (list, tuple, set)) else set()
            )

        due = []
        for key, hour, minute, message in DAILY_TIME_REMINDERS:
            if key in fired:
                continue
            target = hour * 3600 + minute * 60
            if 0 <= now_seconds - target <= TIME_REMINDER_GRACE_SECONDS:
                due.append((key, message))
        if not due:
            return

        fired.update(key for key, _ in due)
        self.config_manager.set_global(
            "flow_time_reminder_state",
            {"date": today, "fired": sorted(fired)},
        )
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        for _, message in due:
            self.log_message.emit(f"[{ts}] [时段提示] {message}")
            self.linkage_log.emit(f"[时段提示] {message}")
            self.alert_triggered.emit(TIME_REMINDER_TITLE, message)

    # ---------------- 查询执行 ----------------
    def _start_query(self):
        if self._stopping or self._thread is not None:
            return
        # Linux 证书链不完整：默认允许校验失败后自动回退（设置页可关）
        allow_fallback = bool(
            self.config_manager.get_global("flow_tls_fallback", True)
        )
        thread = _FetchThread(self.timeout, allow_tls_fallback=allow_fallback)
        thread.done.connect(self._on_done)
        thread.failed.connect(self._on_failed)
        thread.finished.connect(self._on_thread_finished)
        self._thread = thread
        self.query_started.emit()
        thread.start()

    def _on_thread_finished(self):
        thread = self.sender()
        if thread is self._thread:
            self._thread = None
            thread.deleteLater()
            if not self._stopping:
                self.query_finished.emit()

    # ---------------- 结果处理 ----------------
    def _on_done(self, info):
        if self._stopping:
            return
        info = dict(info)
        now = datetime.now()
        info["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")

        self.flow_updated.emit(info)
        self._log_success(info, now)

        prev_state = self._last_state
        summary = self._summary(info)
        if prev_state == "unknown":
            self.linkage_log.emit(f"[流量] 查询正常：{summary}")
        elif prev_state != "ok":
            self.linkage_log.emit(f"[流量] 查询恢复：{summary}")
        self._last_state = "ok"

        self._log_tls_fallback(info)
        self._evaluate_alerts(info, now)

    def _log_tls_fallback(self, info):
        """TLS 回退状态变化时明确记录（每次回退查询本身已带标注）。"""
        fallback = bool(info.get("tls_fallback"))
        if fallback == self._last_tls_fallback:
            return
        self._last_tls_fallback = fallback
        if fallback:
            self.linkage_log.emit(
                "[流量] ⚠ 系统证书校验失败，本次查询已跳过证书校验（可在设置页关闭此回退）"
            )
        else:
            self.linkage_log.emit("[流量] 证书校验恢复正常")

    def _on_failed(self, message, not_authenticated):
        if self._stopping:
            return
        self.flow_failed.emit(message, not_authenticated)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(f"[{ts}] [流量] 查询失败：{message}")

        new_state = "not_auth" if not_authenticated else "error"
        if new_state != self._last_state:
            if not_authenticated:
                self.linkage_log.emit("[流量] 未登录，无法获取当天流量（等待校园网登录）")
            else:
                self.linkage_log.emit(f"[流量] 查询失败：{message}")
            self._last_state = new_state
        if self._last_tls_fallback is not False:
            self._last_tls_fallback = False

    def _log_success(self, info, now):
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(f"[{ts}] [流量] {self._summary(info)}")

    @staticmethod
    def _summary(info):
        name = info.get("username") or "未知账号"
        used = info.get("used_raw") or "?"
        quota = info.get("quota_raw") or "未知"
        remaining_pct = info.get("remaining_percent")
        tail = f"，剩余 {remaining_pct:.1f}%" if remaining_pct is not None else ""
        mark = "（已跳过证书校验）" if info.get("tls_fallback") else ""
        return f"{name}：当天已用 {used} / 日流量额 {quota}{tail}{mark}"

    # ---------------- 告警 ----------------
    def _evaluate_alerts(self, info, now):
        if not self.config_manager.get_global("flow_alert_enabled", True):
            return
        remaining_pct = info.get("remaining_percent")
        if remaining_pct is None:
            return

        rules = normalize_rules(
            self.config_manager.get_global(
                "flow_alert_rules", FLOW_ALERT_RULES_DEFAULT
            )
        )
        if not rules:
            return

        today = now.strftime("%Y-%m-%d")
        account = info.get("username") or "(未知账号)"
        state = self.config_manager.get_global("flow_alert_state", {}) or {}
        if not isinstance(state, dict) or state.get("date") != today:
            by_account = {}
        else:
            raw_by_account = state.get("by_account") or {}
            by_account = dict(raw_by_account) if isinstance(raw_by_account, dict) else {}

        fired = {
            int(x) for x in (by_account.get(account) or [])
            if str(x).lstrip("-").isdigit()
        }
        crossed = select_crossed_rules(rules, remaining_pct, fired)
        if not crossed:
            return

        by_account[account] = sorted(fired | set(crossed), reverse=True)
        self.config_manager.set_global(
            "flow_alert_state",
            {"date": today, "by_account": by_account},
        )

        msg = self._alert_message(info, crossed)
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(f"[{ts}] [流量告警] {msg}")
        self.linkage_log.emit(f"[流量告警] {msg}")
        self.alert_triggered.emit("流量告警", msg)

    @staticmethod
    def _alert_message(info, crossed):
        name = info.get("username") or "未知账号"
        remaining_pct = info.get("remaining_percent")
        remaining_mb = info.get("remaining_mb")
        if remaining_mb is not None and remaining_mb < 0:
            remain_text = f"已超额 {abs(remaining_mb) / 1024:.3f} G"
        elif remaining_mb is not None:
            remain_text = (
                f"{remaining_mb / 1024:.3f} G" if remaining_mb >= 1024
                else f"{remaining_mb:.1f} M"
            )
        else:
            remain_text = "未知"
        thresholds = "、".join(f"{r}%" for r in crossed)
        return (
            f"{name}：当天剩余 {remaining_pct:.1f}%（{remain_text}），"
            f"已跨过提醒档位：{thresholds}"
        )
