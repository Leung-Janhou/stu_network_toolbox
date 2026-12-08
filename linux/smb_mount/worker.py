# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""单挂载工作线程：通过 pkexec + mount.cifs 挂载 SMB 网络共享、心跳检测、自动重挂载

与 sshfs_mount/worker.py 的关键差异：
- mount.cifs 需要 root 权限，通过 pkexec 提权（polkit 弹出系统认证框），
  与 sshfs 的用户态 FUSE 不同——没有常驻子进程，挂载即进程退出。
- 挂载成败判定：/proc/self/mounts 中出现 cifs 条目（轮询，最多 30 秒）；
  心跳监控只依赖挂载表 + 验证路径，无进程存活检测。
- 密码不进命令行：写入临时 credentials 文件（mkstemp + 0700），挂载完成后删除
  （范本：sshfs_mount/worker.py 的 _prepare_askpass）。
- 卸载由 manager 驱动（_UnmountThread + 模块级 unmount_cifs，三级递进：
  umount → umount -f → umount -l），卸载前必须通过 check_ownership 三重守门。
- 挂载点含空格（如 /run/media/<user>/Project Woking）完全支持：
  进程参数为 argv 列表直传，不经 shell 拼接。
"""
import os
import re
import shutil
import time
import subprocess
import tempfile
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
    """还原 /proc/mounts 中的转义（空格 \\040、制表符 \\011 等）"""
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


def is_cifs_mount(mp):
    """挂载点是否为 cifs 挂载"""
    fs = get_mount_fs(mp)
    return bool(fs and "cifs" in fs)


def is_mount_valid(mp, check_path=""):
    """检测挂载点是否可访问；check_path 非空时同时验证子路径存在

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


def resolve_mount_cifs():
    """解析 mount.cifs 绝对路径（pkexec 需要完整路径）；找不到返回 None"""
    return shutil.which("mount.cifs")


def resolve_pkexec():
    """解析 pkexec 绝对路径；找不到返回 None"""
    return shutil.which("pkexec")


def get_mount_source(mp):
    """返回挂载在 mp 上的设备源字段（如 //192.168.82.1/ProjectWoking）；未挂载返回 None"""
    try:
        with open("/proc/self/mounts", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and _unescape_mount_field(parts[1]) == mp:
                    return _unescape_mount_field(parts[0])
    except OSError:
        pass
    return None


def normalize_server_path(server):
    """规范化服务器路径用于比对：去空白与尾部斜杠"""
    return (server or "").strip().rstrip("/")


def check_ownership(cfg, mp=None):
    """三重守门：判定已存在的挂载是否属于本应用配置（纯函数，任意线程可调）

    校验全部通过才认定为「本应用的挂载」：
      1. 挂载点文件系统必须是 cifs（物理盘 ext4/ntfs、nfs 等一律拒绝）
      2. 实际挂载点与配置 mount_point 一致（含空格经转义还原后比对）
      3. 实际设备源（//服务器/共享）与配置 server_path 一致

    返回 (ok: bool, reason: str, mp: str)。任何卸载入口都必须先过此关。
    """
    mp = mp or normalize_mount_point(cfg.get("mount_point", ""))
    fs = get_mount_fs(mp)
    if fs is None:
        return False, "挂载点未处于挂载状态", mp
    if "cifs" not in fs:
        # 物理磁盘（ext4/ntfs/vfat…）或其他网络文件系统，绝不触碰
        return False, f"挂载点文件系统为 {fs}（非 cifs），为保护物理盘拒绝卸载", mp
    src = normalize_server_path(get_mount_source(mp))
    want = normalize_server_path(cfg.get("server_path", ""))
    if not want or src != want:
        return False, f"挂载源 {src or '未知'} 与配置 {want} 不一致（其他渠道挂载），拒绝卸载", mp
    return True, "配置匹配，属本应用挂载", mp


def unmount_cifs(mp, force=False, log_fn=None):
    """卸载 cifs 挂载点，三级递进：umount →（force 时）umount -f → umount -l

    阻塞式（含 pkexec 认证等待与挂载表轮询），调用方须放在线程里执行。
    返回 (ok: bool, detail: str)。
    """
    pkexec = resolve_pkexec()
    if not pkexec:
        return False, "pkexec 不可用，无法卸载（可手动执行: sudo umount）"

    steps = [[pkexec, "umount", mp]]
    if force:
        steps.append([pkexec, "umount", "-f", mp])
    steps.append([pkexec, "umount", "-l", mp])

    detail = ""
    for i, args in enumerate(steps):
        if i == 1:
            label = "强制卸载(-f)"
        elif i == len(steps) - 1 and force:
            label = "惰性卸载(-l)兜底"
        else:
            label = "卸载"
        if log_fn:
            log_fn(f"{label} {mp}（需要管理员认证）…")
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, timeout=120,
            )
            detail = ((result.stdout or "") + (result.stderr or "")).strip()
            if detail and log_fn:
                log_fn(f"{label} 输出: {detail}")
        except Exception as e:
            return False, f"{label}执行失败: {e}"
        # 等挂载点从挂载表消失（最多 3 秒；-l 立即脱钩）
        for _ in range(10):
            if not is_mount_active(mp):
                return True, f"{label}成功"
            time.sleep(0.3)
    return False, f"卸载后挂载点仍存在（可能被进程顽固占用）: {detail}"


