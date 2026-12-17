# -*- coding: utf-8 -*-
"""流量查询/解析/告警的离线单测（不联网、不使用真实账号）。Linux 版含 TLS 回退用例。"""
import os
import ssl
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from net_auth.flow_query import (  # noqa: E402
    FlowNotAuthenticated,
    FlowParseError,
    FlowQueryError,
    _to_mb,
    build_flow_info,
    decode_response,
    fetch_flow,
    parse_flux_fields,
    parse_flux_html,
)
from net_auth.flow_monitor import (  # noqa: E402
    FlowMonitor,
    normalize_rules,
    select_crossed_rules,
)

SAMPLE_HTML = """<table width="100%" border="0" cellpadding="3" cellspacing="1" bgcolor="#edeeee">
<tr><td>用户名称：</td><td>testuser</td></tr>
<tr><td>日流量额：</td><td>6G</td></tr>
<tr><td>当天流量：</td><td>4.02068G</td></tr>
<tr><td>过期时间：</td><td>永不过期</td></tr>
<tr><td>帐号状态：</td><td>正常</td></tr>
<tr><td colspan=2></td></tr>
</table>"""


class FlowParseTest(unittest.TestCase):
    def test_sample_html(self):
        info = parse_flux_html(SAMPLE_HTML)
        self.assertEqual(info["username"], "testuser")
        self.assertEqual(info["quota_raw"], "6G")
        self.assertEqual(info["quota_mb"], 6144.0)
        self.assertEqual(info["used_raw"], "4.02068G")
        self.assertEqual(info["used_mb"], 4117.18)
        self.assertEqual(info["remaining_mb"], 2026.82)
        self.assertEqual(info["used_percent"], 67.01)
        self.assertEqual(info["remaining_percent"], 32.99)
        self.assertEqual(info["expiration"], "永不过期")
        self.assertEqual(info["status"], "正常")

    def test_units(self):
        self.assertAlmostEqual(_to_mb("512M"), 512.0)
        self.assertAlmostEqual(_to_mb("1024M"), 1024.0)
        self.assertAlmostEqual(_to_mb("1.5g"), 1536.0)
        self.assertAlmostEqual(_to_mb("2K"), 2.0 / 1024)
        self.assertAlmostEqual(_to_mb("1T"), 1024.0 * 1024)
        self.assertIsNone(_to_mb(""))
        self.assertIsNone(_to_mb("abc"))

    def test_megabyte_sample(self):
        html = (
            "<table><tr><td>用户名称：</td><td>u</td></tr>"
            "<tr><td>日流量额：</td><td>1024M</td></tr>"
            "<tr><td>当天流量：</td><td>512M</td></tr></table>"
        )
        info = parse_flux_html(html)
        self.assertEqual(info["quota_mb"], 1024.0)
        self.assertEqual(info["used_mb"], 512.0)
        self.assertEqual(info["remaining_mb"], 512.0)
        self.assertEqual(info["used_percent"], 50.0)
        self.assertEqual(info["remaining_percent"], 50.0)

    def test_over_quota(self):
        html = (
            "<table><tr><td>用户名称：</td><td>u</td></tr>"
            "<tr><td>日流量额：</td><td>100M</td></tr>"
            "<tr><td>当天流量：</td><td>150M</td></tr></table>"
        )
        info = parse_flux_html(html)
        self.assertEqual(info["remaining_mb"], -50.0)
        self.assertEqual(info["used_percent"], 150.0)
        self.assertEqual(info["remaining_percent"], -50.0)

    def test_missing_quota(self):
        html = (
            "<table><tr><td>用户名称：</td><td>u</td></tr>"
            "<tr><td>当天流量：</td><td>10M</td></tr></table>"
        )
        info = parse_flux_html(html)
        self.assertIsNone(info["quota_mb"])
        self.assertIsNone(info["remaining_mb"])
        self.assertIsNone(info["used_percent"])
        self.assertIsNone(info["remaining_percent"])
        self.assertEqual(info["used_mb"], 10.0)

    def test_zero_quota(self):
        html = (
            "<table><tr><td>用户名称：</td><td>u</td></tr>"
            "<tr><td>日流量额：</td><td>0M</td></tr>"
            "<tr><td>当天流量：</td><td>10M</td></tr></table>"
        )
        info = parse_flux_html(html)
        self.assertIsNone(info["quota_mb"])
        self.assertIsNone(info["remaining_mb"])

    def test_not_authenticated(self):
        with self.assertRaises(FlowNotAuthenticated):
            parse_flux_html("错误信息：临时用户和未登录用户不能查看流量信息！")

    def test_empty_or_unexpected(self):
        with self.assertRaises(FlowParseError):
            parse_flux_html("")
        with self.assertRaises(FlowParseError):
            parse_flux_html("<html>oops</html>")

    def test_unparseable_used(self):
        html = (
            "<table><tr><td>用户名称：</td><td>u</td></tr>"
            "<tr><td>日流量额：</td><td>1G</td></tr>"
            "<tr><td>当天流量：</td><td>N/A</td></tr></table>"
        )
        with self.assertRaises(FlowParseError):
            parse_flux_html(html)

    def test_html_entity_and_whitespace(self):
        html = (
            "<table><tr><td> 用户名称 ： </td><td> a&amp;b </td></tr>"
            "<tr><td>当天流量:</td><td><b>1.5G</b></td></tr></table>"
        )
        fields = parse_flux_fields(html)
        self.assertEqual(fields["用户名称"], "a&b")
        info = build_flow_info(fields)
        self.assertEqual(info["username"], "a&b")
        self.assertEqual(info["used_mb"], 1536.0)

    def test_gbk_response_decoded(self):
        raw = SAMPLE_HTML.encode("gb18030")
        text = decode_response(raw, "text/html")
        info = parse_flux_html(text)
        self.assertEqual(info["username"], "testuser")
        self.assertEqual(info["used_mb"], 4117.18)

    def test_gbk_login_error_detected_as_not_authenticated(self):
        raw = "错误信息：登录异常，请重新登录".encode("gb18030")
        text = decode_response(raw, "text/html; charset=gbk")
        self.assertIn("请重新登录", text)
        with self.assertRaises(FlowNotAuthenticated) as ctx:
            parse_flux_html(text)
        self.assertIn("请重新登录", str(ctx.exception))

    def test_unknown_encoding_falls_back_without_crash(self):
        raw = b"\xff\xfe\xfa"
        text = decode_response(raw, "text/html")
        self.assertIsInstance(text, str)


