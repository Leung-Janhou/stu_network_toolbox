#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查询汕头大学校园网当天已用流量。

原理：
  1. POST https://a.stu.edu.cn/ac_portal/login.php 登录，拿到 AUTHSESSID。
  2. POST https://a.stu.edu.cn/ac_portal/userflux 取回实时流量表（HTML 片段）。

用法：
  python3 stu_flux.py --user '你的账号' --password '你的密码'
  STU_USER='你的账号' STU_PASS='你的密码' python3 stu_flux.py
  python3 stu_flux.py --json            # 供程序调用
  python3 stu_flux.py --warn-remaining 20   # 剩余低于 20% 时退出码为 3

注意：a.stu.edu.cn 的服务器只下发叶子证书，部分 Linux 系统会报
      CERTIFICATE_VERIFY_FAILED。可加 --insecure 跳过校验，或用 --ca-file
      指定补全了中间证书的 CA bundle。
"""

import argparse
import http.cookiejar
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
from html import unescape

BASE = "https://a.stu.edu.cn"
LOGIN_URL = BASE + "/ac_portal/login.php"
FLUX_URL = BASE + "/ac_portal/userflux"

_MB_PER_UNIT = {
    "B": 1.0 / (1024 * 1024),
    "K": 1.0 / 1024,
    "M": 1.0,
    "G": 1024.0,
    "T": 1024.0 * 1024,
    "P": 1024.0 * 1024 * 1024,
}


def _post(opener, url, body, timeout=15):
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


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


def _fmt_mb(mb):
    if mb is None:
        return "?"
    if mb >= 1024:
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


def fetch_flux(user, password, timeout=15, ssl_context=None):
    jar = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if ssl_context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_context))
    opener = urllib.request.build_opener(*handlers)

    payload = urllib.parse.urlencode(
        {
            "opr": "pwdLogin",
            "userName": user,
            "pwd": password,
            "rememberPwd": "0",
        }
    ).encode()

    login_resp = _post(opener, LOGIN_URL, payload, timeout)

    # 登录接口返回的是单引号伪 JSON，这里只判断成功标志
    if not re.search(r"['\"]success['\"]\s*:\s*true", login_resp):
        raise RuntimeError(f"登录失败: {login_resp.strip()[:300]}")

    html = _post(opener, FLUX_URL, b"", timeout)

    if "未登录用户不能查看流量信息" in html:
        raise RuntimeError("当前会话未认证，无法查询流量")
    if "用户名称" not in html:
        raise RuntimeError(f"流量接口返回异常: {html.strip()[:300]}")

    fields = _parse_table(html)
    quota_raw = fields.get("日流量额")
    used_raw = fields.get("当天流量")
    quota_mb = _to_mb(quota_raw)
    used_mb = _to_mb(used_raw)

    remaining_mb = None
    used_percent = None
    if quota_mb and used_mb is not None:
        remaining_mb = quota_mb - used_mb
        used_percent = used_mb / quota_mb * 100.0

    return {
        "username": fields.get("用户名称"),
        "quota_raw": quota_raw,
        "quota_mb": round(quota_mb, 2) if quota_mb is not None else None,
        "used_raw": used_raw,
        "used_mb": round(used_mb, 2) if used_mb is not None else None,
        "remaining_mb": round(remaining_mb, 2) if remaining_mb is not None else None,
        "used_percent": round(used_percent, 2) if used_percent is not None else None,
        "expiration": fields.get("过期时间"),
        "status": fields.get("帐号状态"),
    }


def main():
    parser = argparse.ArgumentParser(description="查询汕头大学校园网当天流量")
    parser.add_argument("--user", default=os.environ.get("STU_USER"), help="校园网账号")
    parser.add_argument("--password", default=os.environ.get("STU_PASS"), help="校园网密码")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--warn-remaining",
        type=float,
        metavar="PCT",
        help="剩余流量百分比低于 PCT 时退出码为 3（用于监控告警）",
    )
    parser.add_argument("--timeout", type=int, default=15, help="请求超时秒数")
    parser.add_argument("--ca-file", help="指定 CA 证书文件（系统缺少根证书时使用）")
    parser.add_argument("--insecure", action="store_true", help="跳过 TLS 证书校验（不推荐）")
    args = parser.parse_args()

    # Windows 控制台默认可能是 GBK，统一成 UTF-8 输出
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    if not args.user or not args.password:
        parser.error("需要提供 --user/--password，或设置环境变量 STU_USER / STU_PASS")

    if args.insecure:
        ssl_context = ssl._create_unverified_context()
    else:
        try:
            ssl_context = ssl.create_default_context(cafile=args.ca_file)
        except Exception as exc:  # noqa: BLE001
            print(f"加载 CA 证书失败: {exc}", file=sys.stderr)
            return 2

    try:
        info = fetch_flux(args.user, args.password, args.timeout, ssl_context)
    except Exception as exc:  # noqa: BLE001
        print(f"查询失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"用户:     {info['username']}")
        print(f"日流量额: {info['quota_raw']} ({info['quota_mb']} MB)")
        print(f"当天已用: {info['used_raw']} ({info['used_mb']} MB)")
        if info["remaining_mb"] is not None:
            remaining_pct = 100.0 - info["used_percent"]
            print(
                f"剩余:     {_fmt_mb(info['remaining_mb'])} "
                f"({remaining_pct:.1f}% 可用)"
            )
            print(f"使用率:   {info['used_percent']:.1f}%")
        print(f"过期时间: {info['expiration']}")
        print(f"帐号状态: {info['status']}")

    if args.warn_remaining is not None and info["used_percent"] is not None:
        remaining_pct = 100.0 - info["used_percent"]
        if remaining_pct < args.warn_remaining:
            print(
                f"警告: 剩余流量 {remaining_pct:.1f}% 低于阈值 {args.warn_remaining}%",
                file=sys.stderr,
            )
            return 3

    return 0


if __name__ == "__main__":
    sys.exit(main())
