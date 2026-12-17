# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""当天已用流量查询：调用 AC 认证门户的 userflux 接口并解析 HTML 表格。

接口说明（2026-12 实测）：
    POST https://a.stu.edu.cn/ac_portal/userflux
    请求体为空；接口按源 IP 绑定已认证会话，当前出口 IP 已登录时可直接查询。

本模块只负责查询与解析，不做静默登录、不保存密码，也不依赖 Qt。
"""
import re
import urllib.error
import urllib.request
from html import unescape

FLOW_URL = "https://a.stu.edu.cn/ac_portal/userflux"
DEFAULT_FLOW_TIMEOUT = 8

_MB_PER_UNIT = {
    "B": 1.0 / (1024 * 1024),
    "K": 1.0 / 1024,
    "M": 1.0,
    "G": 1024.0,
    "T": 1024.0 * 1024,
    "P": 1024.0 * 1024 * 1024,
}

_NOT_LOGGED_IN_TEXT = "未登录用户不能查看流量信息"
_AUTH_HINT_WORDS = (
    "未登录", "不能查看流量信息", "请重新登录", "重新登陆",
    "登录已过期", "登录超时", "登录状态异常", "登录信息异常",
)


def decode_response(raw, content_type=""):
    """解码接口响应字节：按 Content-Type → UTF-8 → GB18030 依次尝试。

    userflux 成功页通常是 UTF-8，但错误页可能是 GBK/GB2312；
    直接 decode('utf-8', 'replace') 会产生乱码，导致错误信息无法阅读和判断。
    """
    if isinstance(raw, str):
        return raw
    encodings = []
    m = re.search(r"charset\s*=\s*[\"']?([^\s;\"']+)", content_type or "", re.I)
    if m:
        encodings.append(m.group(1))
    encodings.extend(["utf-8", "gb18030"])
    seen = set()
    for enc in encodings:
        key = enc.lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


class FlowQueryError(Exception):
    """流量查询或解析失败（可展示给用户）。"""


class FlowNotAuthenticated(FlowQueryError):
    """当前源 IP 未登录校园网，接口拒绝返回流量。"""


class FlowParseError(FlowQueryError):
    """接口返回内容不符合预期（空响应、结构变化、字段无法解析）。"""


def _to_mb(text):
    """把 '4.02068G' / '512M' 这类字符串换算成 MB，解析失败返回 None。"""
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([BKMGTP]?)", text or "", re.I)
    if not m:
        return None
    value = float(m.group(1))
    unit = (m.group(2) or "M").upper()
    factor = _MB_PER_UNIT.get(unit)
    if factor is None:
        return None
    return value * factor


def format_mb(mb):
    """把 MB 数值格式化成便于显示的 G/M 字符串。"""
    if mb is None:
        return "—"
    if abs(mb) >= 1024:
        return f"{mb / 1024:.3f} G"
    return f"{mb:.1f} M"


def _parse_table(html):
    """解析 userflux 返回的两列表格，返回 {字段名: 值}。"""
    fields = {}
    for key, val in re.findall(
        r"<td[^>]*>\s*(.*?)\s*</td>\s*<td[^>]*>\s*(.*?)\s*</td>",
        html,
        re.S | re.I,
    ):
        key = re.sub(r"<[^>]+>", "", unescape(key)).strip()
        val = re.sub(r"<[^>]+>", "", unescape(val)).strip()
        key = key.rstrip("：:").strip()
        if key:
            fields[key] = val
    return fields


def parse_flux_fields(html):
    """校验响应并返回原始字段字典；未登录或结构异常时抛错。"""
    text = html or ""
    snippet = re.sub(r"\s+", " ", text).strip()[:200]
    if _NOT_LOGGED_IN_TEXT in text:
        raise FlowNotAuthenticated("未登录，无法获取当天流量")
    # 接口在登录状态异常时可能返回「错误信息：登录异常，请重新登录」等 GBK 文本
    if "错误信息" in text and any(word in text for word in _AUTH_HINT_WORDS):
        raise FlowNotAuthenticated(snippet or "未登录，无法获取当天流量")
    fields = _parse_table(text)
    if not fields or "当天流量" not in fields:
        raise FlowParseError(f"流量接口返回异常: {snippet or '空响应'}")
    return fields


def build_flow_info(fields):
    """由原始字段构造统一结果（单位 MB + 原始字符串）。"""
    used_raw = fields.get("当天流量")
    quota_raw = fields.get("日流量额")

    used_mb = _to_mb(used_raw)
    if used_mb is None:
        raise FlowParseError(f"无法解析当天流量: {used_raw!r}")
    quota_mb = _to_mb(quota_raw) if quota_raw else None
    if quota_mb is not None and quota_mb <= 0:
        quota_mb = None

    remaining_mb = None
    used_percent = None
    remaining_percent = None
    if quota_mb is not None:
        remaining_mb = quota_mb - used_mb
        used_percent = used_mb / quota_mb * 100.0
        remaining_percent = 100.0 - used_percent

    return {
        "username": fields.get("用户名称"),
        "quota_raw": quota_raw,
        "quota_mb": round(quota_mb, 2) if quota_mb is not None else None,
        "used_raw": used_raw,
        "used_mb": round(used_mb, 2),
        "remaining_mb": round(remaining_mb, 2) if remaining_mb is not None else None,
        "used_percent": round(used_percent, 2) if used_percent is not None else None,
        "remaining_percent": (
            round(remaining_percent, 2) if remaining_percent is not None else None
        ),
        "expiration": fields.get("过期时间"),
        "status": fields.get("帐号状态") or fields.get("账号状态"),
    }


def parse_flux_html(html):
    """解析 userflux 的 HTML 响应，返回统一结果字典。"""
    return build_flow_info(parse_flux_fields(html))


def fetch_flow(timeout=DEFAULT_FLOW_TIMEOUT):
    """查询当天流量。

    直接 POST userflux（空请求体、不带 cookie），依赖当前源 IP 的已认证状态。
    使用 urllib 默认 TLS 上下文（系统证书校验）；失败抛 FlowQueryError 子类。
    """
    req = urllib.request.Request(
        FLOW_URL,
        data=b"",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read()
            content_type = ""
            if getattr(resp, "headers", None) is not None:
                content_type = resp.headers.get("Content-Type", "") or ""
    except urllib.error.HTTPError as exc:
        raise FlowQueryError(f"流量接口 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise FlowQueryError(f"网络错误: {exc.reason}") from exc
    except Exception as exc:  # noqa: BLE001 - 统一转为可展示错误
        raise FlowQueryError(f"查询异常: {exc}") from exc

    if status != 200:
        raise FlowQueryError(f"流量接口返回 HTTP {status}")
    return parse_flux_html(decode_response(raw, content_type))
