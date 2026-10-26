# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""单挂载工作线程：管理 sshfs-win.exe 子进程、自动重挂载、心跳检测

移植自 sshfs_auto_mount/mount_worker.py，仅调整导入路径。
"""
import os
import re
import sys
import time
import subprocess
import threading
import queue
from PySide6.QtCore import QThread, Signal


# WinFsp-FUSE 文件系统在某些 Python 进程中 os.path.exists 可能返回 False，
# 即使文件实际存在。这里提供多重检测方式作为后备。

def _net_use_status(drive_letter):
    """通过 net use 命令查询盘符是否被映射（不依赖文件系统 API）

    返回 (mapped: bool, remote: str)
      mapped=True 表示盘符被 net use 子系统管理（肯定被占用）
      remote 为远端路径（如 \\\\sshfs.k\\user@host\\share）
    """
    if os.name != "nt":
        return False, ""
    try:
        result = subprocess.run(
            ["net", "use", f"{drive_letter}:"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
        if result.returncode != 0:
            return False, ""
        # 解析 net use 输出，提取 Remote name
        remote = ""
        for line in (result.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("Remote name"):
                remote = line.split(None, 2)[-1] if len(line.split(None, 2)) > 2 else ""
                break
            # 备用解析：第二行通常是远端名
        return True, remote
    except Exception:
        return False, ""


def _cmd_if_exist(path):
    """通过 cmd /c if exist 检测路径是否存在（绕过 Python 文件系统 API）

    返回 True/False
    """
    if os.name != "nt":
        return False
    try:
        result = subprocess.run(
            ["cmd", "/c", "if", "exist", path, "echo", "_EXISTS_"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
        return "_EXISTS_" in (result.stdout or "")
    except Exception:
        return False


def is_drive_in_use(drive_letter):
    """检测盘符是否已被占用（多重检测）

    WinFsp-FUSE 文件系统上 os.path.exists 可能不可靠，
    依次尝试 os.path.exists / os.listdir / net use 三种方式。
    """
    drive_path = f"{drive_letter}:\\"
    # 方式 1: os.path.exists（最快）
    if os.path.exists(drive_path):
        return True
    # 方式 2: 尝试列出根目录（绕过 stat 缓存）
    try:
        os.listdir(drive_path)
        return True
    except Exception:
        pass
    # 方式 3: net use 命令（最可靠，但慢）
    mapped, _ = _net_use_status(drive_letter)
    return mapped


def is_mount_valid(drive_letter, check_path=""):
    """检测挂载是否已存在且有效（多重检测以提高可靠性）

    check_path 为空时仅检测盘符根目录是否可访问；
    check_path 非空时检测 {drive}:\\{check_path} 是否存在。
    check_path 支持以下输入格式（自动规范化）：
      - "backup_20260717"           （相对路径，推荐）
      - "Z:\\backup_20260717"       （绝对路径，自动剥离盘符前缀）
      - "Z:/backup_20260717"        （正斜杠，自动转换）

    检测顺序：
      1. os.path.exists
      2. os.listdir 遍历父目录查找目标条目
      3. cmd /c if exist（绕过 Python 文件系统 API）
      4. net use 检查盘符是否被映射（仅能确认盘符存在，无法验证 check_path）

    返回 (valid: bool, detail: str)
    """
    drive_root = f"{drive_letter}:\\"

    # 规范化 check_path
    sub = (check_path or "").replace("/", "\\").strip("\\")
    # 剥离任意盘符前缀（如 "Z:\" 或 "z:"），不区分大小写
    sub = re.sub(r"^[A-Za-z]:\\?", "", sub).strip("\\")
    check_full = os.path.join(drive_root, sub) if sub else drive_root

    # ---------- 步骤 1: 检测盘符根目录 ----------
    drive_accessible = False
    # 1a: os.path.exists
    if os.path.exists(drive_root):
        drive_accessible = True
    # 1b: os.listdir（绕过 stat 缓存）
    if not drive_accessible:
        try:
            os.listdir(drive_root)
            drive_accessible = True
        except Exception:
            pass
    # 1c: net use 后备
    drive_mapped_via_netuse = False
    if not drive_accessible:
        mapped, remote = _net_use_status(drive_letter)
        drive_mapped_via_netuse = mapped
        drive_accessible = mapped

    if not drive_accessible:
        return False, f"盘符 {drive_letter}: 不可访问（os.path.exists/listdir/net use 均失败）"

    # ---------- 步骤 2: 如果没有 check_path，盘符可访问即视为成功 ----------
    if not sub:
        if drive_mapped_via_netuse:
            return True, f"盘符 {drive_letter}: 已被 net use 映射（绕过文件系统 API）"
        return True, f"盘符 {drive_letter}: 已可访问"

    # ---------- 步骤 3: 验证 check_path ----------
    # 3a: os.path.exists
    if os.path.exists(check_full):
        return True, f"验证路径 {drive_letter}:\\{sub} 已存在 (os.path.exists)"
    # 3b: os.path.isdir
    if os.path.isdir(check_full):
        return True, f"验证路径 {drive_letter}:\\{sub} 已存在 (os.path.isdir)"
    # 3c: os.listdir 遍历父目录，查找最后一级条目
    try:
        parts = [p for p in sub.split("\\") if p]
        current = drive_root
        found_in_listdir = True
        for part in parts:
            entries = os.listdir(current)
            if part not in entries:
                found_in_listdir = False
                break
            current = os.path.join(current, part)
        if found_in_listdir:
            return True, f"验证路径 {drive_letter}:\\{sub} 已存在 (os.listdir 遍历)"
    except Exception as e:
        pass
    # 3d: cmd /c if exist（绕过 Python 文件系统 API，直接调用 cmd）
    if _cmd_if_exist(check_full):
        return True, f"验证路径 {drive_letter}:\\{sub} 已存在 (cmd if exist)"
    # 3e: PowerShell Test-Path（最后后备，慢但最可靠）
    if os.name == "nt":
        try:
            escaped = check_full.replace("'", "''")
            ps_cmd = "Test-Path -LiteralPath '{}'; exit 0".format(escaped)
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5,
            )
            if "True" in (result.stdout or ""):
                return True, f"验证路径 {drive_letter}:\\{sub} 已存在 (PowerShell Test-Path)"
        except Exception:
            pass

    # ---------- 步骤 4: 全部失败 ----------
    if drive_mapped_via_netuse:
        return False, (
            f"盘符 {drive_letter}: 已被 net use 映射，但验证路径 "
            f"{drive_letter}:\\{sub} 不存在（os.path.exists / listdir / cmd / PowerShell 均未检测到）"
        )
    return False, (
        f"盘符 {drive_letter}: 可访问，但验证路径 "
        f"{drive_letter}:\\{sub} 不存在（os.path.exists / listdir / cmd / PowerShell 均未检测到）"
    )


def _clear_drive(drive_letter, log_func=None):
    """尝试用 net use 清理已占用的盘符

    返回是否成功清理（或原本就未被占用）。
    """
    if not is_drive_in_use(drive_letter):
        return True
    if os.name != "nt":
        return False
    try:
        result = subprocess.run(
            ["net", "use", f"{drive_letter}:", "/delete"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
        )
        out = (result.stdout or "") + (result.stderr or "")
        if log_func:
            log_func(f"net use /delete 输出: {out.strip()}")
        # 等待盘符释放
        for _ in range(10):
            if not is_drive_in_use(drive_letter):
                return True
            time.sleep(0.3)
        return not is_drive_in_use(drive_letter)
    except Exception as e:
        if log_func:
            log_func(f"清理盘符 {drive_letter}: 失败: {e}")
        return False


def build_sshfs_args(config, sshfs_path):
    """根据挂载配置构建 sshfs-win.exe 命令参数列表

    命令格式:
        sshfs-win.exe svc \\{unc_prefix}\\{user}@{host}\\{path} {drive}: {password} [-o IdentityFile=...]
    """
    unc_prefix = config.get("unc_prefix", "sshfs.k")
    ssh_user = config.get("ssh_user", "")
    ssh_host = config.get("ssh_host", "")
    remote_path = config.get("remote_path", "")
    drive_letter = config.get("drive_letter", "Z")
    auth_mode = config.get("auth_mode", "key")
    password = config.get("password", "") or ""
    key_file = config.get("key_file", "") or ""

    # UNC 路径: \sshfs.k\user@host\path （单前导反斜杠）
    unc_path = f"\\{unc_prefix}\\{ssh_user}@{ssh_host}\\{remote_path}"

    args = [
        sshfs_path,
        "svc",
        unc_path,
        f"{drive_letter}:",
        password,
    ]
    # 密钥模式追加 IdentityFile
    if auth_mode == "key" and key_file:
        args.extend(["-o", f"IdentityFile={key_file}"])
    return args


# 挂载状态常量
STATUS_STOPPED = "stopped"
STATUS_MOUNTING = "mounting"
STATUS_MOUNTED = "mounted"
STATUS_REMOUNTING = "remounting"
STATUS_ERROR = "error"
STATUS_EXTERNAL = "external"  # 外部挂载（盘符已由其他途径挂载，本进程不监控）


class MountWorker(QThread):
    """单条挂载的工作线程

    信号:
        status_changed(str, str): mount_id, status
        log_message(str, str):    mount_id, message
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    # 不应重挂载的错误（认证/配置类）
    FATAL_KEYWORDS = [
        "Permission denied",
        "Authentication failed",
        "Could not read",
        "key_load",
        "no such file",
        "identity file",
        "IdentityFile",
    ]
    # 网络类错误（可重挂载）
    NETWORK_ERROR_KEYWORDS = [
        "Connection timed out",
        "Connection refused",
        "Connection reset",
        "Network is unreachable",
        "Software caused connection abort",
        "remote host",
        "Broken pipe",
    ]

    def __init__(self, config, sshfs_path=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.mount_id = config["id"]
        # 优先使用传入的 sshfs_path，否则用配置里的
        self.sshfs_path = sshfs_path or config.get("sshfs_path", "")
        self._stop_flag = False
        self._proc = None
        self._remount_count = 0
        self._external_mount = False  # 标记为外部挂载（不监控、不重挂载、停止时不卸载）
        self._last_status = STATUS_STOPPED  # 最近一次状态（供 manager 在线程退出后查询）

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
        # 外部挂载时不执行卸载（盘符不是本进程挂载的，由其他途径管理）
        if not self._external_mount:
            self._unmount()
        else:
            self._terminate_proc()
        self.set_status(STATUS_STOPPED)
        self.log("挂载已停止")

    def _terminate_proc(self):
        """终止 sshfs-win.exe 子进程"""
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
            except Exception as e:
                self.log(f"终止 sshfs-win 进程异常: {e}")
        self._proc = None

    def _unmount(self):
        """执行 net use 卸载盘符，并终止 sshfs-win.exe 进程"""
        drive_letter = self.config.get("drive_letter", "Z")
        # 先检查盘符是否存在，避免 net use 报错
        if is_drive_in_use(drive_letter):
            self.log(f"正在卸载盘符 {drive_letter}: ...")
            try:
                result = subprocess.run(
                    ["net", "use", f"{drive_letter}:", "/delete"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    timeout=10,
                )
                out = (result.stdout or "") + (result.stderr or "")
                if out.strip():
                    self.log(f"net use 输出: {out.strip()}")
            except Exception as e:
                self.log(f"卸载盘符 {drive_letter}: 失败: {e}")
            # 等待盘符释放
            for _ in range(10):
                if not is_drive_in_use(drive_letter):
                    break
                time.sleep(0.3)
        # 终止 sshfs-win.exe 进程
        self._terminate_proc()

    def run(self):
        """线程主循环：挂载 → 监控 → 断线重挂载"""
        self._stop_flag = False
        self._remount_count = 0
        self._external_mount = False

        while not self._stop_flag:
            if self._connect_once():
                # 外部挂载：盘符已由其他途径挂载，不监控、不重挂载、直接退出
                if self._external_mount:
                    self.log("盘符已由其他途径挂载，本进程不再监控（停止时不会卸载）")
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

        # 外部挂载时不执行卸载（盘符不是本进程挂载的）
        if not self._external_mount:
            self._unmount()

    def _should_remount(self):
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
        drive_letter = self.config.get("drive_letter", "Z")
        drive_path = f"{drive_letter}:\\"
        check_path = self.config.get("check_path", "") or ""

        # 挂载前检测：若验证路径已存在，视为挂载有效，跳过挂载
        drive_in_use = is_drive_in_use(drive_letter)
        self.log(
            f"挂载前检测: drive_letter={drive_letter}, check_path={check_path!r}, "
            f"is_drive_in_use={drive_in_use}"
        )
        if drive_in_use:
            valid, detail = is_mount_valid(drive_letter, check_path)
            self.log(f"挂载前 is_mount_valid 返回: valid={valid}, detail={detail}")
            if valid:
                # v1.0.2：检测到挂载已存在时，标记为外部挂载：
                # - 不进入监控（避免立即 break 触发重挂载）
                # - 不重挂载（无论 auto_remount 设置如何）
                # - 停止时不卸载（盘符不是本进程挂载的）
                self.log(f"检测到挂载已存在：{detail}，标记为外部挂载（不监控/不重挂载/不卸载）")
                self._external_mount = True
                self.set_status(STATUS_EXTERNAL)
                return True
            # 验证路径未通过，进入清理 + 重新挂载流程
            self.log(f"警告：{detail}，尝试清理盘符后重新挂载...")
            if _clear_drive(drive_letter, self.log):
                self.log(f"已清理盘符 {drive_letter}:，等待 1 秒...")
                time.sleep(1)
            else:
                self.log(f"错误：盘符 {drive_letter}: 已被占用且无法清理")
                self.set_status(STATUS_ERROR)
                return False

        # 密钥模式：检查密钥文件
        auth_mode = self.config.get("auth_mode", "key")
        key_file = self.config.get("key_file", "")
        if auth_mode == "key":
            if not key_file or not os.path.exists(key_file):
                self.log(f"错误：私钥文件不存在 {key_file}")
                self.set_status(STATUS_ERROR)
                return False

        # 检查 sshfs-win.exe 是否存在
        if not os.path.exists(self.sshfs_path):
            self.log(f"错误：找不到 sshfs-win.exe，路径 {self.sshfs_path}")
            self.set_status(STATUS_ERROR)
            return False

        self.set_status(STATUS_MOUNTING)
        self.log(
            f"正在挂载 {self.config.get('ssh_user', '')}@"
            f"{self.config.get('ssh_host', '')} -> {drive_letter}:"
        )

        args = build_sshfs_args(self.config, self.sshfs_path)
        self.log(f"执行命令: {' '.join(args)}")

        try:
            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except FileNotFoundError:
            self.log(f"错误：找不到 sshfs-win.exe，请检查路径 {self.sshfs_path}")
            self.set_status(STATUS_ERROR)
            return False
        except Exception as e:
            self.log(f"启动 sshfs-win 失败: {e}")
            self.set_status(STATUS_ERROR)
            return False

        # 挂载成功判断：等待几秒，检测盘符是否可访问
        connect_start = time.time()
        connect_timeout = 30
        # 先等 3 秒让挂载完成
        time.sleep(3)

        while not self._stop_flag:
            # 进程是否已退出
            if self._proc.poll() is not None:
                # 进程退出，读取输出看错误
                output = ""
                try:
                    output = self._proc.stdout.read() or ""
                except Exception:
                    pass
                if output.strip():
                    self.log(f"sshfs-win 输出: {output.strip()}")
                # 检测致命错误
                for kw in self.FATAL_KEYWORDS:
                    if kw.lower() in output.lower():
                        self.log(f"致命错误（不重挂载）: 检测到 '{kw}'")
                        self.set_status(STATUS_ERROR)
                        return False
                # 检测网络错误
                for kw in self.NETWORK_ERROR_KEYWORDS:
                    if kw.lower() in output.lower():
                        self.log(f"网络错误: 检测到 '{kw}'")
                        return False

                # 检测「盘符已被占用」错误（Status=80070050 / Cannot create WinFsp-FUSE）
                # 这种情况说明 Z: 被其他进程/会话占用了，通常就是已成功挂载的残留进程
                # 处理策略：
                #   1. 先等待几秒，尝试用多重检测验证 check_path 是否可访问
                #   2. 如果验证通过 → 视为挂载成功
                #   3. 如果验证失败但 skip_if_occupied=True → 视为挂载成功（盘符被占用必然意味着已挂载到正确位置）
                #   4. 如果 skip_if_occupied=False → 进入清理+重挂载流程
                if "80070050" in output or "Cannot create WinFsp-FUSE" in output:
                    skip_if_occupied = bool(self.config.get("skip_if_occupied", True))
                    self.log(
                        f"检测到盘符 {drive_letter}: 已被其他进程/会话占用 (Status=80070050)，"
                        f"等待 3 秒后重新验证 (skip_if_occupied={skip_if_occupied})..."
                    )
                    last_detail = ""
                    for _ in range(6):  # 最多等 3 秒
                        if self._stop_flag:
                            return False
                        time.sleep(0.5)
                        valid, detail = is_mount_valid(drive_letter, check_path)
                        last_detail = detail
                        if valid:
                            self.log(f"重新验证通过：{detail}，视为挂载成功")
                            self.set_status(STATUS_MOUNTED)
                            return True
                    # 3 秒后仍无法通过 check_path 验证
                    if skip_if_occupied:
                        # 盘符被占用必然意味着已挂载到正确位置（其他会话/进程的挂载）
                        # 标记为外部挂载：不监控、不重挂载、停止时不卸载
                        self.log(
                            f"盘符 {drive_letter}: 已被占用（多重检测未通过，但 Status=80070050 表明盘符已映射）。"
                            f"skip_if_occupied=True，视为外部挂载。"
                            f"如需挂载到其他网络位置，请在配置中选择其他盘符。"
                        )
                        # 终止本次启动的 sshfs-win 进程（已退出，但确保清理）
                        self._terminate_proc()
                        self._external_mount = True
                        self.set_status(STATUS_EXTERNAL)
                        return True
                    else:
                        self.log(
                            f"盘符被占用但验证路径不存在 (最后一次检测: {last_detail})，"
                            f"skip_if_occupied=False，将在重挂载前清理残留进程"
                        )
                        return False

                self.log(f"sshfs-win 进程退出，返回码: {self._proc.returncode}")
                return False

            # 盘符是否可访问
            if os.path.exists(drive_path):
                # 盘符可访问，进一步验证 check_path
                valid, detail = is_mount_valid(drive_letter, check_path)
                if valid:
                    self.set_status(STATUS_MOUNTED)
                    self.log(f"挂载成功: {detail}")
                    return True
                # 盘符可访问但 check_path 不存在，继续等待（可能还在初始化）
                if time.time() - connect_start > connect_timeout:
                    self.log(f"挂载超时（盘符可访问但 {detail}）")
                    self._terminate_proc()
                    return False

            # 超时检测
            if time.time() - connect_start > connect_timeout:
                self.log(f"挂载超时（{connect_timeout}秒盘符未就绪）")
                self._terminate_proc()
                return False

            time.sleep(1)

        # stop_flag 触发
        self._terminate_proc()
        return False

    def _monitor_until_disconnect(self):
        """挂载成功后持续监控，直到断开"""
        drive_letter = self.config.get("drive_letter", "Z")
        drive_path = f"{drive_letter}:\\"

        output_queue = queue.Queue()

        def _reader():
            """在独立线程中读取 sshfs-win 输出，放入队列"""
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
                    # 心跳检测1：sshfs-win.exe 进程是否存活
                    if self._proc is None or self._proc.poll() is not None:
                        self.log(f"心跳检测：sshfs-win 进程已退出")
                        break
                    # 心跳检测2：盘符是否可访问
                    if not os.path.exists(drive_path):
                        self.log(f"心跳检测：盘符 {drive_letter}: 不可访问，连接已断开")
                        break
                    last_heartbeat = time.time()
                continue

            # reader 线程结束（sshfs-win 进程退出）
            if line is None:
                if self._proc and self._proc.poll() is not None:
                    self.log(f"sshfs-win 进程退出，返回码: {self._proc.returncode}")
                break

            line = line.rstrip("\r\n")
            if line:
                self.log(line)

            # 检测致命错误
            if any(kw.lower() in line.lower() for kw in self.FATAL_KEYWORDS):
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

            # 盘符丢失也视为断开
            if not os.path.exists(drive_path):
                self.log(f"盘符 {drive_letter}: 不可访问，连接已断开")
                break

        # 清理：终止 sshfs-win 进程，等待 reader 线程结束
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
