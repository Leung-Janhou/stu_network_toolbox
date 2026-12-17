# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""统一配置管理模块：隧道、账号、挂载、全局设置、JSON 持久化

配置文件路径: ~/.config/stu_network_toolbox/config.json（遵循 XDG Base Directory 规范；
若存在旧位置 ~/.stu_network_toolbox/config.json 则自动迁移）。
密码字段统一以 "b64:" 前缀 + base64 字符串形式存储（非加密，仅避免明文）。

Linux 版 schema 差异（相对 Windows 版）：
- 挂载: mount_point（本地挂载点目录）替代 drive_letter（盘符），
        移除 unc_prefix / skip_if_occupied（SSHFS-Win 专属概念）
- 全局: ssh_path（ssh 命令路径）替代 plink_path；sshfs_path 默认留空用系统 sshfs
- 导入 Windows 版导出的配置时自动做字段迁移（见 _normalize_global/_normalize_mount）
"""
import json
import os
import shutil
import uuid
import base64
from copy import deepcopy
from datetime import datetime


# 配置文件 schema 版本（用于未来迭代兼容性判断）
SCHEMA_VERSION = "1.1-linux"
APP_NAME = "汕头大学网络工具箱"
APP_PLATFORM = "Linux"
APP_VERSION = "1.0.5-linux.1"
APP_AUTHOR = "Leung Janhou (Liang Renhao 梁仁豪)"
APP_COPYRIGHT = "Copyright (c) 2026 Leung Janhou. All rights reserved."

# 支持的导出模块
EXPORTABLE_MODULES = ("tunnels", "accounts", "mounts", "smb_mounts", "global")

# 流量告警默认规则（剩余百分比阈值，1–99）
FLOW_ALERT_RULES_DEFAULT = [20, 10, 5]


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

# 默认挂载配置（Linux 版：挂载点为本地目录，远程路径 /开头=相对root，否则相对home）
DEFAULT_MOUNT = {
    "id": "",
    "name": "新挂载",
    "enabled": True,
    "sshfs_path": "",            # 留空使用系统 PATH 中的 sshfs
    "auth_mode": "key",          # "key" 或 "password"
    "ssh_user": "",
    "ssh_host": "",
    "remote_path": "",           # /开头=相对root；否则相对远程用户 home
    "mount_point": "~/mnt/remote",  # 本地挂载点目录（自动展开 ~）
    "password": "",              # 明文（base64 编码可选，本字段不强制）
    "key_file": "",
    "auto_remount": True,
    "remount_interval": 5,
    "max_remount": 0,            # 0=无限
    "max_remount_interval": 30,
    "check_path": "",            # 挂载验证子路径（如 backup_20260717）；留空仅检测挂载点
}

# 全局配置（重要：含联动 IP 列表）
DEFAULT_GLOBAL = {
    "ssh_path": "",                                # ssh 命令路径，留空用系统 ssh
    "sshfs_path": "",                              # sshfs 命令路径，留空用系统 sshfs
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
    # 当天流量告警（v1.0.5-linux.1）：剩余百分比阈值，1–99，默认 20/10/5；
    # 同一「日期 + 在线账号 + 档位」每天只提醒一次，状态持久化在 flow_alert_state
    "flow_alert_enabled": True,
    "flow_alert_rules": list(FLOW_ALERT_RULES_DEFAULT),
    "flow_alert_state": {},
    # 当天流量自动查询间隔（秒，10–3600，默认 30）
    "flow_refresh_interval": 30,
    # 每日时段提示去重状态（23:30 免费流量时段开始 / 06:30 结束请重新登录）
    "flow_time_reminder_state": {},
    # Linux：a.stu.edu.cn 证书链不完整，系统校验失败时允许自动回退跳过校验
    # （回退请求会在日志明确标注；False 则严格校验、失败即报错）
    "flow_tls_fallback": True,
    # 总览页显示的状态卡片（可选值: "auth" 校园网认证 / "tunnel" SSH 隧道 /
    # "mount" SSHFS 挂载 / "smb" SMB 挂载），在设置页勾选
    "overview_cards": ["auth", "tunnel", "smb"],
    # 重复启动时的行为（"activate" 唤起已运行的主窗口 / "notify" 弹窗提示已在运行）
    "duplicate_launch_action": "activate",
}


# 默认 SMB 挂载配置（pkexec + mount.cifs，挂载点支持含空格路径）
DEFAULT_SMB_MOUNT = {
    "id": "",
    "name": "新 SMB 挂载",
    "enabled": True,
    "server_path": "",             # //服务器/共享名，如 //192.168.82.1/ProjectWoking
    "username": "",                # SMB 账号
    "password": "",                # 明文（挂载时写临时凭据文件，用完即删）
    "domain": "",                  # 域 / 工作组（可选）
    "mount_point": "",             # 本地挂载点（绝对路径，支持含空格）
    "vers": "auto",                # SMB 协议版本：auto/3.1.1/3.0/2.1/2.0/1.0
    "extra_options": "",           # 追加到 -o 的选项（逗号分隔），如 mfsymlinks,uid=1000
    "check_path": "",              # 挂载验证子路径（留空仅检测挂载点）
    "auto_remount": True,
    "remount_interval": 5,
    "max_remount": 0,              # 0=无限
    "max_remount_interval": 30,
    "auto_adopt": True,            # 启动时自动接管已存在的匹配挂载（三重守门校验通过才接管）
}


def get_default_config():
    return {
        "tunnels": [],
        "accounts": [],
        "mounts": [],
        "smb_mounts": [],
        "global": deepcopy(DEFAULT_GLOBAL),
    }


# ---------------- ID 生成 ----------------
def _new_tunnel_id():
    return f"tunnel_{uuid.uuid4().hex[:8]}"


def _new_account_id():
    return f"account_{uuid.uuid4().hex[:8]}"


def _new_mount_id():
    return f"mount_{uuid.uuid4().hex[:8]}"


def _new_smb_mount_id():
    return f"smb_{uuid.uuid4().hex[:8]}"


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


def create_smb_mount_template():
    """创建一个带新 ID 的 SMB 挂载配置模板"""
    m = deepcopy(DEFAULT_SMB_MOUNT)
    m["id"] = _new_smb_mount_id()
    return m


# ---------------- 跨版本/平台配置规范化 ----------------
def _normalize_global_settings(g):
    """规范化全局设置：兼容从 Windows 版导入的 plink_path 字段"""
    if not isinstance(g, dict):
        return g
    legacy_plink = g.pop("plink_path", "")
    if legacy_plink and not g.get("ssh_path"):
        g["ssh_path"] = legacy_plink
    return g


def _normalize_mount(m):
    """规范化挂载配置：兼容从 Windows 版导入的盘符型配置

    - 移除 SSHFS-Win 专属字段（unc_prefix / skip_if_occupied）
    - 无 mount_point 时根据名称（及旧盘符）生成默认挂载点
    注意：Windows 版 unc_prefix=sshfs.r/sshfs.kr（相对 root）对应的远程路径，
    迁移后需人工确认是否以 / 开头。
    """
    if not isinstance(m, dict):
        return m
    m.pop("unc_prefix", None)
    m.pop("skip_if_occupied", None)
    legacy_drive = m.pop("drive_letter", None)
    if not m.get("mount_point"):
        base = (m.get("name") or "remote").strip() or "remote"
        if legacy_drive:
            base = f"{base}_{str(legacy_drive).lower()}"
        m["mount_point"] = f"~/mnt/{base}"
    return m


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
            base = self._default_base_dir()
            os.makedirs(base, exist_ok=True)
            config_path = os.path.join(base, "config.json")
            # 迁移：旧版（Windows 版/早期 Linux 版）配置在 ~/.stu_network_toolbox/
            self._migrate_legacy_config(config_path)
        self.config_path = config_path
        self.config = get_default_config()
        self.load()

    @staticmethod
    def _default_base_dir():
        """默认配置目录：$XDG_CONFIG_HOME/stu_network_toolbox（默认 ~/.config/...）"""
        config_home = os.environ.get(
            "XDG_CONFIG_HOME",
            os.path.join(os.path.expanduser("~"), ".config"),
        )
        return os.path.join(config_home, "stu_network_toolbox")

    @staticmethod
    def _migrate_legacy_config(new_config_path):
        """若新位置无配置而旧位置（~/.stu_network_toolbox/config.json）存在，则复制过来"""
        if os.path.exists(new_config_path):
            return
        legacy = os.path.join(
            os.path.expanduser("~"), ".stu_network_toolbox", "config.json"
        )
        if os.path.exists(legacy):
            try:
                shutil.copy2(legacy, new_config_path)
                print(f"已从旧位置迁移配置: {legacy} -> {new_config_path}")
            except Exception as e:
                print(f"迁移旧配置失败: {e}")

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
                    self.config["mounts"] = [
                        _normalize_mount(m) for m in loaded["mounts"]
                    ]
                if "smb_mounts" in loaded:
                    self.config["smb_mounts"] = loaded["smb_mounts"]
                if "global" in loaded:
                    self.config["global"].update(loaded["global"])
                    _normalize_global_settings(self.config["global"])
            except Exception as e:
                print(f"加载配置失败: {e}，使用默认配置")
                self.config = get_default_config()
        else:
            self.save()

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
        _normalize_mount(mount)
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

    # ---------- SMB 挂载操作 ----------
    def get_smb_mounts(self):
        return self.config.get("smb_mounts", [])

    def get_smb_mount(self, mount_id):
        for m in self.config.get("smb_mounts", []):
            if m.get("id") == mount_id:
                return m
        return None

    def add_smb_mount(self, mount):
        if not mount.get("id"):
            mount["id"] = _new_smb_mount_id()
        for k, v in DEFAULT_SMB_MOUNT.items():
            mount.setdefault(k, v)
        self.config.setdefault("smb_mounts", []).append(mount)
        self.save()
        return mount["id"]

    def update_smb_mount(self, mount_id, updates):
        for m in self.config.get("smb_mounts", []):
            if m["id"] == mount_id:
                m.update(updates)
                self.save()
                return True
        return False

    def delete_smb_mount(self, mount_id):
        before = len(self.config.get("smb_mounts", []))
        self.config["smb_mounts"] = [
            m for m in self.config.get("smb_mounts", []) if m["id"] != mount_id
        ]
        if len(self.config["smb_mounts"]) < before:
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
        stats = {"tunnels": 0, "accounts": 0, "mounts": 0, "smb_mounts": 0, "global": 0}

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

            # Linux 版规范化（兼容导入 Windows 版导出的配置）
            self.config["mounts"] = [
                _normalize_mount(m) for m in self.config.get("mounts", [])
            ]
            _normalize_global_settings(self.config["global"])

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
            return False, {"tunnels": 0, "accounts": 0, "mounts": 0, "global": 0}, [f"JSON 格式错误: {e}"]
        except Exception as e:
            return False, {"tunnels": 0, "accounts": 0, "mounts": 0, "global": 0}, [f"读取文件失败: {e}"]
        return self.import_from_dict(payload, mode=mode)
