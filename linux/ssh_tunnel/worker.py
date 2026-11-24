# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""单隧道工作线程：管理 OpenSSH 子进程、自动重连

Linux 版：使用系统自带的 ssh（OpenSSH）替代 Windows 版内置的 plink.exe。

与 plink 版的关键差异：
- 连接成功判定：依赖 -o ExitOnForwardFailure=yes（端口转发建立失败时 ssh 直接
  退出），启动后探测本地端口是否开始监听，不再解析 plink 输出关键字。
- 不需要 plink 的「Press Return to begin session」自动回车逻辑。
- -o StrictHostKeyChecking=accept-new 自动记录新主机密钥（主机密钥变更仍会
  拒绝连接，安全性不降低），避免首次连接因确认提示失败。
- 私钥为 OpenSSH 格式；PuTTY .ppk 需先转换：
  puttygen key.ppk -O private-openssh -o ~/.ssh/id_rsa
"""
import os
import shlex
import signal
import shutil
import time
import socket
import subprocess
import threading
import queue
from PySide6.QtCore import QThread, Signal


def get_ssh_command(config_ssh_path=""):
    """解析 ssh 命令路径

    优先使用配置指定的路径（支持绝对路径或 PATH 中的命令名），
    留空则使用系统 PATH 中的 ssh。
    """
    if config_ssh_path:
        if os.path.isfile(config_ssh_path) and os.access(config_ssh_path, os.X_OK):
            return config_ssh_path
        found = shutil.which(config_ssh_path)
        if found:
            return found
        # 原样返回，让 Popen 报 FileNotFoundError 并给出明确日志
        return config_ssh_path
    return shutil.which("ssh") or "ssh"


def is_port_in_use(port):
    """检测本地端口是否被占用"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _proc_gone(pid):
    """判断进程是否已退出（僵尸进程视为已退出）"""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("utf-8", errors="replace")
        return ") " in stat and stat.split(") ", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def _find_ssh_procs_on_port(port):
    """扫描 /proc 找到命令行中包含该本地端口转发的 ssh/sshfs 进程

    匹配参数形式：-L 8787:host:8787 或 -L8787:host:8787
    返回 PID 列表（不含本进程）。
    """
    pids = []
    needle = f"{port}:"
    me = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return pids
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == me:
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                raw = f.read()
        except OSError:
            continue
        args = [a for a in raw.decode("utf-8", errors="replace").split("\x00") if a]
        if not args or os.path.basename(args[0]) not in ("ssh", "sshfs"):
            continue
        for i, a in enumerate(args):
            matched = False
            if a == "-L" and i + 1 < len(args) and args[i + 1].startswith(needle):
                matched = True
            elif a.startswith("-L") and len(a) > 2 and a[2:].startswith(needle):
                matched = True
            if matched:
                pids.append(pid)
                break
    return pids


def _kill_ssh_on_port(port, log_func=None):
    """终止占用指定本地端口转发的残留 ssh 进程

    返回是否杀掉了进程（未发现残留进程返回 False）。
    """
    pids = _find_ssh_procs_on_port(port)
    if not pids:
        return False
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            if log_func:
                log_func(f"已向残留 ssh 进程 (PID={pid}) 发送终止信号")
        except ProcessLookupError:
            continue
        except PermissionError:
            if log_func:
                log_func(f"无权限终止进程 PID={pid}（可能属于其他用户）")
    # 等待退出，仍存活则 SIGKILL
    deadline = time.time() + 3
    while time.time() < deadline:
        if all(_proc_gone(pid) for pid in pids):
            break
        time.sleep(0.2)
    for pid in pids:
        if not _proc_gone(pid):
            try:
                os.kill(pid, signal.SIGKILL)
                if log_func:
                    log_func(f"已强制终止残留进程 PID={pid}")
            except OSError:
                pass
    return True


def build_ssh_args(config, ssh_bin):
    """根据隧道配置构建 OpenSSH 本地端口转发命令参数"""
    args = [
        ssh_bin,
        "-v",                                      # 详细日志（与 plink -v 对应）
        "-N",                                      # 不执行远程命令（对应 plink -N）
        "-o", "BatchMode=yes",                     # 禁用交互提示（对应 plink -batch）
        "-o", "ExitOnForwardFailure=yes",          # 转发建立失败立即退出（成功判定依据）
        "-o", "StrictHostKeyChecking=accept-new",  # 自动记录新主机密钥
        "-o", "ServerAliveInterval=15",            # keepalive，快速探测断线
        "-o", "ServerAliveCountMax=3",
        "-p", str(config.get("ssh_port", 22)),
        "-L",
        f"{config['local_port']}:{config['remote_host']}:{config['remote_port']}",
    ]
    key_file = config.get("key_file", "")
    if key_file:
        args.extend(["-i", key_file, "-o", "IdentitiesOnly=yes"])
    args.append(f"{config['ssh_user']}@{config['ssh_host']}")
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

    # ssh 输出中需要识别的关键字（OpenSSH 文案，与 plink 版不同）
    # 不应重连的错误（认证/配置类）
    FATAL_KEYWORDS = [
        "Permission denied",
        "Host key verification failed",
        "UNPROTECTED PRIVATE KEY FILE",
        "Load key",
        "invalid format",
        "Bad port",
        "Too many authentication failures",
    ]
    # 网络类错误（可重连）
    NETWORK_ERROR_KEYWORDS = [
        "Connection timed out",
        "Connection refused",
        "Connection reset by peer",
        "Network is unreachable",
        "Broken pipe",
        "Connection closed by",
        "port forwarding failed",
    ]

    def __init__(self, config, ssh_path=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.tunnel_id = config["id"]
        self.ssh_path = ssh_path or ""
        self._stop_flag = False
        self._fatal_error = False  # 致命错误（认证/配置类）标记：命中后不再重连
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
        """终止 ssh 子进程"""
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
            except Exception as e:
                self.log(f"终止 ssh 进程异常: {e}")
        self._proc = None

    def run(self):
        """线程主循环：连接 → 监控 → 断线重连"""
        self._stop_flag = False
        self._fatal_error = False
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
        # 致命错误（密钥/认证/配置类）重试也不会成功，停止重连
        # （修复：Windows 版此处未传递致命错误标记，导致日志提示"不重连"却仍无限重试）
        if self._fatal_error:
            self.log("致命错误已确认，停止重连（请修复配置后重新启动隧道）")
            return False
        if not self.config.get("auto_reconnect", True):
            return False
        if self._stop_flag:
            return False
        max_rc = self.config.get("max_reconnect", 0)
        if max_rc > 0 and self._reconnect_count >= max_rc:
            self.log(f"已达最大重连次数 {max_rc}，停止重连")
            return False
        return True

    def _prepare_key_file(self):
        """检查私钥文件；权限过宽时自动收紧为 600（OpenSSH 会拒绝过宽权限的私钥）"""
        key_file = self.config.get("key_file", "")
        if not key_file:
            return True
        if not os.path.exists(key_file):
            self.log(f"错误：私钥文件不存在 {key_file}")
            self.set_status(STATUS_ERROR)
            return False
        # PuTTY .ppk 格式检测：OpenSSH 无法读取，给出明确的转换指引
        try:
            with open(key_file, "r", encoding="utf-8", errors="replace") as f:
                head = f.read(64)
        except OSError:
            head = ""
        if head.startswith("PuTTY-User-Key-File"):
            puttygen = shutil.which("puttygen")
            convert_cmd = (
                f"puttygen {shlex.quote(key_file)} "
                f"-O private-openssh -o {shlex.quote(key_file + '.openssh')}"
            )
            msg = (
                "错误：检测到 PuTTY 格式私钥（.ppk），OpenSSH 无法直接读取，连接必然失败。\n"
                f"  转换命令：{convert_cmd}\n"
                f"  转换后在隧道配置中把私钥文件改为新文件（{key_file}.openssh）"
            )
            if not puttygen:
                msg += "\n  puttygen 未安装，请先执行：sudo apt install putty-tools"
            for line in msg.split("\n"):
                self.log(line)
            self._fatal_error = True
            self.set_status(STATUS_ERROR)
            return False
        try:
            mode = os.stat(key_file).st_mode & 0o777
            if mode & 0o077:
                os.chmod(key_file, 0o600)
                self.log(f"已自动收紧私钥文件权限: {oct(mode)} -> 0o600")
        except OSError as e:
            self.log(f"检查私钥权限失败: {e}")
        return True

    def _connect_once(self):
        """执行一次连接尝试，返回是否成功建立"""
        # 端口占用检测
        if is_port_in_use(self.config["local_port"]):
            self.log(f"警告：本地端口 {self.config['local_port']} 被占用，尝试清理残留 ssh 进程...")
            killed = _kill_ssh_on_port(self.config["local_port"], self.log)
            if killed:
                self.log(f"已清理占用端口 {self.config['local_port']} 的残留进程，等待 1 秒...")
                time.sleep(1)
                if is_port_in_use(self.config["local_port"]):
                    self.log(f"错误：本地端口 {self.config['local_port']} 仍被占用（非本工具的 ssh 进程）")
                    self.set_status(STATUS_ERROR)
                    return False
            else:
                self.log(f"错误：本地端口 {self.config['local_port']} 已被其他程序占用")
                self.set_status(STATUS_ERROR)
                return False

        # 私钥检查（含权限收紧）
        if self.config.get("key_file") and not self._prepare_key_file():
            return False

        ssh_bin = get_ssh_command(self.ssh_path)
        self.set_status(STATUS_CONNECTING)
        self.log(
            f"正在连接 {self.config['ssh_user']}@{self.config['ssh_host']}:"
            f"{self.config.get('ssh_port', 22)}，"
            f"转发 {self.config['local_port']} -> "
            f"{self.config['remote_host']}:{self.config['remote_port']}"
        )

        args = build_ssh_args(self.config, ssh_bin)
        try:
            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError:
            self.log(f"错误：找不到 ssh 命令，请检查路径或安装 openssh-client: {ssh_bin}")
            self.set_status(STATUS_ERROR)
            return False
        except Exception as e:
            self.log(f"启动 ssh 失败: {e}")
            self.set_status(STATUS_ERROR)
            return False

        # 连接成功判定：ExitOnForwardFailure=yes 保证「进程存活 + 本地端口开始监听」
        # 即转发已建立。启动独立线程读取输出用于日志与错误分类。
        output_queue = queue.Queue()

        def _reader():
            try:
                while self._proc and self._proc.poll() is None:
                    line = self._proc.stdout.readline()
                    if not line:
                        break
                    output_queue.put(line)
            except Exception:
                pass
            output_queue.put(None)  # None 表示读取结束

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        connected = False
        fatal_error = False
        # 连接超时计时（秒），避免无限等待
        connect_start = time.time()
        connect_timeout = 30

        while not self._stop_flag:
            # 超时检测
            if time.time() - connect_start > connect_timeout:
                self.log(f"连接超时（{connect_timeout}秒未完成）")
                break

            try:
                line = output_queue.get(timeout=0.2)
            except queue.Empty:
                # 没有新输出：探测端口是否已开始监听
                if is_port_in_use(self.config["local_port"]):
                    connected = True
                continue

            # reader 线程结束（ssh 进程退出）
            if line is None:
                break

            line = line.rstrip("\r\n")
            if line:
                self.log(line)

            # 检测致命错误（不重连）
            if any(kw in line for kw in self.FATAL_KEYWORDS):
                fatal_error = True
                self._fatal_error = True
                self.log(f"致命错误，不重连: {line}")
                break

            # 检测网络错误
            if any(kw in line for kw in self.NETWORK_ERROR_KEYWORDS):
                self.log(f"网络错误: {line}")
                break

            # 每轮顺带探测端口（输出稀少时也能及时判定成功）
            if is_port_in_use(self.config["local_port"]):
                connected = True
                break

        if connected:
            self.set_status(STATUS_CONNECTED)
            self.log("隧道连接成功")
            return True

        if fatal_error:
            self.set_status(STATUS_ERROR)
            return False

        # 进程意外退出：读出剩余输出，辅助判断失败原因
        self._drain_output(output_queue)
        if self._proc and self._proc.poll() is not None:
            self.log(f"ssh 进程退出，返回码: {self._proc.returncode}")
        return False

    def _drain_output(self, output_queue):
        """读取队列中剩余输出并写入日志"""
        while True:
            try:
                line = output_queue.get_nowait()
            except queue.Empty:
                break
            if line is None:
                continue
            line = line.rstrip("\r\n")
            if line:
                self.log(line)

    def _monitor_until_disconnect(self):
        """连接成功后持续监控，直到断开

        用独立线程读取 ssh 输出（避免 readline 阻塞），
        主循环定期做心跳检测（进程存活 + 本地端口监听）。
        """
        output_queue = queue.Queue()

        def _reader():
            """在独立线程中读取 ssh 输出，放入队列"""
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
                    # 心跳检测1：ssh 进程是否存活
                    if self._proc is None or self._proc.poll() is not None:
                        self.log("心跳检测：ssh 进程已退出")
                        break
                    # 心跳检测2：本地端口是否还在监听
                    if not is_port_in_use(self.config["local_port"]):
                        self.log(f"心跳检测：本地端口 {self.config['local_port']} 不再监听，连接已断开")
                        break
                    last_heartbeat = time.time()
                continue

            # reader 线程结束（ssh 进程退出）
            if line is None:
                if self._proc and self._proc.poll() is not None:
                    self.log(f"ssh 进程退出，返回码: {self._proc.returncode}")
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
                self._fatal_error = True
                self.log(f"检测到致命错误: {line}")
                self.set_status(STATUS_ERROR)
                # 等待 reader 线程结束
                self._terminate_proc()
                return

        # 清理：终止 ssh 进程，等待 reader 线程结束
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
