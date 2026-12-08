# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务工作线程：状态查询（非提权）与启动/停止（UAC 提权）

设计约定：
- 查询类命令（sc query / net share / socket 测 445）普通权限即可，走 CREATE_NO_WINDOW；
- 变更类操作（启停服务 / 防火墙 / 共享增删）需要管理员权限，
  生成临时 .ps1（写明全部步骤并把结果落到临时结果文件），
  由 PowerShell `Start-Process -Verb RunAs -Wait` 提权执行后回读结果，临时文件用完即删。
- 注意提权会话隔离：提权进程的 stdout 不可回传，只能经结果文件交换。
"""
import os
import re
import socket
import subprocess
import tempfile

from PySide6.QtCore import QThread, Signal

# 服务名与默认值（防火墙规则名 / 子网可由配置覆盖，见 manager）
SERVICE_NAME = "LanmanServer"
SMB_PORT = 445

# 状态常量（与项目其他模块一致的字符串风格）
STATUS_STOPPED = "stopped"      # 服务已停止
STATUS_RUNNING = "running"      # 服务运行中
STATUS_STARTING = "starting"    # 正在启动（提权执行中）
STATUS_STOPPING = "stopping"    # 正在停止（提权执行中）
STATUS_ERROR = "error"          # 操作失败
STATUS_UNKNOWN = "unknown"      # 无法确定


def _run_cmd(args, timeout=10):
    """执行一次性命令并返回 (returncode, stdout)。统一 CREATE_NO_WINDOW / utf-8 约定"""
    try:
        result = subprocess.run(
            args,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=timeout,
        )
        return result.returncode, result.stdout or ""
    except Exception as e:
        return -1, str(e)


def query_service_state():
    """sc query LanmanServer → RUNNING / STOPPED / unknown"""
    code, out = _run_cmd(["sc", "query", SERVICE_NAME], timeout=8)
    if code != 0:
        return STATUS_UNKNOWN
    m = re.search(r"STATE\s+:.*?\b(\d+)\s+([A-Z_]+)", out)
    if not m:
        return STATUS_UNKNOWN
    return STATUS_RUNNING if m.group(2) == "RUNNING" else STATUS_STOPPED


def query_port_445():
    """本机回环探测 445 端口是否监听"""
    try:
        s = socket.create_connection(("127.0.0.1", SMB_PORT), timeout=1)
        s.close()
        return True
    except Exception:
        return False


def query_shares():
    """net share → {共享名: 资源路径}（共享名通常为 ASCII；中文表头行会被跳过）"""
    code, out = _run_cmd(["net", "share"], timeout=8)
    shares = {}
    if code != 0:
        return shares
    for line in out.splitlines():
        line = line.strip()
        if not line or set(line) == {"-"}:
            continue
        # 跳过本地化表头 / 结尾提示行
        low = line.lower()
        if ("share name" in low) or ("资源" in line) or ("命令成功完成" in line) \
                or ("successfully" in low) or ("列出" in line) or ("there are no entries" in low):
            continue
        parts = line.split(None, 1)
        name = parts[0]
        if not re.match(r"^[A-Za-z0-9_$.\-]+$", name):
            continue
        resource = parts[1].strip() if len(parts) > 1 else ""
        shares[name] = resource
    return shares


def query_fw_rule(rule_name):
    """netsh 查询防火墙规则是否存在 → bool"""
    code, _ = _run_cmd(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
        timeout=8,
    )
    return code == 0


def query_status(cfg):
    """汇总状态查询。cfg: {share_name, share_path, fw_rule, fw_subnet}"""
    service = query_service_state()
    port445 = query_port_445()
    shares = query_shares()
    share_name = cfg.get("share_name", "")
    return {
        "service": service,
        "port445": port445,
        "shares": shares,
        "share_present": share_name in shares if share_name else False,
        "fw_rule": query_fw_rule(cfg.get("fw_rule", "")) if cfg.get("fw_rule") else False,
        "share_name": share_name,
        "share_path": cfg.get("share_path", ""),
    }


class SmbQueryThread(QThread):
    """一次性状态查询线程（由 manager 的 QTimer 周期触发，避免阻塞 UI）"""

    result_ready = Signal(dict)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self._cfg = dict(cfg or {})

    def run(self):
        try:
            self.result_ready.emit(query_status(self._cfg))
        except Exception:
            self.result_ready.emit({
                "service": STATUS_UNKNOWN, "port445": False, "shares": {},
                "share_present": False, "fw_rule": False,
                "share_name": self._cfg.get("share_name", ""),
                "share_path": self._cfg.get("share_path", ""),
            })


class SmbActionWorker(QThread):
    """提权执行 SMB 启动/停止操作

    信号:
        log_message(str):   过程日志（带时间戳由 manager 处理或直接带）
        op_done(str, bool, str): 操作名("start"/"stop"), 是否成功, 消息
    """

    log_message = Signal(str)
    op_done = Signal(str, bool, str)

    def __init__(self, action, cfg, parent=None):
        super().__init__(parent)
        self._action = action                       # "start" / "stop"
        self._cfg = dict(cfg or {})
        self._stop_flag = False

    def stop(self):
        """协作停止（提权进程本身无法安全中断，仅停止后续日志）"""
        self._stop_flag = True

    # ---------------- 临时文件辅助 ----------------
    def _write_temp(self, suffix, content, encoding="utf-8"):
        fd, path = tempfile.mkstemp(suffix=suffix, dir=tempfile.gettempdir())
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
        return path

    def _cleanup_temp(self, *paths):
        for p in paths:
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass

    # ---------------- 提权执行 ----------------
    def _run_elevated(self, ps_body, timeout=300):
        """生成临时 .ps1（结果落临时文件）→ UAC 提权执行 → 回读结果

        返回 (ok: bool, message: str)
        """
        ps_path = out_path = None
        try:
            out_path = self._write_temp(".txt", "", encoding="utf-8")
            # 结果文件路径中的反斜杠转义为 PowerShell 单引号字符串安全形态
            out_ps = out_path.replace("\\", "\\\\")
            script = (
                "try {\n"
                + ps_body
                + f"\n  Set-Content -Path '{out_ps}' -Value 'OK' -Encoding utf8\n"
                "} catch {\n"
                + f"  Set-Content -Path '{out_ps}' -Value ('FAIL:' + $_.Exception.Message) -Encoding utf8\n"
                + "}\n"
            )
            # utf-8-sig（带 BOM）确保 Windows PowerShell 5.1 正确解析
            ps_path = self._write_temp(".ps1", script, encoding="utf-8-sig")

            self.log_message.emit("正在请求管理员权限（请在 UAC 弹窗中选择“是”）…")
            code, out = _run_cmd([
                "powershell", "-NoProfile", "-Command",
                (
                    "Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                    "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','"
                    + ps_path.replace("\\", "\\\\")
                    + "'"
                ),
            ], timeout=timeout)

            if code != 0:
                # 常见：用户在 UAC 弹窗点了“否”
                return False, "提权未执行（UAC 被取消或被策略拒绝）"

            if not os.path.exists(out_path):
                return False, "提权进程未写出结果文件（可能中途退出）"

            with open(out_path, "r", encoding="utf-8-sig", errors="replace") as f:
                content = (f.read() or "").strip()
            if content.startswith("OK"):
                return True, "操作成功"
            return False, content or "操作失败（无错误详情）"
        except subprocess.TimeoutExpired:
            return False, "提权执行超时"
        except Exception as e:
            return False, f"提权执行异常: {e}"
        finally:
            self._cleanup_temp(ps_path, out_path)

    # ---------------- 两种动作的 ps1 正文 ----------------
    def _build_start_script(self):
        share_name = self._cfg.get("share_name", "").strip()
        share_path = (self._cfg.get("share_path", "") or "").strip()
        fw_rule = self._cfg.get("fw_rule", "").strip()
        subnet = self._cfg.get("fw_subnet", "").strip()
        smb_user = (self._cfg.get("smb_user", "") or "").strip()
        smb_pass = self._cfg.get("smb_pass", "") or ""
        # 去掉路径尾部的反斜杠（net share 接受 F:\ 亦可，但统一后更好比较）
        share_path_ps = share_path.rstrip("\\")
        # PS 单引号字符串转义
        smb_pass_ps = smb_pass.replace("'", "''")

        lines = [
            "# 启动 SMB 服务并创建共享",
            f"Set-Service -Name {SERVICE_NAME} -StartupType Automatic",
            f"Start-Service -Name {SERVICE_NAME}",
            "# 防火墙规则（仅允许指定子网访问 445）",
            f"Remove-NetFirewallRule -DisplayName '{fw_rule}' -ErrorAction SilentlyContinue",
            (
                f"New-NetFirewallRule -DisplayName '{fw_rule}' -Direction Inbound "
                f"-Protocol TCP -LocalPort {SMB_PORT} -RemoteAddress '{subnet}' "
                f"-Action Allow -Profile Any | Out-Null"
            ),
        ]

        if smb_user:
            # 专用本地账号模式：创建/更新账号 → NTFS 授权 → 共享定向授权
            # （微软账号的 PIN 对 SMB 无效；专用账号凭据固定，与登录方式解耦）
            lines += [
                "# 创建/更新 SMB 专用本地账号",
                (
                    f"$u = '{smb_user}'; $p = ConvertTo-SecureString '{smb_pass_ps}' "
                    f"-AsPlainText -Force"
                ),
                (
                    f"if (Get-LocalUser -Name $u -ErrorAction SilentlyContinue) {{ "
                    f"Set-LocalUser -Name $u -Password $p }} else {{ "
                    f"New-LocalUser -Name $u -Password $p -PasswordNeverExpires:$true | Out-Null }}"
                ),
                (
                    f"if ((Get-LocalUser -Name $u).PasswordNeverExpires -eq $false) {{ "
                    f"Set-LocalUser -Name $u -PasswordNeverExpires:$true }}"
                ),
                f"icacls '{share_path_ps}' /grant '{smb_user}:(OI)(CI)F' | Out-Null",
                "# 删除同名旧共享（如存在）后按专用账号重建",
                f"net share {share_name} /delete /y >$null 2>&1",
                f"net share {share_name}={share_path_ps} /grant:{smb_user},FULL",
            ]
        else:
            # 未配置专用账号 → 沿用 Everyone 授权
            lines += [
                "# 删除同名旧共享（如存在）后重建（Everyone 授权）",
                f"net share {share_name} /delete /y >$null 2>&1",
                f"net share {share_name}={share_path_ps} /grant:Everyone,FULL",
            ]
        return "\n".join(lines)

    def _build_stop_script(self):
        share_name = self._cfg.get("share_name", "").strip()
        lines = [
            "# 关闭 SMB：删除共享并停止服务",
            f"net share {share_name} /delete /y",
            f"Stop-Service -Name {SERVICE_NAME} -Force",
        ]
        return "\n".join(lines)

    # ---------------- 线程主体 ----------------
    def run(self):
        action = self._action
        try:
            if action == "start":
                self.log_message.emit("开始启动 SMB 服务（服务 + 防火墙 + 共享）…")
                ok, msg = self._run_elevated(self._build_start_script())
            elif action == "stop":
                self.log_message.emit("开始关闭 SMB 服务（删共享 + 停服务）…")
                ok, msg = self._run_elevated(self._build_stop_script())
            else:
                ok, msg = False, f"未知操作: {action}"

            if self._stop_flag:
                return

            # 操作完成后立即做一次本地状态复核
            st = query_status(self._cfg)
            if action == "start":
                ok = ok and st.get("service") == STATUS_RUNNING and st.get("share_present")
            else:
                ok = ok and st.get("service") == STATUS_STOPPED

            detail = (
                f"服务={st.get('service')}  445={'开' if st.get('port445') else '关'}  "
                f"共享={'有' if st.get('share_present') else '无'}"
            )
            self.log_message.emit(f"复核状态: {detail}")
            self.op_done.emit(action, ok, msg if ok else f"{msg}（{detail}）")
        except Exception as e:
            self.op_done.emit(action, False, f"执行异常: {e}")