class FlowFetchTest(unittest.TestCase):
    """验证 fetch_flow 的响应字节解码路径（mock urlopen，不联网）。"""

    class _FakeResp:
        def __init__(self, raw, content_type):
            self.status = 200
            self.headers = {"Content-Type": content_type}
            self._raw = raw

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def test_fetch_gbk_error_page(self):
        from unittest.mock import patch

        raw = "错误信息：登录异常，请重新登录".encode("gb18030")
        resp = self._FakeResp(raw, "text/html; charset=gbk")
        with patch("net_auth.flow_query.urllib.request.urlopen", return_value=resp):
            with self.assertRaises(FlowNotAuthenticated) as ctx:
                fetch_flow()
        self.assertIn("请重新登录", str(ctx.exception))

    def test_fetch_gbk_success_page(self):
        from unittest.mock import patch

        raw = SAMPLE_HTML.encode("gb18030")
        resp = self._FakeResp(raw, "text/html")
        with patch("net_auth.flow_query.urllib.request.urlopen", return_value=resp):
            info = fetch_flow()
        self.assertEqual(info["username"], "testuser")
        self.assertEqual(info["used_mb"], 4117.18)


class FlowTlsFallbackTest(unittest.TestCase):
    """Linux 专属：证书校验失败自动回退跳过校验重试一次。"""

    class _FakeResp:
        def __init__(self, raw, content_type="text/html"):
            self.status = 200
            self.headers = {"Content-Type": content_type}
            self._raw = raw

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    @staticmethod
    def _cert_error_urlopen():
        """首次调用抛证书校验失败的 URLError 的 urlopen 替身。"""
        import urllib.error

        calls = []

        def urlopen(req, timeout=None, context=None):
            calls.append(req)
            if len(calls) == 1:
                reason = ssl.SSLCertVerificationError(
                    "CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate"
                )
                raise urllib.error.URLError(reason) from reason
            return FlowTlsFallbackTest._FakeResp(SAMPLE_HTML.encode())

        return urlopen, calls

    def test_fallback_retries_unverified_and_marks_flag(self):
        from unittest.mock import patch

        urlopen, calls = self._cert_error_urlopen()
        with patch("net_auth.flow_query.urllib.request.urlopen", side_effect=urlopen):
            info = fetch_flow(timeout=1, allow_tls_fallback=True)
        self.assertEqual(len(calls), 2)  # 第一次失败 + 回退重试
        self.assertTrue(info.get("tls_fallback"))
        self.assertEqual(info["username"], "testuser")

    def test_fallback_disabled_raises(self):
        from unittest.mock import patch

        urlopen, _ = self._cert_error_urlopen()
        with patch("net_auth.flow_query.urllib.request.urlopen", side_effect=urlopen):
            with self.assertRaises(FlowQueryError):
                fetch_flow(timeout=1, allow_tls_fallback=False)

    def test_non_cert_error_no_fallback(self):
        from unittest.mock import patch

        calls = []

        def urlopen(req, timeout=None):
            calls.append(req)
            import urllib.error
            raise urllib.error.URLError("connection refused")

        with patch("net_auth.flow_query.urllib.request.urlopen", side_effect=urlopen):
            with self.assertRaises(FlowQueryError):
                fetch_flow(timeout=1, allow_tls_fallback=True)
        self.assertEqual(len(calls), 1)  # 非证书错误不重试

    def test_monitor_reads_tls_fallback_config(self):
        from unittest.mock import MagicMock, patch

        for flag in (False, True):
            cfg = _FakeConfig()
            cfg.data["flow_tls_fallback"] = flag
            monitor = FlowMonitor(cfg, interval_ms=60000)
            with patch("net_auth.flow_monitor._FetchThread") as thread_cls:
                thread_cls.return_value = MagicMock()
                monitor._start_query()
                self.assertTrue(thread_cls.called)
                kwargs = thread_cls.call_args.kwargs
                self.assertEqual(
                    kwargs.get("allow_tls_fallback"),
                    flag,
                    f"flow_tls_fallback={flag} 未正确传给查询线程",
                )
            monitor._thread = None  # MagicMock，直接清理引用
            monitor.stop()


