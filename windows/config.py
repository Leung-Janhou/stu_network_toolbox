# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""统一配置管理模块：隧道、账号、挂载、全局设置、JSON 持久化

配置文件路径: ~/.stu_network_toolbox/config.json
密码字段统一以 "b64:" 前缀 + base64 字符串形式存储（非加密，仅避免明文）。
"""
import json
import os
import uuid
import base64
from copy import deepcopy
from datetime import datetime


# 配置文件 schema 版本（用于未来迭代兼容性判断）
SCHEMA_VERSION = "1.0"
APP_NAME = "汕头大学网络工具箱"
APP_VERSION = "1.0.5"
APP_AUTHOR = "Leung Janhou (Liang Renhao 梁仁豪)"
APP_COPYRIGHT = "Copyright (c) 2026 Leung Janhou. All rights reserved."

# 支持的导出模块
EXPORTABLE_MODULES = ("tunnels", "accounts", "mounts", "smb_rules", "smb_shares",
                      "smb_accounts", "smb_connections", "global")


# 默认隧道配置
DEFAULT_TUNNEL = {
    "id": "",
    "name": "新隧道",
    "enabled": True,
    "local_port": 8787,
    "remote_host": "",
    "remote_port": 8787,
    "ssh_user": "",
    "ssh_host": "",
    "ssh_port": 22,
    "key_file": "",
    "auto_reconnect": True,
    "reconnect_interval": 5,
    "max_reconnect": 0,  # 0=无限
    "max_reconnect_interval": 30,
}

# 默认账号配置
DEFAULT_ACCOUNT = {
    "id": "",
    "name": "新账号",
    "enabled": True,
    "login_url": "",
    "logout_url": "",
    "username": "",
    "password": "",          # base64 编码（带 "b64:" 前缀）
    "remember_pwd": "0",     # 字符串 "0"/"1"
    "check_url": "",
    "auto_relogin": True,
    "relogin_interval": 60,
    "max_relogin": 0,        # 0=无限
    "max_relogin_interval": 300,
}

# 默认挂载配置
DEFAULT_MOUNT = {
    "id": "",
    "name": "新挂载",
    "enabled": True,
    "sshfs_path": "",
    "auth_mode": "key",          # "key" 或 "password"
    "unc_prefix": "sshfs.k",     # sshfs / sshfs.r / sshfs.k / sshfs.kr
    "ssh_user": "",
    "ssh_host": "",
    "remote_path": "",
    "drive_letter": "Z",
    "password": "",              # 明文（base64 编码可选，本字段不强制）
    "key_file": "",
    "auto_remount": True,
    "remount_interval": 5,
    "max_remount": 0,            # 0=无限
    "max_remount_interval": 30,
    "check_path": "",            # 挂载验证子路径（如 backup_20260717）；留空仅检测盘符
    # 盘符已被占用（Status=80070050）时是否视为已挂载成功
    # True: 盘符被占用必然意味着已挂载到正确位置，直接视为成功（推荐）
    # False: 严格模式，必须能通过 check_path 验证才算成功
    "skip_if_occupied": True,
}

# 默认 SMB 防火墙规则配置（规则实体：独立增删/启用/禁用，可被多条共享引用）
# 恰有一条条目 is_global=True：共享条目的规则字段置空时使用它
DEFAULT_SMB_RULE = {
    "id": "",
    "name": "",                    # 防火墙规则名（仅字母数字-_.，全列表唯一）
    "subnet": "",                  # 允许子网（如 192.168.82.0/24）
    "is_global": False,            # 是否为全局配置（唯一；共享规则置空时引用）
    "remark": "",                  # 备注（可选）
}

# 默认 SMB 专属账号配置（可建多个；共享条目的 account 字段引用其用户名，
# 置空 = 使用全局专用账号 smb_user/smb_pass）
DEFAULT_SMB_ACCOUNT = {
    "id": "",
    "username": "",                # 账号名（仅字母数字-_.，全列表唯一）
    "password": "",                # 密码（≥8 位，含字母和数字）
    "remark": "",                  # 备注（可选）
}

# 默认 SMB 共享配置（服务端：把本地目录共享出去，供虚拟机/其他机器挂载）
# fw_rule 引用 smb_rules 中的规则名；置空 = 使用被标记全局的规则条目
# account 引用 smb_accounts 的用户名；置空 = 使用全局专用账号
DEFAULT_SMB_SHARE = {
    "id": "",
    "name": "",                    # 共享名（\\localhost\<name>，仅字母数字-_.）
    "enabled": True,
    "path": "",                    # 要共享的本地目录（如 F:\data）
    "remark": "",                  # 共享备注（可选）
    "fw_rule": "",                 # 防火墙规则名（引用 smb_rules 条目；置空 = 全局规则）
    "account": "",                 # 专属账号用户名（引用 smb_accounts；置空 = 全局账号）
}

# 默认 SMB 连接配置（客户端：net use 映射网络驱动器，连接别人的共享）
DEFAULT_SMB_CONNECTION = {
    "id": "",
    "name": "新连接",
    "enabled": True,
    "server_path": "",             # 远端共享路径（\\主机\共享名）
    "drive_letter": "Z",           # 映射盘符（不带冒号）
    "username": "",                # 远端账号（留空用当前 Windows 会话凭据）
    "password": "",                # 明文（传给 net use，不落盘到命令行历史以外的位置）
    "auto_reconnect": True,        # 断线自动重连
    "reconnect_interval": 5,       # 重连检测间隔（秒）
    "max_reconnect": 0,            # 0=无限
}

# 流量告警默认规则（剩余百分比阈值，1–99）
FLOW_ALERT_RULES_DEFAULT = [20, 10, 5]

# 全局配置（重要：含联动 IP 列表）
DEFAULT_GLOBAL = {
    "plink_path": "",                              # 留空用内置 plink.exe
    "sshfs_path": r"D:\SSHFS-Win\bin\sshfs-win.exe",
    "minimize_to_tray_on_close": True,
    "auto_start_on_launch": False,                 # 启动时自动执行联动
    "campus_ips": [],                                # 校园网 IP 白名单（联动触发条件，设置页添加）
    "linkage_enabled": True,                       # 是否启用联动
    "linkage_delay": 3,                            # 认证成功后等待几秒再启动隧道和挂载
    # 联动执行的步骤（可选值: "auth" 校园网认证 / "tunnel" SSH 隧道 / "mount" SSHFS 挂载）
    # 顺序固定为 auth → tunnel → mount，列表中存在的步骤才会执行
    "linkage_steps": ["auth", "tunnel", "mount"],
    "active_account_id": "",                       # 当前激活的账号
    # 校园网认证调度配置（沿用 stu_net_authenticator 的字段）
    "schedule_enabled": True,
    "schedule_times": [],
    "schedule_check_interval": 60,
    "schedule_retry_times": 3,
    "schedule_retry_interval": 5,
    "schedule_login_on_launch": True,
    "schedule_auto_reconnect": True,
    # 当天流量告警（v1.0.5）：剩余百分比阈值，1–99，默认 20/10/5；
    # 同一「日期 + 在线账号 + 档位」每天只提醒一次，状态持久化在 flow_alert_state
    "flow_alert_enabled": True,
    "flow_alert_rules": list(FLOW_ALERT_RULES_DEFAULT),
    "flow_alert_state": {},
    # 当天流量自动查询间隔（秒，10–3600，默认 30）
    "flow_refresh_interval": 30,
    # 每日时段提示去重状态（23:30 免费流量时段开始 / 06:30 结束请重新登录）
    "flow_time_reminder_state": {},
    # SMB 服务管理（供 VMware 虚拟机通过网络挂载宿主机分区；不用时可一键关闭）
    "smb_share_name": "ProjectWoking",              # 【迁移来源】v1.0.4 单共享名（现由 smb_shares 列表管理）
    "smb_share_path": "F:\\",                       # 【迁移来源】要共享的本地目录
    "smb_fw_subnet": "192.168.82.0/24",             # 【迁移来源】防火墙放行子网（现由 smb_rules 列表管理）
    "smb_fw_rule": "SMB-Toolbox-VMnet8",            # 【迁移来源】防火墙规则名（现由 smb_rules 列表管理）
    "smb_user": "smbshare",                         # SMB 专用本地账号（微软账号/PIN 对 SMB 不可靠，用专用账号解耦）
    "smb_pass": "",                                 # 专用账号密码（启动共享时自动创建/更新该账号）
    # 总览页显示的状态卡片（可选值: "auth" 校园网认证 / "tunnel" SSH 隧道 /
    # "mount" SSHFS 挂载 / "smb_service" SMB 服务 / "smb_mount" SMB 挂载），在设置页勾选
    # 兼容旧键 "smb"（拆分前的合并卡）：命中时同时显示服务与挂载两卡
    "overview_cards": ["auth", "tunnel", "smb_service", "smb_mount"],
    # 重复启动时的行为（"activate" 唤起已运行的主窗口 / "notify" 弹窗提示已在运行）
    "duplicate_launch_action": "activate",
}


def get_default_config():
    return {
        "tunnels": [],
        "accounts": [],
        "mounts": [],
        "smb_rules": [],
        "smb_shares": [],
        "smb_accounts": [],
        "smb_connections": [],
        "global": deepcopy(DEFAULT_GLOBAL),
    }


# ---------------- ID 生成 ----------------
def _new_tunnel_id():
    return f"tunnel_{uuid.uuid4().hex[:8]}"


def _new_account_id():
    return f"account_{uuid.uuid4().hex[:8]}"


def _new_mount_id():
    return f"mount_{uuid.uuid4().hex[:8]}"


def _new_smb_share_id():
    return f"smbs_{uuid.uuid4().hex[:8]}"


def _new_smb_rule_id():
    return f"smbr_{uuid.uuid4().hex[:8]}"


def _new_smb_connection_id():
    return f"smbc_{uuid.uuid4().hex[:8]}"


# ---------------- 工厂函数 ----------------
def create_tunnel_template():
    """创建一个带新 ID 的隧道配置模板"""
    t = deepcopy(DEFAULT_TUNNEL)
    t["id"] = _new_tunnel_id()
    return t


def create_account_template():
    """创建一个带新 ID 的账号配置模板"""
    a = deepcopy(DEFAULT_ACCOUNT)
    a["id"] = _new_account_id()
    return a


def create_mount_template():
    """创建一个带新 ID 的挂载配置模板"""
    m = deepcopy(DEFAULT_MOUNT)
    m["id"] = _new_mount_id()
    return m


def create_smb_share_template():
    """创建一个带新 ID 的 SMB 共享配置模板"""
    s = deepcopy(DEFAULT_SMB_SHARE)
    s["id"] = _new_smb_share_id()
    return s


def create_smb_rule_template():
    """创建一个带新 ID 的 SMB 防火墙规则配置模板"""
    r = deepcopy(DEFAULT_SMB_RULE)
    r["id"] = _new_smb_rule_id()
    return r


def _new_smb_account_id():
    return f"smba_{uuid.uuid4().hex[:8]}"


def create_smb_account_template():
    """创建一个带新 ID 的 SMB 专属账号配置模板"""
    a = deepcopy(DEFAULT_SMB_ACCOUNT)
    a["id"] = _new_smb_account_id()
    return a


def create_smb_connection_template():
    """创建一个带新 ID 的 SMB 连接配置模板"""
    c = deepcopy(DEFAULT_SMB_CONNECTION)
    c["id"] = _new_smb_connection_id()
    return c


# ---------------- 密码 base64 编解码 ----------------
def encode_password(pwd):
    """base64 编码（非加密，仅避免明文）"""
    if not pwd:
        return ""
    return base64.b64encode(pwd.encode("utf-8")).decode("ascii")


def decode_password(encoded):
    """base64 解码"""
    if not encoded:
        return ""
    try:
        return base64.b64decode(encoded.encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _encode_account_password(account):
    """若 password 字段未带 b64: 前缀，则编码并加上前缀"""
    pwd = account.get("password", "")
    if pwd and not pwd.startswith("b64:"):
        account["password"] = "b64:" + encode_password(pwd)
    return account


def _decode_account_password(account):
    """返回账号副本，其中 password 字段已解码为明文"""
    if not account:
        return account
    a = dict(account)
    pwd = a.get("password", "")
    if pwd.startswith("b64:"):
        a["password"] = decode_password(pwd[4:])
    return a


class ConfigManager:
    """统一配置管理器：负责加载/保存 JSON 配置"""

    def __init__(self, config_path=None):
        if config_path is None:
            base = os.path.join(os.path.expanduser("~"), ".stu_network_toolbox")
            os.makedirs(base, exist_ok=True)
            config_path = os.path.join(base, "config.json")
        self.config_path = config_path
        self.config = get_default_config()
        self.load()

    def load(self):
        """加载配置文件"""
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self.config = get_default_config()
                if "tunnels" in loaded:
                    self.config["tunnels"] = loaded["tunnels"]
                if "accounts" in loaded:
                    self.config["accounts"] = loaded["accounts"]
                if "mounts" in loaded:
                    self.config["mounts"] = loaded["mounts"]
                if "smb_shares" in loaded:
                    self.config["smb_shares"] = loaded["smb_shares"]
                if "smb_rules" in loaded:
                    self.config["smb_rules"] = loaded["smb_rules"]
                if "smb_accounts" in loaded:
                    self.config["smb_accounts"] = loaded["smb_accounts"]
                if "smb_connections" in loaded:
                    self.config["smb_connections"] = loaded["smb_connections"]
                if "global" in loaded:
                    legacy_g = dict(loaded["global"])
                    self.config["global"].update(loaded["global"])
                else:
                    legacy_g = {}
                self._migrate_legacy_smb_share(legacy_g)
            except Exception as e:
                print(f"加载配置失败: {e}，使用默认配置")
                self.config = get_default_config()
                self._migrate_legacy_smb_share()
        else:
            self._migrate_legacy_smb_share()
            self.save()

    def _migrate_legacy_smb_share(self, legacy_g=None):
        """v1.0.4 单共享全局键 → smb_rules + smb_shares 列表条目的迁移

        三个来源形态都兼容：
        ① 最老：只有 global 6 键（smb_share_name/smb_share_path/smb_fw_subnet/
           smb_fw_rule）→ 生成一条 is_global 规则条目 + 一条共享条目
        ② 中间态（本版早期）：已有 smb_shares（条目带 fw_subnet/fw_rule 字段）
           但没有 smb_rules → 把每条共享的 fw_subnet/fw_rule 提升为规则条目，
           fw_subnet 字段废弃；fw_rule 保留为对规则名的引用
        ③ 新形态：smb_rules 已存在 → 不动
        legacy_g: load 时传入的原始 global（可能含旧键）；None 表示用当前 global。
        """
        g = legacy_g if legacy_g is not None else self.config.get("global", {})

        # ① 全局 6 键 → is_global 规则条目 + 共享条目（仅当两个列表都为空）
        legacy_name = (g.get("smb_fw_rule", "") or "").strip()
        legacy_subnet = (g.get("smb_fw_subnet", "") or "").strip()
        legacy_share_name = (g.get("smb_share_name", "") or "").strip()
        legacy_share_path = (g.get("smb_share_path", "") or "").strip()
        if not self.config.get("smb_rules") and legacy_name and legacy_subnet:
            self.config["smb_rules"] = [{
                "id": _new_smb_rule_id(),
                "name": legacy_name,
                "subnet": legacy_subnet,
                "is_global": True,
                "remark": "迁移自 v1.0.4 全局防火墙配置",
            }]
            if not self.config.get("smb_shares") \
                    and legacy_share_name and legacy_share_path:
                self.config["smb_shares"] = [{
                    "id": _new_smb_share_id(),
                    "name": legacy_share_name,
                    "enabled": True,
                    "path": legacy_share_path,
                    "remark": "迁移自 v1.0.4 单共享配置",
                    "fw_rule": legacy_name,  # 显式引用刚生成的规则条目
                }]

        # ② 中间态：共享条目带 fw_subnet 字段 → 提升为规则条目（幂等）
        shares = self.config.get("smb_shares", [])
        rules_by_name = {
            r.get("name", "").strip().lower(): r
            for r in self.config.get("smb_rules", [])
        }
        for s in shares:
            legacy_sub = (s.get("fw_subnet", "") or "").strip()
            legacy_rule = (s.get("fw_rule", "") or "").strip()
            if legacy_sub and legacy_rule and legacy_rule.lower() not in rules_by_name:
                entry = {
                    "id": _new_smb_rule_id(),
                    "name": legacy_rule,
                    "subnet": legacy_sub,
                    "is_global": False,
                    "remark": f"迁移自共享 {s.get('name', '')}",
                }
                self.config.setdefault("smb_rules", []).append(entry)
                rules_by_name[legacy_rule.lower()] = entry
            # 子网字段废弃（规则实体承载子网），从共享条目移除
            s.pop("fw_subnet", None)

        # ④ 账号显式化：全局专用账号 → 专属账号列表条目（仅当账号列表为空）
        #    并显式写入未指定账号的共享（避免语义漂移：新模型置空 = Everyone 授权）
        legacy_user = (g.get("smb_user", "") or "").strip()
        if not self.config.get("smb_accounts") and legacy_user:
            self.config["smb_accounts"] = [{
                "id": _new_smb_account_id(),
                "username": legacy_user,
                "password": g.get("smb_pass", "") or "",
                "remark": "迁移自 v1.0.4 全局专用账号",
            }]
            for s in self.config.get("smb_shares", []):
                if not (s.get("account", "") or "").strip():
                    s["account"] = legacy_user

    def save(self):
        """保存配置文件"""
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"保存配置失败: {e}")
            return False

    # ---------- 隧道操作 ----------
    def get_tunnels(self):
        return self.config.get("tunnels", [])

    def get_tunnel(self, tunnel_id):
        for t in self.config.get("tunnels", []):
            if t.get("id") == tunnel_id:
                return t
        return None

    def add_tunnel(self, tunnel):
        if not tunnel.get("id"):
            tunnel["id"] = _new_tunnel_id()
        for k, v in DEFAULT_TUNNEL.items():
            tunnel.setdefault(k, v)
        self.config["tunnels"].append(tunnel)
        self.save()
        return tunnel["id"]

    def update_tunnel(self, tunnel_id, updates):
        for t in self.config["tunnels"]:
            if t["id"] == tunnel_id:
                t.update(updates)
                self.save()
                return True
        return False

    def delete_tunnel(self, tunnel_id):
        before = len(self.config["tunnels"])
        self.config["tunnels"] = [
            t for t in self.config["tunnels"] if t["id"] != tunnel_id
        ]
        if len(self.config["tunnels"]) < before:
            self.save()
            return True
        return False

    # ---------- 账号操作 ----------
    def get_accounts(self):
        return self.config.get("accounts", [])

    def get_account(self, account_id, decoded=False):
        """获取账号；decoded=True 时返回密码已解码的副本"""
        for a in self.config.get("accounts", []):
            if a.get("id") == account_id:
                return _decode_account_password(a) if decoded else a
        return None

    def add_account(self, account):
        if not account.get("id"):
            account["id"] = _new_account_id()
        for k, v in DEFAULT_ACCOUNT.items():
            account.setdefault(k, v)
        _encode_account_password(account)
        self.config["accounts"].append(account)
        self.save()
        return account["id"]

    def update_account(self, account_id, updates):
        for a in self.config["accounts"]:
            if a["id"] == account_id:
                if "password" in updates:
                    pwd = updates["password"]
                    if pwd and not pwd.startswith("b64:"):
                        updates["password"] = "b64:" + encode_password(pwd)
                a.update(updates)
                self.save()
                return True
        return False

    def delete_account(self, account_id):
        before = len(self.config["accounts"])
        self.config["accounts"] = [
            a for a in self.config["accounts"] if a["id"] != account_id
        ]
        if len(self.config["accounts"]) < before:
            if self.config["global"].get("active_account_id") == account_id:
                self.config["global"]["active_account_id"] = ""
            self.save()
            return True
        return False

    def get_active_account(self, decoded=False):
        """获取当前激活的账号"""
        active_id = self.config["global"].get("active_account_id", "")
        return self.get_account(active_id, decoded=decoded)

    def set_active_account(self, account_id):
        self.config["global"]["active_account_id"] = account_id
        self.save()

    # ---------- 挂载操作 ----------
    def get_mounts(self):
        return self.config.get("mounts", [])

    def get_mount(self, mount_id):
        for m in self.config.get("mounts", []):
            if m.get("id") == mount_id:
                return m
        return None

    def add_mount(self, mount):
        if not mount.get("id"):
            mount["id"] = _new_mount_id()
        for k, v in DEFAULT_MOUNT.items():
            mount.setdefault(k, v)
        self.config["mounts"].append(mount)
        self.save()
        return mount["id"]

    def update_mount(self, mount_id, updates):
        for m in self.config["mounts"]:
            if m["id"] == mount_id:
                m.update(updates)
                self.save()
                return True
        return False

    def delete_mount(self, mount_id):
        before = len(self.config["mounts"])
        self.config["mounts"] = [
            m for m in self.config["mounts"] if m["id"] != mount_id
        ]
        if len(self.config["mounts"]) < before:
            self.save()
            return True
        return False

    # ---------- SMB 防火墙规则（服务端） ----------
    def get_smb_rules(self):
        return self.config.get("smb_rules", [])

    def get_smb_rule(self, rule_id):
        for r in self.config.get("smb_rules", []):
            if r.get("id") == rule_id:
                return r
        return None

    def add_smb_rule(self, rule):
        if not rule.get("id"):
            rule["id"] = _new_smb_rule_id()
        for k, v in DEFAULT_SMB_RULE.items():
            rule.setdefault(k, v)
        self.config["smb_rules"].append(rule)
        self.save()
        return rule["id"]

    def update_smb_rule(self, rule_id, updates):
        for r in self.config["smb_rules"]:
            if r["id"] == rule_id:
                r.update(updates)
                self.save()
                return True
        return False

    def delete_smb_rule(self, rule_id):
        before = len(self.config["smb_rules"])
        self.config["smb_rules"] = [
            r for r in self.config["smb_rules"] if r["id"] != rule_id
        ]
        if len(self.config["smb_rules"]) < before:
            self.save()
            return True
        return False

    # ---------- SMB 专属账号（服务端，可建多个） ----------
    def get_smb_accounts(self):
        return self.config.get("smb_accounts", [])

    def get_smb_account(self, account_id):
        for a in self.config.get("smb_accounts", []):
            if a.get("id") == account_id:
                return a
        return None

    def add_smb_account(self, account):
        if not account.get("id"):
            account["id"] = _new_smb_account_id()
        for k, v in DEFAULT_SMB_ACCOUNT.items():
            account.setdefault(k, v)
        self.config["smb_accounts"].append(account)
        self.save()
        return account["id"]

    def update_smb_account(self, account_id, updates):
        for a in self.config["smb_accounts"]:
            if a["id"] == account_id:
                a.update(updates)
                self.save()
                return True
        return False

    def delete_smb_account(self, account_id):
        before = len(self.config["smb_accounts"])
        self.config["smb_accounts"] = [
            a for a in self.config["smb_accounts"] if a["id"] != account_id
        ]
        if len(self.config["smb_accounts"]) < before:
            self.save()
            return True
        return False

    # ---------- SMB 共享（服务端） ----------
    def get_smb_shares(self):
        return self.config.get("smb_shares", [])

    def get_smb_share(self, share_id):
        for s in self.config.get("smb_shares", []):
            if s.get("id") == share_id:
                return s
        return None

    def add_smb_share(self, share):
        if not share.get("id"):
            share["id"] = _new_smb_share_id()
        for k, v in DEFAULT_SMB_SHARE.items():
            share.setdefault(k, v)
        self.config["smb_shares"].append(share)
        self.save()
        return share["id"]

    def update_smb_share(self, share_id, updates):
        for s in self.config["smb_shares"]:
            if s["id"] == share_id:
                s.update(updates)
                self.save()
                return True
        return False

    def delete_smb_share(self, share_id):
        before = len(self.config["smb_shares"])
        self.config["smb_shares"] = [
            s for s in self.config["smb_shares"] if s["id"] != share_id
        ]
        if len(self.config["smb_shares"]) < before:
            self.save()
            return True
        return False

    # ---------- SMB 连接（客户端） ----------
    def get_smb_connections(self):
        return self.config.get("smb_connections", [])

    def get_smb_connection(self, conn_id):
        for c in self.config.get("smb_connections", []):
            if c.get("id") == conn_id:
                return c
        return None

    def add_smb_connection(self, conn):
        if not conn.get("id"):
            conn["id"] = _new_smb_connection_id()
        for k, v in DEFAULT_SMB_CONNECTION.items():
            conn.setdefault(k, v)
        self.config["smb_connections"].append(conn)
        self.save()
        return conn["id"]

    def update_smb_connection(self, conn_id, updates):
        for c in self.config["smb_connections"]:
            if c["id"] == conn_id:
                c.update(updates)
                self.save()
                return True
        return False

    def delete_smb_connection(self, conn_id):
        before = len(self.config["smb_connections"])
        self.config["smb_connections"] = [
            c for c in self.config["smb_connections"] if c["id"] != conn_id
        ]
        if len(self.config["smb_connections"]) < before:
            self.save()
            return True
        return False

    # ---------- 全局设置 ----------
    def get_global(self, key=None, default=None):
        g = self.config.get("global", {})
        if key is None:
            return g
        return g.get(key, default)

    def set_global(self, key, value):
        self.config.setdefault("global", {})[key] = value
        self.save()

    # ---------- 配置导入/导出 ----------
    def export_to_dict(self, modules=None):
        """导出配置为规范化字典

        modules: None 表示导出全部；否则传入模块名列表（如 ["tunnels", "accounts"]）
        返回带 schema_version / exported_at / app_name / modules / data 的字典
        """
        if modules is None:
            modules = list(EXPORTABLE_MODULES)
        # 过滤并去重
        mods = []
        for m in modules:
            if m in EXPORTABLE_MODULES and m not in mods:
                mods.append(m)

        data = {}
        for m in mods:
            # 全局模块导出副本
            if m == "global":
                data["global"] = deepcopy(self.config.get("global", {}))
            else:
                data[m] = deepcopy(self.config.get(m, []))

        return {
            "schema_version": SCHEMA_VERSION,
            "exported_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "app_name": APP_NAME,
            "modules": mods,
            "data": data,
        }

    def export_to_file(self, file_path, modules=None):
        """导出配置到文件，返回是否成功"""
        try:
            payload = self.export_to_dict(modules=modules)
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            return True, payload["modules"]
        except Exception as e:
            return False, [str(e)]

    def _backup_current(self):
        """备份当前完整配置到时间戳文件，返回备份文件路径或 None"""
        try:
            base = os.path.dirname(self.config_path)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = os.path.join(base, f"config_backup_{ts}.json")
            with open(backup_path, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            return backup_path
        except Exception:
            return None

    def import_from_dict(self, payload, mode="replace"):
        """从规范化字典导入配置

        payload: export_to_dict 返回格式的字典（或简化的 {"tunnels": [...], ...}）
        mode: "replace" 清空后替换；"merge" 追加合并（保留现有项，按 id 去重）
        返回 (success: bool, stats: dict, errors: list)
        """
        errors = []
        stats = {"tunnels": 0, "accounts": 0, "mounts": 0,
                 "smb_shares": 0, "smb_connections": 0, "global": 0}

        # 兼容两种格式：规范化格式 {schema_version, data} 或简化格式 {tunnels: [...]}
        if isinstance(payload, dict) and "data" in payload and "schema_version" in payload:
            data = payload.get("data", {})
            mods = payload.get("modules") or list(data.keys())
        else:
            data = payload or {}
            mods = list(data.keys())

        # 校验模块名
        for m in mods:
            if m not in EXPORTABLE_MODULES:
                errors.append(f"未知模块: {m}")

        # 备份当前配置（导入前自动保护）
        backup_path = self._backup_current()

        try:
            for m in EXPORTABLE_MODULES:
                if m not in mods or m not in data:
                    continue

                if m == "global":
                    if mode == "replace":
                        self.config["global"] = deepcopy(DEFAULT_GLOBAL)
                        self.config["global"].update(data[m])
                    else:
                        # merge: 仅更新/追加键，不删除
                        self.config.setdefault("global", {}).update(data[m])
                    stats["global"] = len(data[m])
                else:
                    # tunnels / accounts / mounts：处理列表
                    incoming = data[m] or []
                    if mode == "replace":
                        # 替换模式：清空后用导入项
                        self.config[m] = []
                        for item in incoming:
                            new_item = deepcopy(item)
                            self.config[m].append(new_item)
                            stats[m] += 1
                    else:
                        # 合并模式：按 id 去重追加
                        existing_ids = {it.get("id") for it in self.config.get(m, []) if it.get("id")}
                        for item in incoming:
                            iid = item.get("id")
                            if iid and iid in existing_ids:
                                # 跳过已存在的 id
                                continue
                            self.config[m].append(deepcopy(item))
                            stats[m] += 1

            self.save()
            return True, stats, errors + ([f"原配置已备份至: {backup_path}"] if backup_path else [])
        except Exception as e:
            return False, stats, errors + [f"导入异常: {e}", f"原配置备份: {backup_path or '失败'}"]

    def import_from_file(self, file_path, mode="replace"):
        """从文件导入配置，返回 (success, stats, errors)"""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except json.JSONDecodeError as e:
            return False, {"tunnels": 0, "accounts": 0, "mounts": 0, "smb_rules": 0, "smb_shares": 0, "smb_accounts": 0, "smb_connections": 0, "global": 0}, [f"JSON 格式错误: {e}"]
        except Exception as e:
            return False, {"tunnels": 0, "accounts": 0, "mounts": 0, "smb_rules": 0, "smb_shares": 0, "smb_accounts": 0, "smb_connections": 0, "global": 0}, [f"读取文件失败: {e}"]
        return self.import_from_dict(payload, mode=mode)
