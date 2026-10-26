# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""单隧道工作线程：管理 plink 子进程、自动重连、自动回车

移植自 ssh_tunnel_manager/tunnel_worker.py，仅调整导入路径。
"""
import os
import sys
import time
import socket
import subprocess
import threading
import queue
from PySide6.QtCore import QThread, Signal


def get_bundled_plink():
    """获取内置 plink.exe 路径（PyInstaller 打包后或开发环境下）"""
    # PyInstaller 打包后：sys._MEIPASS 临时目录
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        # 开发环境：项目根目录（本文件位于 ssh_tunnel/ 子目录下，回退一层）
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    plink = os.path.join(base, "plink.exe")
    if os.path.exists(plink):
        return plink
    # 回退：尝试系统 PATH
    return "plink.exe"


def is_port_in_use(port):
    """检测本地端口是否被占用"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _kill_plink_on_port(port, log_func=None):
    """杀掉占用指定本地端口的残留 plink.exe 进程

    通过 netstat 找到占用端口的 PID，再判断该 PID 是否是 plink.exe，
    如果是则用 taskkill 终止。返回是否成功杀掉进程。
    """
    if os.name != "nt":
        return False
    try:
        # 用 netstat 找到监听该端口的 PID
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5
        )
        pids = set()
        for line in result.stdout.splitlines():
            line = line.strip()
            # 匹配形如  TCP    127.0.0.1:8787    0.0.0.0:0    LISTENING    1234
            if f":{port}" in line and "LISTENING" in line:
                parts = line.split()
                if len(parts) >= 5:
                    pid = parts[-1]
                    if pid.isdigit():
                        pids.add(pid)

        if not pids:
            return False

        # 判断每个 PID 是否是 plink.exe，如果是则杀掉
        killed_any = False
        for pid in pids:
            try:
                tr = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=5
                )
                out = tr.stdout.strip()
                # 输出形如: "plink.exe","1234","Console","1","1,234 KB"
                if "plink.exe" in out.lower():
                    subprocess.run(
                        ["taskkill", "/PID", pid, "/F"],
                        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=5
                    )
                    if log_func:
                        log_func(f"已终止残留 plink 进程 (PID={pid})")
                    killed_any = True
            except Exception as e:
                if log_func:
                    log_func(f"查询/终止 PID={pid} 失败: {e}")
        return killed_any
    except Exception as e:
        if log_func:
            log_func(f"清理残留进程异常: {e}")
        return False


def build_plink_args(config, plink_path):
    """根据隧道配置构建 plink 命令参数列表"""
    args = [
        plink_path,
        "-batch",  # 禁用交互式提示
        "-v",      # 详细日志
        "-N",      # 不执行远程命令
        "-ssh",    # 强制 SSH 协议
        "-P", str(config.get("ssh_port", 22)),
        "-L",
        f"{config['local_port']}:{config['remote_host']}:{config['remote_port']}",
        "-i", config["key_file"],
        f"{config['ssh_user']}@{config['ssh_host']}",
    ]
    return args


# 隧道状态常量
STATUS_STOPPED = "stopped"
STATUS_CONNECTING = "connecting"
STATUS_CONNECTED = "connected"
STATUS_RECONNECTING = "reconnecting"
STATUS_ERROR = "error"