class FlowAlertRuleTest(unittest.TestCase):
    def test_normalize_rules(self):
        self.assertEqual(
            normalize_rules([20, "10", "x", 20, 0, 100, 5, None]), [20, 10, 5]
        )
        self.assertEqual(normalize_rules(None), [])

    def test_select_crossed_rules(self):
        rules = [20, 10, 5]
        self.assertEqual(select_crossed_rules(rules, 25, []), [])
        self.assertEqual(select_crossed_rules(rules, 20, []), [20])
        self.assertEqual(select_crossed_rules(rules, 18, []), [20])
        self.assertEqual(select_crossed_rules(rules, 10, [20]), [10])
        self.assertEqual(select_crossed_rules(rules, 4, []), [20, 10, 5])
        self.assertEqual(select_crossed_rules(rules, 4, [20, 10]), [5])
        self.assertEqual(select_crossed_rules(rules, 4, [20, 10, 5]), [])
        self.assertEqual(select_crossed_rules(rules, None, []), [])


class _FakeConfig:
    def __init__(self):
        self.data = {
            "flow_alert_enabled": True,
            "flow_alert_rules": [20, 10, 5],
            # 避免查询链路测试恰好在 23:30 / 06:30 附近运行时触发真实时段提示
            "flow_time_reminder_state": {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "fired": ["free_start", "free_end"],
            },
        }

    def get_global(self, key=None, default=None):
        return self.data.get(key, default)

    def set_global(self, key, value):
        self.data[key] = value


