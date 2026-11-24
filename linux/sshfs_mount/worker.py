# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""单挂载工作线程：管理原生 sshfs（FUSE）子进程、自动重挂载、心跳检测

Linux 版：使用系统 sshfs 替代 Windows 版的 sshfs-win.exe + 盘符映射。

与 Windows 版的关键差异：
- 挂载点是本地目录（如 ~/mnt/lab_server），不再是 A–Z 盘符；
  远程路径以 / 开头为相对 root，否则相对远程用户 home。
- sshfs 以 -f（前台）模式运行，进程存活即可视为挂载存活，
  生命周期管理与隧道 worker 完全一致。
- 挂载检测读 /proc/self/mounts（内核数据，完全可靠），
  不再需要 Windows 版的 net use / cmd / PowerShell 多重后备检测。
- 密码认证通过 SSH_ASKPASS 机制注入（推荐改用密钥认证）。
- 卸载用 fusermount3 -u（fuse2 环境回退 fusermount / umount）。
"""
import os
import re
import shlex
import shutil
import time
import subprocess
import tempfile
import threading
import queue
from PySide6.QtCore import QThread, Signal


def normalize_mount_point(mp):
    """规范化挂载点路径：展开 ~ 与环境变量，转为绝对路径，去掉尾部斜杠"""
    mp = (mp or "").strip()
    if not mp:
        return ""
    mp = os.path.expandvars(os.path.expanduser(mp))
    if not os.path.isabs(mp):
        mp = os.path.join(os.path.expanduser("~"), mp)
    return mp.rstrip("/") or "/"


def _unescape_mount_field(field):
    """还原 /proc/mounts 中的转义（空格 \040、制表符 \011 等）"""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def get_mount_fs(mp):
    """返回挂载在 mp 上的文件系统类型（未挂载返回 None）

    数据来源 /proc/self/mounts（内核维护，无需任何外部命令）。
    """
    try:
        with open("/proc/self/mounts", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and _unescape_mount_field(parts[1]) == mp:
                    return parts[2]
    except OSError:
        pass
    return None


def is_mount_active(mp):
    """挂载点是否处于挂载状态（任何文件系统）"""
    return get_mount_fs(mp) is not None


def is_sshfs_mount(mp):
    """挂载点是否为 sshfs 挂载"""
    fs = get_mount_fs(mp)
    return bool(fs and "sshfs" in fs)


def is_mount_valid(mp, check_path=""):
    """检测挂载点是否可访问；check_path 非空时同时验证子路径存在

    Linux 上 FUSE 挂载的 os.path 检测完全可靠（Windows 版需要多重检测兜底）。
    返回 (valid: bool, detail: str)
    """
    if not os.path.isdir(mp):
        return False, f"挂载点 {mp} 不可访问"
    sub = (check_path or "").replace("\\", "/").strip("/")
    if not sub:
        return True, f"挂载点 {mp} 已可访问"
    check_full = os.path.join(mp, sub)
    if os.path.exists(check_full):
        return True, f"验证路径 {check_full} 已存在"
    return False, f"挂载点 {mp} 可访问，但验证路径 {sub} 不存在"


def find_fusermount():
    """查找 fusermount 可执行文件（fuse3 → fuse2 → umount 回退）"""
    for name in ("fusermount3", "fusermount", "umount"):
        found = shutil.which(name)
        if found:
            return found
    return "fusermount3"


def resolve_sshfs_bin(configured_path=""):
    """解析 sshfs 可执行文件路径：配置路径 → PATH；找不到返回 None"""
    if configured_path:
        if os.path.isfile(configured_path) and os.access(configured_path, os.X_OK):
            return configured_path
        found = shutil.which(configured_path)
        if found:
            return found
        return configured_path  # 原样返回，让 Popen 报错并给出明确日志
    return shutil.which("sshfs")


def build_sshfs_args(config, sshfs_bin):
    """根据挂载配置构建 sshfs 命令参数列表

    命令格式（-f 前台模式，进程生命周期与挂载一致）:
        sshfs -f -o opt1,opt2,... [-o fsname=...] user@host:path <挂载点>

    远程路径语义与 Windows 版 UNC 前缀的对应关系：
        /开头路径                 ≈ sshfs.r / sshfs.kr（相对 root）
        不以/开头路径             ≈ sshfs / sshfs.k（相对远程用户 home）
    """
    mp = normalize_mount_point(config.get("mount_point", ""))
    user = config.get("ssh_user", "")
    host = config.get("ssh_host", "")
    remote_path = (config.get("remote_path", "") or "").strip()
    # 去掉可能误填的 "host:" 前缀
    if ":" in remote_path and not remote_path.startswith("/"):
        remote_path = remote_path.split(":", 1)[1]
    src = f"{user}@{host}:{remote_path}"

    opts = [
        "reconnect",                 # 网络瞬断时 sshfs 内部自动重连
        "ServerAliveInterval=15",
        "ServerAliveCountMax=3",
        "idmap=user",                # 远程 uid/gid 映射到当前用户
        "StrictHostKeyChecking=accept-new",
    ]
    auth_mode = config.get("auth_mode", "key")
    key_file = config.get("key_file", "")
    if auth_mode == "key" and key_file:
        opts += [
            f"identityfile={key_file}",
            "IdentitiesOnly=yes",
            "BatchMode=yes",         # 密钥模式禁用一切交互提示
        ]
    else:
        opts += [
            "PreferredAuthentications=password,keyboard-interactive",
            "NumberOfPasswordPrompts=1",
        ]

    args = [sshfs_bin, "-f", "-o", ",".join(opts)]
    args += ["-o", f"fsname=sshfs#{src}"]
    args += [src, mp]
    return args


# 挂载状态常量
STATUS_STOPPED = "stopped"
STATUS_MOUNTING = "mounting"
STATUS_MOUNTED = "mounted"
STATUS_REMOUNTING = "remounting"
STATUS_ERROR = "error"
STATUS_EXTERNAL = "external"  # 外部挂载（挂载点已由其他途径挂载，本进程不监控）


class MountWorker(QThread):
    """单条挂载的工作线程

    信号:
        status_changed(str, str): mount_id, status
        log_message(str, str):    mount_id, message
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    # 不应重挂载的错误（认证/配置类，OpenSSH/sshfs 文案）
    FATAL_KEYWORDS = [
        "Permission denied",
        "Authentication failed",
        "Host key verification failed",
        "UNPROTECTED PRIVATE KEY FILE",
        "Load key",
        "invalid format",
        "no such identity",
        "Option ${OPTS}is not valid",  # sshfs 选项错误模板（罕见）
        "mountpoint is not empty",
        "bad mount point",
        "fuse: mountpoint",
        "Bad port",
        "Too many authentication failures",
    ]
    # 网络类错误（可重挂载）
    NETWORK_ERROR_KEYWORDS = [
        "Connection timed out",
        "Connection refused",
        "Connection reset by peer",
        "Network is unreachable",
        "Broken pipe",
        "Connection closed by",
        "remote host",
        "read: Connection reset",
    ]

    def __init__(self, config, sshfs_path=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.mount_id = config["id"]
        # 优先使用传入的 sshfs_path，否则用配置里的
        self.sshfs_path = sshfs_path or config.get("sshfs_path", "")
        self._stop_flag = False
        self._fatal_error = False  # 致命错误（认证/配置类）标记：命中后不再重挂载
        self._proc = None
        self._remount_count = 0
        self._external_mount = False  # 标记为外部挂载（不监控、不重挂载、停止时不卸载）
        self._last_status = STATUS_STOPPED  # 最近一次状态（供 manager 在线程退出后查询）
        self._askpass_file = None

    def log(self, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(self.mount_id, f"[{ts}] {msg}")

    def set_status(self, status):
        # 保存最近一次状态，供 manager.get_status() 在线程退出后查询
        self._last_status = status
        self.status_changed.emit(self.mount_id, status)

    def stop(self):
        """请求停止挂载（外部调用）"""
        self._stop_flag = True
        # 外部挂载时不执行卸载（挂载点不是本进程挂载的，由其他途径管理）
        if not self._external_mount:
            self._unmount()
        else:
            self._terminate_proc()
        self._cleanup_askpass()
        self.set_status(STATUS_STOPPED)
        self.log("挂载已停止")

    def _terminate_proc(self):
        """终止 sshfs 子进程"""
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
            except Exception as e:
                self.log(f"终止 sshfs 进程异常: {e}")
        self._proc = None

    # ---------------- 密码认证（SSH_ASKPASS 机制） ----------------
    def _prepare_askpass(self, password):
        """密码认证：生成 SSH_ASKPASS 辅助脚本，返回注入后的环境变量

        sshfs 内部的 ssh 无终端可用，会调用 SSH_ASKPASS 脚本取密码。
        脚本权限 0700，仅本进程可读；停止/卸载时删除。
        """
        fd, path = tempfile.mkstemp(prefix="stu_nt_askpass_", suffix=".sh")
        with os.fdopen(fd, "w") as f:
            f.write("#!/bin/sh\n")
            f.write(f"printf '%s\\n' {shlex.quote(password)}\n")
        os.chmod(path, 0o700)
        self._askpass_file = path
        env = os.environ.copy()
        env["SSH_ASKPASS"] = path
        # OpenSSH >= 8.4：即使有终端也强制走 askpass
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env.setdefault("DISPLAY", ":0")
        return env

    def _cleanup_askpass(self):
        """删除临时 askpass 脚本"""
        if self._askpass_file:
            try:
                os.unlink(self._askpass_file)
            except OSError:
                pass
            self._askpass_file = None

    # ---------------- 卸载 ----------------
    def _unmount(self):
        """卸载挂载点（fusermount3 -u，失败时惰性卸载），并终止 sshfs 进程"""
        mp = normalize_mount_point(self.config.get("mount_point", ""))
        if mp and is_mount_active(mp):
            self.log(f"正在卸载挂载点 {mp} ...")
            fusermount = find_fusermount()
            # 先常规卸载
            try:
                result = subprocess.run(
                    [fusermount, "-u", mp],
                    capture_output=True, text=True, timeout=10,
                )
                out = ((result.stdout or "") + (result.stderr or "")).strip()
                if out:
                    self.log(f"fusermount 输出: {out}")
            except Exception as e:
                self.log(f"卸载 {mp} 失败: {e}")
            # 等待卸载完成
            for _ in range(10):
                if not is_mount_active(mp):
                    break
                time.sleep(0.3)
            # 仍挂载则惰性卸载（设备忙时使用）
            if is_mount_active(mp):
                self.log("挂载点仍被占用，尝试惰性卸载...")
                try:
                    subprocess.run(
                        [fusermount, "-uz", mp],
                        capture_output=True, text=True, timeout=10,
                    )
                except Exception:
                    pass
                for _ in range(10):
                    if not is_mount_active(mp):
                        break
                    time.sleep(0.3)
        # 终止 sshfs -f 进程（后台守护进程中止时会触发挂载清理）
        self._terminate_proc()

    # ---------------- 主循环 ----------------
    def run(self):
        """线程主循环：挂载 → 监控 → 断线重挂载"""
        self._stop_flag = False
        self._fatal_error = False
        self._remount_count = 0
        self._external_mount = False

        while not self._stop_flag:
            if self._connect_once():
                # 外部挂载：挂载点已由其他途径挂载，不监控、不重挂载、直接退出
                if self._external_mount:
                    self.log("挂载点已由其他途径挂载，本进程不再监控（停止时不会卸载）")
                    break
                # 正常挂载成功，重置重挂载计数
                self._remount_count = 0
                # 阻塞监控，直到断开
                self._monitor_until_disconnect()
            else:
                # 挂载失败
                if not self._should_remount():
                    self.set_status(STATUS_ERROR)
                    break

            if self._stop_flag:
                break

            if self._should_remount():
                self._wait_remount_interval()
            else:
                break

        # 外部挂载时不执行卸载（挂载点不是本进程挂载的）
        if not self._external_mount:
            self._unmount()
        self._cleanup_askpass()

    def _should_remount(self):
        # 致命错误（密钥/认证/配置类）重试也不会成功，停止重挂载
        if self._fatal_error:
            self.log("致命错误已确认，停止重挂载（请修复配置后重新挂载）")
            return False
        if not self.config.get("auto_remount", True):
            return False
        if self._stop_flag:
            return False
        max_rc = self.config.get("max_remount", 0)
        if max_rc > 0 and self._remount_count >= max_rc:
            self.log(f"已达最大重挂载次数 {max_rc}，停止重挂载")
            return False
        return True

    def _connect_once(self):
        """执行一次挂载尝试，返回是否成功建立"""
        mp = normalize_mount_point(self.config.get("mount_point", ""))
        check_path = self.config.get("check_path", "") or ""
        if not mp:
            self.log("错误：挂载点未配置")
            self.set_status(STATUS_ERROR)
            return False

        # 挂载点状态检测（内核数据，可靠）
        mount_fs = get_mount_fs(mp)
        if mount_fs is not None:
            if is_sshfs_mount(mp):
                valid, detail = is_mount_valid(mp, check_path)
                if valid:
                    # 挂载已存在：标记为外部挂载（不监控/不重挂载/停止时不卸载）
                    self.log(f"检测到挂载已存在：{detail}，标记为外部挂载（不监控/不重挂载/不卸载）")
                    self._external_mount = True
                    self.set_status(STATUS_EXTERNAL)
                    return True
                self.log(f"警告：{detail}，将按重挂载流程清理后重新挂载")
                self._unmount_existing(mp)
            else:
                self.log(f"错误：挂载点 {mp} 已被其他文件系统占用（{mount_fs}），请更换挂载点")
                self.set_status(STATUS_ERROR)
                return False
        elif os.path.exists(mp) and not os.path.isdir(mp):
            self.log(f"错误：挂载点 {mp} 已存在且不是目录")
            self.set_status(STATUS_ERROR)
            return False
        elif not os.path.isdir(mp):
            # sshfs 要求挂载点目录存在，自动创建
            try:
                os.makedirs(mp, exist_ok=True)
                self.log(f"已自动创建挂载点目录 {mp}")
            except OSError as e:
                self.log(f"错误：无法创建挂载点目录 {mp}: {e}")
                self.set_status(STATUS_ERROR)
                return False

        # 密钥模式：检查密钥文件（.ppk 检测 + 权限过宽时自动收紧为 600）
        auth_mode = self.config.get("auth_mode", "key")
        key_file = self.config.get("key_file", "")
        if auth_mode == "key":
            if not key_file or not os.path.exists(key_file):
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
                    "错误：检测到 PuTTY 格式私钥（.ppk），OpenSSH 无法直接读取，挂载必然失败。\n"
                    f"  转换命令：{convert_cmd}\n"
                    f"  转换后在挂载配置中把私钥文件改为新文件（{key_file}.openssh）"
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

        # 解析 sshfs 可执行文件
        sshfs_bin = resolve_sshfs_bin(self.sshfs_path)
        if not os.path.isfile(sshfs_bin) and not shutil.which(sshfs_bin):
            self.log(
                f"错误：找不到 sshfs，请先安装：\n"
                f"  Debian/Ubuntu: sudo apt install sshfs\n"
                f"  Fedora: sudo dnf install fuse-sshfs\n"
                f"  Arch: sudo pacman -S sshfs\n"
                f"当前配置路径: {sshfs_bin or '(空)'}"
            )
            self.set_status(STATUS_ERROR)
            return False

        self.set_status(STATUS_MOUNTING)
        self.log(
            f"正在挂载 {self.config.get('ssh_user', '')}@"
            f"{self.config.get('ssh_host', '')} -> {mp}"
        )

        args = build_sshfs_args(self.config, sshfs_bin)
        # 日志中隐藏密码（密码经 askpass 注入，不出现在命令行）
        self.log(f"执行命令: {' '.join(args)}")

        # 密码认证：准备 askpass 环境
        popen_env = None
        if auth_mode != "key":
            password = self.config.get("password", "") or ""
            if not password:
                self.log("错误：密码认证模式下未填写密码（建议改用密钥认证）")
                self.set_status(STATUS_ERROR)
                return False
            popen_env = self._prepare_askpass(password)
            self.log("密码认证：已通过 SSH_ASKPASS 注入凭据")

        try:
            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=popen_env,
            )
        except FileNotFoundError:
            self.log(f"错误：找不到 sshfs，请检查路径 {sshfs_bin}")
            self.set_status(STATUS_ERROR)
            self._cleanup_askpass()
            return False
        except Exception as e:
            self.log(f"启动 sshfs 失败: {e}")
            self.set_status(STATUS_ERROR)
            self._cleanup_askpass()
            return False

        # 挂载成功判断：轮询 /proc/mounts 直到 sshfs 出现，或进程退出报错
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
            output_queue.put(None)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        connect_start = time.time()
        connect_timeout = 30

        while not self._stop_flag:
            # 挂载成功判定（内核挂载表出现 sshfs 条目）
            if is_sshfs_mount(mp):
                valid, detail = is_mount_valid(mp, check_path)
                if valid:
                    self.set_status(STATUS_MOUNTED)
                    self.log(f"挂载成功: {detail}")
                    return True
                # 已挂载但 check_path 未就绪，继续等待
                if time.time() - connect_start > connect_timeout:
                    self.log(f"挂载超时（已挂载但 {detail}）")
                    break

            # 进程退出（-f 模式下 sshfs 存活 = 挂载存活）
            if self._proc.poll() is not None:
                self._drain_output(output_queue)
                self.log(f"sshfs 进程退出，返回码: {self._proc.returncode}")
                self._cleanup_askpass()
                return False

            # 超时检测
            if time.time() - connect_start > connect_timeout:
                self.log(f"挂载超时（{connect_timeout}秒挂载点未就绪）")
                break

            # 读取输出（带超时，保持轮询节奏）
            try:
                line = output_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if line is None:
                continue
            line = line.rstrip("\r\n")
            if line:
                self.log(line)
            if any(kw.lower() in line.lower() for kw in self.FATAL_KEYWORDS):
                self._fatal_error = True
                self.log(f"致命错误（不重挂载）: {line}")
                self._terminate_proc()
                self._cleanup_askpass()
                self.set_status(STATUS_ERROR)
                return False
            if any(kw.lower() in line.lower() for kw in self.NETWORK_ERROR_KEYWORDS):
                self.log(f"网络错误: {line}")
                break

        # 超时 / stop_flag 触发
        self._terminate_proc()
        self._cleanup_askpass()
        return False

    def _unmount_existing(self, mp):
        """重挂载前清理：卸载已存在的 sshfs 挂载"""
        fusermount = find_fusermount()
        try:
            result = subprocess.run(
                [fusermount, "-u", mp],
                capture_output=True, text=True, timeout=10,
            )
            out = ((result.stdout or "") + (result.stderr or "")).strip()
            if out:
                self.log(f"清理挂载输出: {out}")
        except Exception as e:
            self.log(f"清理挂载 {mp} 失败: {e}")
        for _ in range(10):
            if not is_mount_active(mp):
                return True
            time.sleep(0.3)
        return not is_mount_active(mp)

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
        """挂载成功后持续监控，直到断开"""
        mp = normalize_mount_point(self.config.get("mount_point", ""))
        check_path = self.config.get("check_path", "") or ""

        output_queue = queue.Queue()

        def _reader():
            """在独立线程中读取 sshfs 输出，放入队列"""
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
                    # 心跳检测1：sshfs 进程是否存活
                    if self._proc is None or self._proc.poll() is not None:
                        self.log("心跳检测：sshfs 进程已退出")
                        break
                    # 心跳检测2：挂载点是否仍为 sshfs 挂载
                    if not is_sshfs_mount(mp):
                        self.log(f"心跳检测：挂载点 {mp} 不再是 sshfs 挂载，连接已断开")
                        break
                    last_heartbeat = time.time()
                continue

            # reader 线程结束（sshfs 进程退出）
            if line is None:
                if self._proc and self._proc.poll() is not None:
                    self.log(f"sshfs 进程退出，返回码: {self._proc.returncode}")
                break

            line = line.rstrip("\r\n")
            if line:
                self.log(line)

            # 检测致命错误
            if any(kw.lower() in line.lower() for kw in self.FATAL_KEYWORDS):
                self._fatal_error = True
                self.log(f"检测到致命错误: {line}")
                self.set_status(STATUS_ERROR)
                # 等待 reader 线程结束
                self._terminate_proc()
                reader_thread.join(timeout=2)
                return

            # 检测网络断开
            if any(kw.lower() in line.lower() for kw in self.NETWORK_ERROR_KEYWORDS):
                self.log("检测到网络断开")
                break

            # 挂载丢失也视为断开
            if not is_sshfs_mount(mp):
                self.log(f"挂载点 {mp} 已不可访问，连接已断开")
                break

        # 清理：终止 sshfs 进程，等待 reader 线程结束
        self._terminate_proc()
        reader_thread.join(timeout=2)

        if not self._stop_flag:
            self.log("挂载已断开")
            self.set_status(STATUS_REMOUNTING)

    def _wait_remount_interval(self):
        """等待重挂载间隔（指数退避）"""
        self._remount_count += 1
        base = self.config.get("remount_interval", 5)
        max_int = self.config.get("max_remount_interval", 30)
        # 指数退避：base * 2^(n-1)，上限 max_int
        interval = min(base * (2 ** (self._remount_count - 1)), max_int)
        self.set_status(STATUS_REMOUNTING)
        self.log(
            f"第 {self._remount_count} 次重挂载，等待 {interval} 秒后重试..."
        )
        # 分段 sleep，便于及时响应停止请求
        slept = 0
        while slept < interval and not self._stop_flag:
            time.sleep(0.5)
            slept += 0.5