class TunnelWorker(QThread):
    """单条隧道的工作线程

    信号:
        status_changed(str, str): tunnel_id, status
        log_message(str, str):    tunnel_id, message
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    # plink 输出中需要识别的关键字
    SUCCESS_KEYWORDS = [
        "Access granted",
        "Local port .* forwarding",
        "Forwarded port listening",
    ]
    # 不应重连的错误（认证/配置类）
    FATAL_KEYWORDS = [
        "Access denied",
        "Authentication failed",
        "Unable to use key",
        "Wrong passphrase",
        "Host key verification failed",
        "Key file not found",
    ]
    # 网络类错误（可重连）
    NETWORK_ERROR_KEYWORDS = [
        "Network error: Connection timed out",
        "Network error: Connection refused",
        "Network error: Software caused connection abort",
        "Server unexpectedly closed network connection",
        "Network error: Connection reset by peer",
    ]

    def __init__(self, config, plink_path=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.tunnel_id = config["id"]
        self.plink_path = plink_path or get_bundled_plink()
        self._stop_flag = False
        self._proc = None
        self._reconnect_count = 0

    def log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(self.tunnel_id, f"[{ts}] {msg}")

    def set_status(self, status):
        self.status_changed.emit(self.tunnel_id, status)

    def stop(self):
        """请求停止隧道（外部调用）"""
        self._stop_flag = True
        self._terminate_proc()
        self.set_status(STATUS_STOPPED)
        self.log("隧道已停止")

    def _terminate_proc(self):
        """终止 plink 子进程"""
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
            except Exception as e:
                self.log(f"终止 plink 进程异常: {e}")
        self._proc = None

    def run(self):
        """线程主循环：连接 → 监控 → 断线重连"""
        self._stop_flag = False
        self._reconnect_count = 0

        while not self._stop_flag:
            if self._connect_once():
                # 连接成功，重置重连计数
                self._reconnect_count = 0
                # 阻塞监控，直到断开
                self._monitor_until_disconnect()
            else:
                # 连接失败
                if not self._should_reconnect():
                    self.set_status(STATUS_ERROR)
                    break

            if self._stop_flag:
                break

            if self._should_reconnect():
                self._wait_reconnect_interval()
            else:
                break

        self._terminate_proc()

    def _should_reconnect(self):
        if not self.config.get("auto_reconnect", True):
            return False
        if self._stop_flag:
            return False
        max_rc = self.config.get("max_reconnect", 0)
        if max_rc > 0 and self._reconnect_count >= max_rc:
            self.log(f"已达最大重连次数 {max_rc}，停止重连")
            return False
        return True

    def _connect_once(self):
        """执行一次连接尝试，返回是否成功建立"""
        # 端口占用检测
        if is_port_in_use(self.config["local_port"]):
            self.log(f"警告：本地端口 {self.config['local_port']} 被占用，尝试清理残留 plink 进程...")
            killed = _kill_plink_on_port(self.config["local_port"], self.log)
            if killed:
                self.log(f"已清理占用端口 {self.config['local_port']} 的残留进程，等待 1 秒...")
                time.sleep(1)
                if is_port_in_use(self.config["local_port"]):
                    self.log(f"错误：本地端口 {self.config['local_port']} 仍被占用（非 plink 进程）")
                    self.set_status(STATUS_ERROR)
                    return False
            else:
                self.log(f"错误：本地端口 {self.config['local_port']} 已被占用")
                self.set_status(STATUS_ERROR)
                return False

        # 密钥文件检查
        if not self.config.get("key_file") or not os.path.exists(self.config.get("key_file")):
            self.log(f"错误：私钥文件不存在 {self.config.get('key_file')}")
            self.set_status(STATUS_ERROR)
            return False

        self.set_status(STATUS_CONNECTING)
        self.log(
            f"正在连接 {self.config['ssh_user']}@{self.config['ssh_host']}:"
            f"{self.config.get('ssh_port', 22)}，"
            f"转发 {self.config['local_port']} -> "
            f"{self.config['remote_host']}:{self.config['remote_port']}"
        )

        args = build_plink_args(self.config, self.plink_path)
        try:
            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except FileNotFoundError:
            self.log(f"错误：找不到 plink.exe，请检查路径 {self.plink_path}")
            self.set_status(STATUS_ERROR)
            return False
        except Exception as e:
            self.log(f"启动 plink 失败: {e}")
            self.set_status(STATUS_ERROR)
            return False

        # 读取输出，直到确认连接成功或失败
        connected = False
        fatal_error = False
        enter_sent = False
        auth_granted = False
        # 连接超时计时（秒），避免无限等待
        connect_start = time.time()
        connect_timeout = 30

        while not self._stop_flag and self._proc.poll() is None:
            # 超时检测
            if time.time() - connect_start > connect_timeout:
                self.log(f"连接超时（{connect_timeout}秒未完成）")
                break

            line = self._proc.stdout.readline()
            if not line:
                if self._proc.poll() is not None:
                    break
                time.sleep(0.05)
                continue
            line = line.rstrip("\r\n")
            if line:
                self.log(line)

            # 检测 "Press Return to begin session" → 自动发送回车
            if "Press Return to begin session" in line and not enter_sent:
                try:
                    self._proc.stdin.write("\n")
                    self._proc.stdin.flush()
                    enter_sent = True
                    self.log("已自动发送回车，隧道建立中...")
                except Exception as e:
                    self.log(f"发送回车失败: {e}")

            # 检测认证成功
            if "Access granted" in line:
                auth_granted = True

            # 检测致命错误（不重连）
            if any(kw in line for kw in self.FATAL_KEYWORDS):
                fatal_error = True
                self.log(f"致命错误，不重连: {line}")
                break

            # 检测网络错误
            if any(kw in line for kw in self.NETWORK_ERROR_KEYWORDS):
                self.log(f"网络错误: {line}")
                break

            # 连接成功判定：
            # "Local port X forwarding to Y:Z" 是 plink 隧道已建立的确定信号
            if "Local port" in line and "forwarding to" in line:
                connected = True
                self.set_status(STATUS_CONNECTED)
                if enter_sent:
                    self.log("隧道连接成功")
                else:
                    self.log("隧道连接成功（无需回车）")
                break  # 立即退出连接循环，进入监控阶段

        if connected:
            return True
        if fatal_error:
            self.set_status(STATUS_ERROR)
            return False
        # 进程意外退出
        if self._proc and self._proc.poll() is not None:
            self.log(f"plink 进程退出，返回码: {self._proc.returncode}")
        return False

    def _monitor_until_disconnect(self):
        """连接成功后持续监控，直到断开

        用独立线程读取 plink 输出（避免 readline 阻塞），
        主循环定期做心跳检测（进程存活 + 本地端口监听）。
        """
        output_queue = queue.Queue()

        def _reader():
            """在独立线程中读取 plink 输出，放入队列"""
            try:
                while not self._stop_flag and self._proc and self._proc.poll() is None:
                    line = self._proc.stdout.readline()
                    if not line:
                        break
                    output_queue.put(line)
            except Exception:
                pass
            output_queue.put(None)  # None 表示读取结束

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        last_heartbeat = time.time()
        heartbeat_interval = 30  # 每 30 秒做一次心跳检测

        while not self._stop_flag:
            # 从队列读取输出（带 1 秒超时，避免阻塞心跳检测）
            try:
                line = output_queue.get(timeout=1.0)
            except queue.Empty:
                # 没有新输出，检查心跳
                if time.time() - last_heartbeat > heartbeat_interval:
                    # 心跳检测1：plink 进程是否存活
                    if self._proc is None or self._proc.poll() is not None:
                        self.log(f"心跳检测：plink 进程已退出")
                        break
                    # 心跳检测2：本地端口是否还在监听
                    if not is_port_in_use(self.config["local_port"]):
                        self.log(f"心跳检测：本地端口 {self.config['local_port']} 不再监听，连接已断开")
                        break
                    last_heartbeat = time.time()
                continue

            # reader 线程结束（plink 进程退出）
            if line is None:
                if self._proc and self._proc.poll() is not None:
                    self.log(f"plink 进程退出，返回码: {self._proc.returncode}")
                break

            line = line.rstrip("\r\n")
            if line:
                self.log(line)

            # 检测网络断开
            if any(kw in line for kw in self.NETWORK_ERROR_KEYWORDS):
                self.log("检测到网络断开")
                break
            # 检测致命错误
            if any(kw in line for kw in self.FATAL_KEYWORDS):
                self.log(f"检测到致命错误: {line}")
                self.set_status(STATUS_ERROR)
                # 等待 reader 线程结束
                self._terminate_proc()
                return

        # 清理：终止 plink 进程，等待 reader 线程结束
        self._terminate_proc()
        reader_thread.join(timeout=2)

        if not self._stop_flag:
            self.log("连接已断开")
            self.set_status(STATUS_RECONNECTING)

    def _wait_reconnect_interval(self):
        """等待重连间隔（指数退避）"""
        self._reconnect_count += 1
        base = self.config.get("reconnect_interval", 5)
        max_int = self.config.get("max_reconnect_interval", 30)
        # 指数退避：base * 2^(n-1)，上限 max_int
        interval = min(base * (2 ** (self._reconnect_count - 1)), max_int)
        self.set_status(STATUS_RECONNECTING)
        self.log(
            f"第 {self._reconnect_count} 次重连，等待 {interval} 秒后重试..."
        )
        # 分段 sleep，便于及时响应停止请求
        slept = 0
        while slept < interval and not self._stop_flag:
            time.sleep(0.5)
            slept += 0.5
