# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务工作线程：状态查询（非提权）与多共享/规则启停（UAC 提权）

设计约定：
- 查询类命令（sc query / net share / socket 测 445 / netsh show）普通权限即可；
- 变更类操作需要管理员权限：生成临时 .ps1（结果落临时文件），由 PowerShell
  `Start-Process -Verb RunAs -Wait` 提权执行后回读。注意提权会话隔离：
  提权进程的 stdout 不可回传，只能经结果文件交换。
- 规则实体模型：防火墙规则是独立列表（smb_rules），恰有一条 is_global=True
  作为全局配置；共享条目的规则字段置空 → 引用全局规则条目；显式填写 → 按
  规则名引用。规则的子网属于规则条目本身。
- 动作集：服务级 start/stop、单共享 enable_share/disable_share（引用计数
  清理规则）、单规则 enable_rule/disable_rule。
"""
import os
import re
import socket
import subprocess
import tempfile

from PySide6.QtCore import QThread, Signal

# 服务名与默认值
SERVICE_NAME = "LanmanServer"
SMB_PORT = 445

# 状态常量（与项目其他模块一致的字符串风格）
STATUS_STOPPED = "stopped"      # 服务已停止
STATUS_RUNNING = "running"      # 服务运行中
STATUS_STARTING = "starting"    # 正在启动（提权执行中）
STATUS_STOPPING = "stopping"    # 正在停止（提权执行中）
STATUS_ERROR = "error"          # 操作失败
STATUS_UNKNOWN = "unknown"      # 无法确定


# ---------------- 纯函数（规则/共享计划，L2 桩测覆盖） ----------------
def normalize_share_name(name):
    return (name or "").strip()


def resolve_share_rule(share, rules):
    """解析共享条目引用的规则条目。

    share 的 fw_rule 置空 → 取 is_global 的规则条目；显式填写 → 按规则名
    匹配（大小写不敏感）。返回规则条目 dict 或 None（置空但无全局 / 名称
    无匹配）。
    """
    rules = rules or []
    ref = (share.get("fw_rule", "") or "").strip()
    if ref:
        low = ref.lower()
        for r in rules:
            if (r.get("name", "") or "").strip().lower() == low:
                return r
        return None
    for r in rules:
        if r.get("is_global", False):
            return r
    return None


def resolve_share_account(share, accounts, global_user, global_pass):
    """解析共享条目的授权账号（置空=全局账号；显式=专属账号，大小写不敏感）

    返回 (username, password)。引用失效或未配置时返回 ("","") → Everyone 授权
    （校验层会拦截显式引用失效的情况）。
    """
    ref = (share.get("account", "") or "").strip()
    if not ref:
        return (global_user or "").strip(), global_pass or ""
    low = ref.lower()
    for a in accounts or []:
        if (a.get("username", "") or "").strip().lower() == low:
            return (a.get("username", "") or "").strip(), a.get("password", "") or ""
    return "", ""


def validate_share_plan(shares, rules, accounts=None):
    """启动/批量启用前校验共享计划。返回 (ok: bool, errors: [str])

    校验：共享名非空且不重复（大小写不敏感）、路径为本地目录形态、
    规则引用有效（置空时必须存在 is_global 条目；显式名必须能匹配到条目）、
    账号引用有效（置空=全局账号允许 Everyone 回退；显式名必须在账号列表）。
    """
    errors = []
    seen_names = set()
    has_global = any(r.get("is_global", False) for r in (rules or []))
    rule_names = {
        (r.get("name", "") or "").strip().lower() for r in (rules or [])
    }
    account_names = {
        (a.get("username", "") or "").strip().lower() for a in (accounts or [])
    }
    for s in shares:
        name = normalize_share_name(s.get("name"))
        path = (s.get("path", "") or "").strip()
        if not name:
            errors.append("存在未填共享名的条目")
            continue
        if name.lower() in seen_names:
            errors.append(f"共享名重复: {name}")
        seen_names.add(name.lower())
        if not path or "\\" not in path:
            errors.append(f"共享 {name} 的路径无效（须为本地目录，如 F:\\data）")
        ref = (s.get("fw_rule", "") or "").strip()
        if ref:
            if ref.lower() not in rule_names:
                errors.append(
                    f"共享 {name} 引用的防火墙规则 {ref} 不存在于规则列表，请先在规则列表中创建"
                )
        elif not has_global:
            errors.append(
                f"共享 {name} 未指定规则，且规则列表中没有标记为全局配置的条目"
            )
        acct_ref = (s.get("account", "") or "").strip()
        if acct_ref and acct_ref.lower() not in account_names:
            errors.append(
                f"共享 {name} 引用的专属账号 {acct_ref} 不存在于账号列表，请先创建或改用全局账号"
            )
    return (not errors), errors


def validate_rule_plan(rule, rules):
    """保存/启用单条规则前校验。返回 (ok: bool, errors: [str])

    校验：名称/子网非空且形态正确；名称在列表内唯一（exclude_id 用于编辑时
    排除自身）；标记全局时不允许已有其他全局条目（互斥）。
    """
    errors = []
    name = normalize_share_name(rule.get("name"))
    subnet = (rule.get("subnet", "") or "").strip()
    if not name or not name.isascii() or any(ch in name for ch in " /\\:"):
        errors.append("规则名不能为空，且只能包含字母、数字、连字符、下划线、点")
    if not subnet or "/" not in subnet:
        errors.append("允许子网不能为空，格式如 192.168.82.0/24")
    exclude_id = rule.get("id", "")
    for r in rules or []:
        if r.get("id") == exclude_id:
            continue
        if normalize_share_name(r.get("name")).lower() == name.lower():
            errors.append(f"规则名 {name} 已存在（全列表唯一）")
        if rule.get("is_global", False) and r.get("is_global", False):
            errors.append(f"规则 {r.get('name')} 已标记为全局配置（全局标记互斥）")
    return (not errors), errors


def desired_firewall_rules(shares, rules, active_names=None):
    """计算启用共享期望的防火墙规则表。

    shares: 全部共享条目；rules: 规则条目列表；
    active_names: 生效共享名集合（None = 按 enabled 字段）
    返回 {规则名: 子网}
    """
    if active_names is None:
        active_names = {
            normalize_share_name(s.get("name"))
            for s in shares if s.get("enabled", True)
        }
        active_names.discard("")
    desired = {}
    for s in shares:
        name = normalize_share_name(s.get("name"))
        if name not in active_names:
            continue
        rule = resolve_share_rule(s, rules)
        if rule:
            desired[normalize_share_name(rule.get("name"))] = \
                (rule.get("subnet", "") or "").strip()
    desired.pop("", None)
    return desired


# ---------------- 非提权查询 ----------------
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
    """netsh 查询防火墙规则是否存在于系统 → bool"""
    if not rule_name:
        return False
    code, _ = _run_cmd(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
        timeout=8,
    )
    return code == 0


def query_status(cfg):
    """汇总状态查询。

    cfg: {"shares": [共享条目], "rules": [规则条目]}
    返回 {
        service, port445,
        shares: {系统当前全部共享名: 资源},
        share_states: {启用共享名: {"present": bool, "resource": str, "rule": 规则名}},
        fw_rules: {解析后的规则名: 系统中是否存在},
        enabled_names: [启用共享名],
    }
    """
    service = query_service_state()
    port445 = query_port_445()
    shares_now = query_shares()
    cfg_shares = cfg.get("shares", []) or []
    rules = cfg.get("rules", []) or []

    share_states = {}
    enabled_names = []
    rules_needed = {}
    for s in cfg_shares:
        name = normalize_share_name(s.get("name"))
        if not name or not s.get("enabled", True):
            continue
        enabled_names.append(name)
        present = name in shares_now
        rule = resolve_share_rule(s, rules)
        rule_name = normalize_share_name(rule.get("name")) if rule else ""
        share_states[name] = {
            "present": present,
            "resource": shares_now.get(name, ""),
            "rule": rule_name,
        }
        if rule_name:
            rules_needed[rule_name] = True

    fw_rules = {rule: query_fw_rule(rule) for rule in rules_needed}
    return {
        "service": service,
        "port445": port445,
        "shares": shares_now,
        "share_states": share_states,
        "fw_rules": fw_rules,
        "enabled_names": enabled_names,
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
                "share_states": {}, "fw_rules": {}, "enabled_names": [],
            })


class SmbActionWorker(QThread):
    """提权执行 SMB 操作（服务启停 / 单共享启停 / 单规则启停）

    cfg 形态（由 manager 组装）:
        {
          "action": "start"|"stop"|"enable_share"|"disable_share"
                    |"enable_rule"|"disable_rule",
          "shares": [...],               # start/stop 用（启用中的共享）
          "share": {...},                # enable/disable_share 用（单条）
          "rules": [...],                # 规则条目列表（解析引用用）
          "other_enabled_shares": [...], # disable_share 引用计数依据
          "global": {"smb_user","smb_pass"},
          "rule": {...},                 # enable/disable_rule 用（单条）
        }

    信号:
        log_message(str)
        op_done(str, bool, str): 操作名, 是否成功, 消息
    """

    log_message = Signal(str)
    op_done = Signal(str, bool, str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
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

    # ---------------- 脚本片段 ----------------
    def _ps_share_lines(self, share, share_user):
        """单条共享的创建脚本（按该共享解析出的账号授权 + 删旧建新）"""
        name = normalize_share_name(share.get("name"))
        path = (share.get("path", "") or "").strip().rstrip("\\")
        lines = [
            f"# 共享 {name} -> {path}",
            f"icacls '{path}' /grant '{share_user}:(OI)(CI)F' | Out-Null",
            f"net share {name} /delete /y >$null 2>&1",
        ]
        if share_user:
            lines.append(f"net share {name}={path} /grant:{share_user},FULL")
        else:
            lines.append(f"net share {name}={path} /grant:Everyone,FULL")
        return lines

    def _ps_rule_lines(self, rule_name, subnet):
        """重建一条防火墙规则（删旧建新，保证 remoteip 与配置一致）"""
        return [
            f"# 防火墙规则 {rule_name}（放行 {subnet} 访问 445）",
            f"Remove-NetFirewallRule -DisplayName '{rule_name}' -ErrorAction SilentlyContinue",
            (
                f"New-NetFirewallRule -DisplayName '{rule_name}' -Direction Inbound "
                f"-Protocol TCP -LocalPort {SMB_PORT} -RemoteAddress '{subnet}' "
                f"-Action Allow -Profile Any | Out-Null"
            ),
        ]

    def _ps_account_lines(self, smb_user, smb_pass_ps):
        """创建/更新专用本地账号（微软账号 PIN 对 SMB 无效，专用账号解耦）"""
        return [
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
        ]

    # ---------------- 六种动作的 ps1 正文 ----------------
    def _build_start_script(self):
        """服务级启动：起服务 + 账号（全局+专属，按引用去重）+ 规则 + 按共享账号授权"""
        shares = self._cfg.get("shares", []) or []
        rules = self._cfg.get("rules", []) or []
        accounts = self._cfg.get("accounts", []) or []
        g = self._cfg.get("global", {}) or {}
        global_user = (g.get("smb_user", "") or "").strip()
        global_pass_ps = (g.get("smb_pass", "") or "").replace("'", "''")

        lines = [
            "# 启动 SMB 服务（多共享）",
            f"Set-Service -Name {SERVICE_NAME} -StartupType Automatic",
            f"Start-Service -Name {SERVICE_NAME}",
        ]

        # 逐共享解析授权账号（置空=全局；显式=专属），按账号去重生成建号脚本
        resolved = []
        created_users = set()
        for s in shares:
            user, pwd = resolve_share_account(s, accounts, global_user, global_pass_ps)
            user, pwd = user.strip(), pwd.replace("'", "''")
            resolved.append((s, user, pwd))
            if user and user.lower() not in created_users:
                created_users.add(user.lower())
                lines += self._ps_account_lines(user, pwd)

        desired = desired_firewall_rules(shares, rules)
        for rule_name, subnet in desired.items():
            lines += self._ps_rule_lines(rule_name, subnet)
        for s, user, _pwd in resolved:
            lines += self._ps_share_lines(s, user)
        return "\n".join(lines)

    def _build_stop_script(self):
        """服务级停止：删系统中的全部共享 + 停服务

        配置条目（共享/规则）永远保留——「停用」只作用于系统实例。
        disable_rules=True 时（关闭确认框勾选）同时从系统删除本工具管理的规则。
        """
        shares = self._cfg.get("shares", []) or []
        rules = self._cfg.get("rules", []) or []
        disable_rules = bool(self._cfg.get("disable_rules", False))
        lines = ["# 关闭 SMB（停用系统中的全部共享 + 停止服务；配置条目保留）"]
        for s in shares:
            name = normalize_share_name(s.get("name"))
            if name:
                lines.append(f"net share {name} /delete /y >$null 2>&1")
        lines.append(f"Stop-Service -Name {SERVICE_NAME} -Force")
        if disable_rules:
            lines.append("# 同时禁用防火墙规则（按配置列表逐条删除系统实例；配置保留）")
            for r in rules:
                rule_name = normalize_share_name(r.get("name"))
                if rule_name:
                    lines.append(
                        f"Remove-NetFirewallRule -DisplayName '{rule_name}' "
                        f"-ErrorAction SilentlyContinue"
                    )
        return "\n".join(lines)

    def _build_enable_share_script(self):
        """单条启用共享：确保引用的规则（重建）+ 解析账号（兜底建号）+ 建共享"""
        share = self._cfg.get("share", {}) or {}
        rules = self._cfg.get("rules", []) or []
        accounts = self._cfg.get("accounts", []) or []
        g = self._cfg.get("global", {}) or {}

        rule = resolve_share_rule(share, rules)
        user, pwd = resolve_share_account(
            share, accounts,
            (g.get("smb_user", "") or "").strip(),
            g.get("smb_pass", "") or "",
        )
        pwd_ps = pwd.replace("'", "''")
        lines = [f"# 启用共享 {normalize_share_name(share.get('name'))}"]
        if rule:
            lines += self._ps_rule_lines(
                normalize_share_name(rule.get("name")),
                (rule.get("subnet", "") or "").strip(),
            )
        if user:
            # 账号脚本幂等（存在即更新），单条启用时兜底确保账号可用
            lines += self._ps_account_lines(user, pwd_ps)
        lines += self._ps_share_lines(share, user)
        return "\n".join(lines)

    def _build_disable_share_script(self):
        """单条禁用共享：删共享 + 规则引用计数清理（其他启用共享还引用则保留）"""
        share = self._cfg.get("share", {}) or {}
        rules = self._cfg.get("rules", []) or []
        others = self._cfg.get("other_enabled_shares", []) or []
        name = normalize_share_name(share.get("name"))
        rule = resolve_share_rule(share, rules)
        rule_name = normalize_share_name(rule.get("name")) if rule else ""

        lines = [f"# 禁用共享 {name}"]
        if name:
            lines.append(f"net share {name} /delete /y >$null 2>&1")
        still_needed = desired_firewall_rules(others, rules)
        if rule_name and rule_name not in still_needed:
            lines.append(f"# 规则 {rule_name} 已无其他启用共享引用，删除")
            lines.append(
                f"Remove-NetFirewallRule -DisplayName '{rule_name}' "
                f"-ErrorAction SilentlyContinue"
            )
        elif rule_name:
            lines.append(f"# 规则 {rule_name} 仍被其他启用共享引用，保留")
        return "\n".join(lines)

    def _build_enable_rule_script(self):
        """单条启用规则：删旧建新（保证 remoteip 与配置一致）"""
        rule = self._cfg.get("rule", {}) or {}
        rule_name = normalize_share_name(rule.get("name"))
        subnet = (rule.get("subnet", "") or "").strip()
        lines = [f"# 启用防火墙规则 {rule_name}"]
        lines += self._ps_rule_lines(rule_name, subnet)
        return "\n".join(lines)

    def _build_disable_rule_script(self):
        """单条禁用规则：从系统删除（引用计数已由 manager 校验拦截）"""
        rule = self._cfg.get("rule", {}) or {}
        rule_name = normalize_share_name(rule.get("name"))
        lines = [f"# 禁用防火墙规则 {rule_name}"]
        lines.append(
            f"Remove-NetFirewallRule -DisplayName '{rule_name}' "
            f"-ErrorAction SilentlyContinue"
        )
        return "\n".join(lines)

    # ---------------- 线程主体 ----------------
    def run(self):
        action = self._cfg.get("action", "")
        try:
            builders = {
                "start": ("开始启动 SMB 服务（服务 + 防火墙 + 全部启用共享）…",
                          self._build_start_script),
                "stop": ("开始关闭 SMB 服务（删启用共享 + 停服务）…",
                         self._build_stop_script),
                "enable_share": ("开始启用共享（规则 + NTFS 授权 + 共享）…",
                                 self._build_enable_share_script),
                "disable_share": ("开始禁用共享（删共享 + 规则引用计数清理）…",
                                  self._build_disable_share_script),
                "enable_rule": ("开始启用防火墙规则…", self._build_enable_rule_script),
                "disable_rule": ("开始禁用防火墙规则…", self._build_disable_rule_script),
            }
            if action not in builders:
                self.op_done.emit(action, False, f"未知操作: {action}")
                return
            self.log_message.emit(builders[action][0])
            ok, msg = self._run_elevated(builders[action][1]())

            if self._stop_flag:
                return

            # 操作完成后立即做一次本地状态复核
            st = query_status(self._cfg.get("query_cfg", {}))
            enabled_names = st.get("enabled_names", [])
            share_states = st.get("share_states", {})
            all_present = all(
                share_states.get(n, {}).get("present") for n in enabled_names
            ) if enabled_names else True

            detail = ""
            if action == "start":
                ok = ok and st.get("service") == STATUS_RUNNING and all_present
                detail = (
                    f"服务={st.get('service')}  445={'开' if st.get('port445') else '关'}  "
                    f"共享={sum(1 for v in share_states.values() if v.get('present'))}/{len(enabled_names)}"
                )
            elif action == "stop":
                ok = ok and st.get("service") == STATUS_STOPPED
                detail = f"服务={st.get('service')}"
            elif action == "enable_share":
                target = normalize_share_name(self._cfg.get("share", {}).get("name"))
                ok = ok and share_states.get(target, {}).get("present")
                detail = f"共享 {target}={'有' if share_states.get(target, {}).get('present') else '无'}"
            elif action == "disable_share":
                target = normalize_share_name(self._cfg.get("share", {}).get("name"))
                gone = not share_states.get(target, {}).get("present")
                ok = ok and gone
                detail = f"共享 {target}={'已删除' if gone else '仍存在'}"
            elif action == "enable_rule":
                # 纯规则条目可能不被任何启用共享引用（不在 query_status 的
                # fw_rules 中），须单独直接查询系统
                target = normalize_share_name(self._cfg.get("rule", {}).get("name"))
                exists = query_fw_rule(target)
                ok = ok and bool(exists)
                detail = f"规则 {target}={'已存在' if exists else '未检出'}"
            elif action == "disable_rule":
                target = normalize_share_name(self._cfg.get("rule", {}).get("name"))
                gone = not query_fw_rule(target)
                ok = ok and gone
                detail = f"规则 {target}={'已删除' if gone else '仍存在'}"

            self.log_message.emit(f"复核状态: {detail}")
            self.op_done.emit(action, ok, msg if ok else f"{msg}（{detail}）")
        except Exception as e:
            self.op_done.emit(action, False, f"执行异常: {e}")
