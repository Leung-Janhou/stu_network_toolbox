# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 连接工作线程：net use 映射网络驱动器（查询 / 连接 / 断开 / 收养判定）

设计约定：
- net use 是当前用户会话操作，无需 UAC 提权（与 smb_service 的提权链路不同）；
- 服务器不可达时 net use 可能长时间等待，连接/断开动作放 QThread 执行；
- 守门（check_ownership）：断开前必须 盘符+远端路径 与配置一致，
  绝不断开用户自己映射的、与本应用配置无关的连接；
- 收养（adopt）：启动时发现盘符已映射且远端路径匹配配置 → 直接接管监控；
- 密码不进命令行历史以外的位置：以 argv 传给 net use（进程参数瞬时存在，
  与 net use 的常规用法一致；如需更高要求可改用 `cmdkey` + 交互输入）。
"""
import re
import subprocess

from PySide6.QtCore import QThread, Signal

# 状态常量（风格与 smb_service 一致）
STATUS_DISCONNECTED = "disconnected"   # 未映射
STATUS_CONNECTING = "connecting"       # 连接中
STATUS_CONNECTED = "connected"         # 已映射
STATUS_RECONNECTING = "reconnecting"   # 掉线重连中
STATUS_ERROR = "error"                 # 操作失败
STATUS_EXTERNAL = "external"           # 盘符被其他连接占用（非本应用）


def _run_cmd(args, timeout=30):
    """执行一次性命令并返回 (returncode, stdout)。统一 CREATE_NO_WINDOW / utf-8 约定"""
    try:
        result = subprocess.run(
            args,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=timeout,
        )
        return result.returncode, result.stdout or ""
    except subprocess.TimeoutExpired:
        return -1, "命令超时"
    except Exception as e:
        return -1, str(e)


def normalize_server_path(server):
    r"""规范化远端路径：\\HOST\Share → 小写、去尾部反斜杠（SMB 不区分大小写）"""
    s = (server or "").strip().rstrip("\\")
    return s.lower()


def parse_net_use(out):
    """解析 `net use` 输出 → {盘符(如 'Z:'): 远端路径}

    兼容中英文表头；行形态: `Z:        \\\\host\\share   ...`
    """
    drives = {}
    for line in out.splitlines():
        line = line.rstrip()
        m = re.match(r"^([A-Za-z]:)\s+(\S)", line)
        if not m:
            continue
        drive = m.group(1).upper()
        rest = line[m.end(1):].strip()
        # 远端路径是第一个以 \\ 开头的字段；状态列（已连接/Disconnected）在前
        parts = rest.split()
        remote = ""
        for p in parts:
            if p.startswith("\\\\"):
                remote = p
                break
        if remote:
            drives[drive] = remote
    return drives


def query_connections():
    """`net use` → {盘符: 远端路径（原样大小写）}"""
    code, out = _run_cmd(["net", "use"], timeout=15)
    if code != 0:
        return {}
    return parse_net_use(out)


def check_ownership(cfg, connections=None):
    """守门纯函数：判定盘符上的连接是否属于本配置

    校验：
      1. 盘符已在 net use 列表中
      2. 远端路径与配置 server_path 一致（大小写不敏感、去尾反斜杠）
    返回 (ok: bool, reason: str)
    """
    conns = connections if connections is not None else query_connections()
    drive = (cfg.get("drive_letter", "") or "").strip().rstrip(":").upper()
    drive_colon = f"{drive}:"
    if drive_colon not in conns:
        return False, f"盘符 {drive_colon} 当前没有映射"
    want = normalize_server_path(cfg.get("server_path", ""))
    got = normalize_server_path(conns[drive_colon])
    if not want or got != want:
        return False, (
            f"盘符 {drive_colon} 映射的是 {conns[drive_colon]}，与配置 {cfg.get('server_path', '')} "
            "不一致（非本应用的连接），拒绝断开"
        )
    return True, "配置匹配，属本应用连接"


class SmbConnectWorker(QThread):
    """一次性连接/断开动作线程（net use 可能因服务器不可达而等待）"""

    log_message = Signal(str)
    op_done = Signal(str, bool, str)   # action("connect"/"disconnect"), ok, message

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self._cfg = dict(cfg or {})

    def run(self):
        cfg = self._cfg
        action = cfg.get("action", "")
        drive = (cfg.get("drive_letter", "") or "").strip().rstrip(":").upper()
        drive_colon = f"{drive}:"
        server = (cfg.get("server_path", "") or "").strip()
        try:
            if action == "connect":
                self.log_message.emit(f"正在连接 {server} → {drive_colon} …")
                # 已有同盘符连接：先删除（守门）再连，保证落到配置指定的位置
                ok, reason = check_ownership(cfg)
                if ok:
                    self.log_message.emit(f"{drive_colon} 已存在本配置的连接，先断开再重连…")
                    _run_cmd(["net", "use", drive_colon, "/delete", "/y"], timeout=30)
                elif drive_colon in query_connections():
                    self.op_done.emit(
                        action, False,
                        f"{drive_colon} 已被其他连接占用（{reason}），未执行连接"
                    )
                    return
                args = ["net", "use", drive_colon, server]
                user = (cfg.get("username", "") or "").strip()
                pwd = cfg.get("password", "") or ""
                if user:
                    args += ["/user:", user]
                    if pwd:
                        args.append(pwd)
                code, out = _run_cmd(args, timeout=60)
                out = out.strip()
                if code != 0:
                    self.op_done.emit(action, False, f"连接失败: {out or f'退出码 {code}'}")
                    return
                # 复核
                conns = query_connections()
                ok2, _ = check_ownership(cfg, connections=conns)
                if ok2:
                    self.op_done.emit(action, True, f"已连接 {server} → {drive_colon}")
                else:
                    self.op_done.emit(action, False, f"连接命令成功但复核失败（{drive_colon} 未在映射表中）")
            elif action == "disconnect":
                ok, reason = check_ownership(cfg)
                if not ok:
                    self.log_message.emit(f"[守门] 拒绝断开: {reason}")
                    self.op_done.emit(action, False, f"安全守门拒绝: {reason}")
                    return
                self.log_message.emit(f"正在断开 {drive_colon}（{server}）…")
                code, out = _run_cmd(["net", "use", drive_colon, "/delete", "/y"], timeout=30)
                if code != 0:
                    self.op_done.emit(action, False, f"断开失败: {out.strip() or f'退出码 {code}'}")
                    return
                conns = query_connections()
                if drive_colon not in conns:
                    self.op_done.emit(action, True, f"已断开 {drive_colon}")
                else:
                    self.op_done.emit(action, False, f"断开命令已执行，但 {drive_colon} 仍在映射表中")
            else:
                self.op_done.emit(action, False, f"未知操作: {action}")
        except Exception as e:
            self.op_done.emit(action, False, f"执行异常: {e}")