# 状态常量（与 sshfs_mount 保持同一套语义）
STATUS_STOPPED = "stopped"
STATUS_MOUNTING = "mounting"
STATUS_MOUNTED = "mounted"
STATUS_REMOUNTING = "remounting"
STATUS_ERROR = "error"
STATUS_EXTERNAL = "external"

# 致命错误关键词（出现即不重挂载，多为凭据/参数/权限问题）
FATAL_KEYWORDS = [
    "Password required", "mount error(13)", "Permission denied",
    "mount error(2)", "Bad UNC", "Host is down",
    "not authorized", "is not auth", "Cancellation", "dismissed",
    "No such file or directory", "mount.cifs not found",
]

# 网络类错误关键词（可重挂载）
NETWORK_ERROR_KEYWORDS = [
    "Host is down", "Connection refused", "Connection timed out",
    "Network is unreachable", "No route to host", "mount error(112)",
    "mount error(101)",
]

# polkit 认证被用户取消时的退出码
PKEXEC_CANCEL_CODES = (126, 127, 3)


class SmbMountWorker(QThread):
    """单条 SMB 挂载的工作线程

    信号:
        status_changed(str, str): mount_id, status
        log_message(str, str):    mount_id, message
    """

    status_changed = Signal(str, str)
    log_message = Signal(str, str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = dict(config or {})
        self.mount_id = self.config.get("id", "")
        self._stop_flag = False
        self._proc = None
        self._cred_file = None
        self._last_status = STATUS_STOPPED
        self._fatal_error = False
        self._external_mount = False
        self._remount_count = 0
        self._adopt = False  # True 时遇到配置匹配的已有挂载直接接管监控，不重复挂载

    # ---------------- 基础工具 ----------------
    def set_status(self, status):
        """设置状态并缓存（线程退出后 manager 仍可查询）"""
        self._last_status = status
        self.status_changed.emit(self.mount_id, status)

    def log(self, message):
        """记录带时间戳的日志"""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_message.emit(self.mount_id, f"[{stamp}] {message}")

    def stop(self):
        """协作停止（分段 sleep 保证及时退出）"""
        self._stop_flag = True

    def _sleep(self, seconds):
        """可中断的分段睡眠"""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop_flag:
                return False
            time.sleep(min(0.5, max(0.05, end - time.time())))
        return not self._stop_flag

    # ---------------- 凭据临时文件（仿 _prepare_askpass 范本） ----------------
    def _prepare_credentials(self):
        """生成 mount.cifs 的 credentials 临时文件（mkstemp + 0700），返回路径"""
        cfg = self.config
        lines = []
        user = (cfg.get("username") or "").strip()
        pwd = cfg.get("password") or ""
        domain = (cfg.get("domain") or "").strip()
        if user:
            lines.append(f"username={user}")
        if pwd:
            lines.append(f"password={pwd}")
        if domain:
            lines.append(f"domain={domain}")
        fd, path = tempfile.mkstemp(prefix="stu_nt_smbcred_", suffix=".cred")
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(path, 0o700)
        self._cred_file = path
        return path

    def _cleanup_credentials(self):
        """删除临时 credentials 文件"""
        if self._cred_file:
            try:
                os.unlink(self._cred_file)
            except OSError:
                pass
            self._cred_file = None

    # ---------------- 挂载点目录 ----------------
    def _ensure_mount_point(self, mp):
        """确保挂载点目录存在；普通权限创建失败（如 /run/media 下）则提权创建"""
        if os.path.isdir(mp):
            return True
        try:
            os.makedirs(mp, exist_ok=True)
            return True
        except OSError:
            pass
        pkexec = resolve_pkexec()
        if not pkexec:
            self.log("无法创建挂载点目录且 pkexec 不可用")
            return False
        self.log(f"普通权限无法创建 {mp}，尝试通过 pkexec 创建…")
        try:
            result = subprocess.run(
                [pkexec, "mkdir", "-p", mp],
                capture_output=True, text=True, timeout=120,
            )
            return os.path.isdir(mp)
        except Exception as e:
            self.log(f"创建挂载点失败: {e}")
            return False

    # ---------------- 挂载 ----------------
    def _do_mount_once(self, mp, mount_cifs, pkexec):
        """执行一次 pkexec mount.cifs 并等待结果。返回 (ok: bool, fatal: bool, detail: str)"""
        cred = self._prepare_credentials()
        options = [
            f"credentials={cred}",
            f"uid={os.getuid()}",
            f"gid={os.getgid()}",
            "iocharset=utf8",
            "file_mode=0755",
            "dir_mode=0755",
        ]
        vers = (self.config.get("vers") or "auto").strip()
        if vers and vers.lower() != "auto":
            options.append(f"vers={vers}")
        extra = (self.config.get("extra_options") or "").strip()
        if extra:
            for item in extra.split(","):
                item = item.strip()
                if item and item not in options:
                    options.append(item)

        args = [pkexec, mount_cifs, self.config.get("server_path", ""), mp, "-o", ",".join(options)]
        self.log(f"执行: pkexec mount.cifs {self.config.get('server_path', '')} {mp}")
        try:
            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
            )
        except Exception as e:
            return False, True, f"启动 mount.cifs 失败: {e}"

        # pkexec 会弹 polkit 认证框，等待用户响应（最长 300 秒，期间可停止）
        waited = 0
        while self._proc.poll() is None:
            if self._stop_flag:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
                return False, False, "已停止"
            time.sleep(0.5)
            waited += 0.5
            if waited >= 300:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
                return False, False, "pkexec 等待超时"

        returncode = self._proc.returncode
        output = (self._proc.stdout.read() or "").strip() if self._proc.stdout else ""
        self._proc = None
        if output:
            self.log(f"mount.cifs 输出: {output}")

        # 用户取消 polkit 认证框
        if returncode in PKEXEC_CANCEL_CODES or "Cancellation" in output or "dismissed" in output:
            return False, True, "用户取消了管理员认证"

        # 轮询 /proc/self/mounts 确认挂载出现（最多 10 秒）
        for _ in range(20):
            if is_cifs_mount(mp):
                return True, False, "挂载成功"
            if self._stop_flag:
                return False, False, "已停止"
            time.sleep(0.5)

        # 失败分类
        detail = output or f"mount.cifs 退出码 {returncode}，挂载未出现"
        fatal = any(k.lower() in detail.lower() for k in FATAL_KEYWORDS)
        return False, fatal, detail

    # ---------------- 单次连接 ----------------
    def _connect_once(self):
        """执行一次挂载尝试。返回 True 表示流程结束（成功/外部/致命错误），False 表示可重试"""
        cfg = self.config
        mp = normalize_mount_point(cfg.get("mount_point", ""))
        server = (cfg.get("server_path") or "").strip()
        mount_cifs = resolve_mount_cifs()
        pkexec = resolve_pkexec()

        if not server or not server.startswith("//"):
            self.set_status(STATUS_ERROR)
            self.log("服务器路径无效，须以 // 开头（如 //192.168.82.1/ProjectWoking）")
            return True
        if not mount_cifs:
            self.set_status(STATUS_ERROR)
            self.log("未找到 mount.cifs，请先安装: sudo apt install cifs-utils")
            return True
        if not pkexec:
            self.set_status(STATUS_ERROR)
            self.log("未找到 pkexec（需要 policykit-1），桌面环境一般自带")
            return True
        if not self._ensure_mount_point(mp):
            self.set_status(STATUS_ERROR)
            return True

        # 挂载点已是 cifs 挂载 → 三重守门判定「收养」或「外部」
        if is_cifs_mount(mp):
            ok, reason, _ = check_ownership(cfg, mp=mp)
            if ok and self._adopt:
                self.set_status(STATUS_MOUNTED)
                self.log("检测到配置匹配的已有挂载，已接管监控（不重复挂载）")
                return True  # 进入心跳监控；后续可正常卸载
            self.set_status(STATUS_EXTERNAL)
            self._external_mount = True
            if ok:
                self.log(f"挂载点 {mp} 为本应用配置匹配的挂载，但本次未请求接管，按外部挂载处理")
            else:
                self.log(f"挂载点 {mp} 为外部 cifs 挂载（{reason}），不监控、不卸载")
            return True
        # 被其他文件系统占用 → 报错
        if is_mount_active(mp):
            fs = get_mount_fs(mp)
            self.set_status(STATUS_ERROR)
            self.log(f"挂载点 {mp} 已被其他文件系统占用（{fs}），请更换挂载点或先卸载")
            return True

        self.set_status(STATUS_MOUNTING)
        self.log(f"开始挂载 {server} -> {mp}")
        ok, fatal, detail = self._do_mount_once(mp, mount_cifs, pkexec)
        self._cleanup_credentials()

        if self._stop_flag:
            return True
        if ok:
            valid, vdetail = is_mount_valid(mp, cfg.get("check_path", ""))
            self.log(vdetail)
            self.set_status(STATUS_MOUNTED)
            return True

        self.set_status(STATUS_ERROR)
        self.log(f"挂载失败: {detail}")
        if fatal:
            self._fatal_error = True
            return True
        return False  # 可重试

    # ---------------- 监控 ----------------
    def _monitor(self, mp):
        """挂载后心跳监控：挂载表 + 验证路径；掉线且启用自动重挂载时返回重试"""
        check_path = self.config.get("check_path", "")
        idle_seconds = 5
        while not self._stop_flag:
            if not is_cifs_mount(mp):
                self.log("检测到挂载已断开")
                return False
            valid, detail = is_mount_valid(mp, check_path)
            if not valid:
                self.log(f"挂载验证失败: {detail}")
                return False
            # 分段睡眠
            end = time.time() + idle_seconds
            while time.time() < end:
                if self._stop_flag:
                    return True
                time.sleep(0.5)
        return True

    def _backoff_seconds(self):
        """指数退避：interval * 2^(n-1)，封顶 max_remount_interval"""
        base = max(1, int(self.config.get("remount_interval", 5)))
        cap = max(base, int(self.config.get("max_remount_interval", 30)))
        return min(base * (2 ** max(0, self._remount_count - 1)), cap)

    # ---------------- 主循环 ----------------
    def run(self):
        """线程主循环：挂载 → 心跳监控 → （可选）断线自动重挂载"""
        self._stop_flag = False
        self._fatal_error = False
        self._remount_count = 0
        self._external_mount = False

        mp = normalize_mount_point(self.config.get("mount_point", ""))
        auto_remount = bool(self.config.get("auto_remount", True))
        max_remount = int(self.config.get("max_remount", 0))  # 0=无限

        while not self._stop_flag:
            if self._connect_once():
                if self._external_mount:
                    self.log("外部挂载不监控、停止时也不会卸载")
                    break
                if self._fatal_error:
                    break
                # 挂载成功
                self._remount_count = 0
                alive = self._monitor(mp)
                if self._stop_flag or alive:
                    break
            else:
                if self._stop_flag or self._fatal_error:
                    break

            # 走到这里说明掉线且需要重挂载
            if not auto_remount:
                self.log("未启用自动重挂载，停止监控")
                break
            if max_remount and self._remount_count >= max_remount:
                self.log(f"已达到最大重挂载次数（{max_remount}），停止")
                self.set_status(STATUS_ERROR)
                break

            self._remount_count += 1
            wait = self._backoff_seconds()
            self.set_status(STATUS_REMOUNTING)
            self.log(f"第 {self._remount_count} 次重挂载，{wait} 秒后重试…")
            if not self._sleep(wait):
                break

        # 退出前清理凭据文件
        self._cleanup_credentials()