class FlowMonitorQueryTest(unittest.TestCase):
    """用 mock 替换网络请求，验证 QThread/信号链路（不联网）。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_success_round(self):
        from unittest.mock import patch
        from PySide6.QtCore import QEventLoop, QTimer

        cfg = _FakeConfig()
        monitor = FlowMonitor(cfg, interval_ms=60000)
        updates, finished, logs = [], [], []
        monitor.flow_updated.connect(updates.append)
        monitor.log_message.connect(logs.append)
        monitor.query_finished.connect(lambda: finished.append(True))

        info = {
            "username": "testuser",
            "used_raw": "1G",
            "used_mb": 1024.0,
            "quota_raw": "4G",
            "quota_mb": 4096.0,
            "remaining_mb": 3072.0,
            "used_percent": 25.0,
            "remaining_percent": 75.0,
            "expiration": "永不过期",
            "status": "正常",
        }
        loop = QEventLoop()
        monitor.query_finished.connect(loop.quit)
        QTimer.singleShot(3000, loop.quit)
        with patch("net_auth.flow_monitor.fetch_flow", return_value=info):
            monitor.start()
            loop.exec()
        monitor.stop()

        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["username"], "testuser")
        self.assertTrue(updates[0]["updated_at"])
        self.assertEqual(finished, [True])
        self.assertTrue(any("当天已用 1G" in line for line in logs))
        self.assertEqual(cfg.data.get("flow_alert_state"), None)  # 75% 剩余不触发告警

    def test_set_interval_seconds(self):
        cfg = _FakeConfig()
        monitor = FlowMonitor(cfg, interval_ms=60000)
        self.assertEqual(monitor.interval_ms, 60000)
        monitor.set_interval_seconds(15)
        self.assertEqual(monitor.interval_ms, 15000)
        monitor.set_interval_seconds(5)  # 低于 10 秒时抬到下限
        self.assertEqual(monitor.interval_ms, 10000)

    def test_not_authenticated_round(self):
        from unittest.mock import patch
        from PySide6.QtCore import QEventLoop, QTimer
        from net_auth.flow_query import FlowNotAuthenticated

        cfg = _FakeConfig()
        monitor = FlowMonitor(cfg, interval_ms=60000)
        failures, finished, linkage = [], [], []
        monitor.flow_failed.connect(lambda msg, need_auth: failures.append((msg, need_auth)))
        monitor.linkage_log.connect(linkage.append)
        monitor.query_finished.connect(lambda: finished.append(True))

        loop = QEventLoop()
        monitor.query_finished.connect(loop.quit)
        QTimer.singleShot(3000, loop.quit)
        with patch(
            "net_auth.flow_monitor.fetch_flow",
            side_effect=FlowNotAuthenticated("未登录，无法获取当天流量"),
        ):
            monitor.start()
            loop.exec()

        # 再触发一次同样失败，应只允许一次主日志状态变化
        loop2 = QEventLoop()
        monitor.query_finished.connect(loop2.quit)
        QTimer.singleShot(3000, loop2.quit)
        with patch(
            "net_auth.flow_monitor.fetch_flow",
            side_effect=FlowNotAuthenticated("未登录，无法获取当天流量"),
        ):
            monitor.refresh()
            loop2.exec()
        monitor.stop()

        self.assertEqual(len(failures), 2)
        self.assertTrue(all(flag for _, flag in failures))
        self.assertEqual(finished, [True, True])
        self.assertEqual(len(linkage), 1)
        self.assertIn("未登录", linkage[0])


class SchedulerManualLogoutFlagTest(unittest.TestCase):
    """登出抑制标志：主动登出后流量失败不自动登录，任何 login_now 重新启用。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_manual_logout_flag(self):
        from net_auth.scheduler import AuthScheduler

        class _SchedConfig:
            def get_active_account(self, decoded=False):
                return None

            def get_global(self, key=None, default=None):
                return default

        scheduler = AuthScheduler(_SchedConfig())
        self.assertFalse(scheduler.manual_logout)
        scheduler.logout_now()
        self.assertTrue(scheduler.manual_logout)
        scheduler.login_now()
        self.assertFalse(scheduler.manual_logout)


class FlowTimeReminderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _make(self):
        cfg = _FakeConfig()
        cfg.data["flow_time_reminder_state"] = {}
        monitor = FlowMonitor(cfg)
        alerts, logs, linkage = [], [], []
        monitor.alert_triggered.connect(lambda title, msg: alerts.append((title, msg)))
        monitor.log_message.connect(logs.append)
        monitor.linkage_log.connect(linkage.append)
        return cfg, monitor, alerts, logs, linkage

    def test_start_reminder_at_2330_and_dedupe(self):
        cfg, monitor, alerts, logs, linkage = self._make()
        monitor._check_time_reminders(datetime(2026, 12, 16, 23, 29, 59))
        self.assertEqual(alerts, [])

        monitor._check_time_reminders(datetime(2026, 12, 16, 23, 30, 0))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "流量时段提示")
        self.assertIn("今天已进入免费流量时段", alerts[0][1])
        self.assertTrue(any("[时段提示]" in line for line in logs))
        self.assertTrue(any("[时段提示]" in line for line in linkage))
        self.assertEqual(
            cfg.data["flow_time_reminder_state"],
            {"date": "2026-12-16", "fired": ["free_start"]},
        )

        # 同一日期重复检查不再提示
        monitor._check_time_reminders(datetime(2026, 12, 16, 23, 31, 30))
        self.assertEqual(len(alerts), 1)

        # 重启程序后状态持久化，也不重复提示
        monitor2 = FlowMonitor(cfg)
        alerts2 = []
        monitor2.alert_triggered.connect(lambda title, msg: alerts2.append((title, msg)))
        monitor2._check_time_reminders(datetime(2026, 12, 16, 23, 31, 45))
        self.assertEqual(alerts2, [])

        # 到点后 30 分钟内启动仍可补发
        cfg3, monitor3, alerts3, _, _ = self._make()
        monitor3._check_time_reminders(datetime(2026, 12, 16, 23, 59, 59))
        self.assertEqual(len(alerts3), 1)
        # 过了午夜不再补发 23:30 的提示
        cfg4, monitor4, alerts4, _, _ = self._make()
        monitor4._check_time_reminders(datetime(2026, 12, 17, 0, 0, 1))
        self.assertEqual(alerts4, [])

    def test_end_reminder_at_0630_and_grace_window(self):
        cfg, monitor, alerts, logs, linkage = self._make()
        monitor._check_time_reminders(datetime(2026, 12, 17, 6, 29, 59))
        self.assertEqual(alerts, [])

        monitor._check_time_reminders(datetime(2026, 12, 17, 6, 30, 0))
        self.assertEqual(len(alerts), 1)
        self.assertIn("请重新登录", alerts[0][1])
        self.assertEqual(
            cfg.data["flow_time_reminder_state"],
            {"date": "2026-12-17", "fired": ["free_end"]},
        )

        # 23:30 与 06:30 是两个独立事件，同一天可分别触发
        monitor._check_time_reminders(datetime(2026, 12, 17, 23, 30, 30))
        self.assertEqual(len(alerts), 2)
        self.assertIn("今天已进入免费流量时段", alerts[1][1])

        # 超过 30 分钟宽限窗口不补发
        cfg2, monitor2, alerts2, _, _ = self._make()
        monitor2._check_time_reminders(datetime(2026, 12, 18, 7, 0, 1))
        self.assertEqual(alerts2, [])
        # 窗口边界内仍可触发（程序恰好在到点后启动）
        monitor2._check_time_reminders(datetime(2026, 12, 18, 6, 59, 59))
        self.assertEqual(len(alerts2), 1)


class FlowAlertDedupeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _make_monitor(self, config):
        monitor = FlowMonitor(config)
        alerts = []
        monitor.alert_triggered.connect(lambda title, msg: alerts.append((title, msg)))
        return monitor, alerts

    def _info(self, username="testuser", remaining_percent=4.0):
        return {
            "username": username,
            "remaining_percent": remaining_percent,
            "remaining_mb": 204.8,
            "used_percent": 100.0 - remaining_percent,
            "used_raw": "5.8G",
            "quota_raw": "6G",
        }

    def test_same_round_multi_threshold_merges_and_dedupes(self):
        cfg = _FakeConfig()
        monitor, alerts = self._make_monitor(cfg)
        now = datetime(2026, 12, 16, 10, 0, 0)

        monitor._evaluate_alerts(self._info(), now)
        self.assertEqual(len(alerts), 1)
        title, msg = alerts[0]
        self.assertEqual(title, "流量告警")
        self.assertIn("20%", msg)
        self.assertIn("10%", msg)
        self.assertIn("5%", msg)
        self.assertEqual(
            cfg.data["flow_alert_state"]["by_account"]["testuser"], [20, 10, 5]
        )

        # 同一天同一账号重复查询不再提醒
        monitor._evaluate_alerts(self._info(), now)
        self.assertEqual(len(alerts), 1)

        # 换账号后独立计算
        monitor._evaluate_alerts(self._info(username="other"), now)
        self.assertEqual(len(alerts), 2)

        # 跨天后重置
        monitor._evaluate_alerts(self._info(), datetime(2026, 12, 17, 0, 1, 0))
        self.assertEqual(len(alerts), 3)

    def test_progressive_thresholds(self):
        cfg = _FakeConfig()
        monitor, alerts = self._make_monitor(cfg)
        day = datetime(2026, 12, 16, 10, 0, 0)
        monitor._evaluate_alerts(self._info(remaining_percent=18.0), day)
        monitor._evaluate_alerts(self._info(remaining_percent=12.0), day)
        monitor._evaluate_alerts(self._info(remaining_percent=8.0), day)
        self.assertEqual(len(alerts), 2)
        self.assertIn("20%", alerts[0][1])
        self.assertIn("10%", alerts[1][1])
        self.assertEqual(
            cfg.data["flow_alert_state"]["by_account"]["testuser"], [20, 10]
        )

    def test_alert_disabled_or_missing_quota(self):
        cfg = _FakeConfig()
        monitor, alerts = self._make_monitor(cfg)
        day = datetime(2026, 12, 16, 10, 0, 0)
        cfg.data["flow_alert_enabled"] = False
        monitor._evaluate_alerts(self._info(), day)
        self.assertEqual(alerts, [])

        cfg.data["flow_alert_enabled"] = True
        info = self._info()
        info["remaining_percent"] = None
        monitor._evaluate_alerts(info, day)
        self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()