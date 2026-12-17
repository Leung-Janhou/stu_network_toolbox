# -*- mode: python ; coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)  |  Copyright (c) 2026 Leung Janhou. All rights reserved.
"""PyInstaller 打包配置脚本 - 汕头大学网络工具箱 v1.0.5（目录模式 --onedir）

v1.0.5 更新：
- 新增当天已用流量实时查询（每 30 秒自动刷新 + 手动刷新）
- 新增托盘气泡流量告警，剩余百分比阈值（默认 20/10/5）可在定时设置块增删配置
- 校园网页改为四块布局（账号配置/定时设置/流量/日志），主页日志区新增流量块

v1.0.4 更新：
- 清除全部内置默认配置（服务器地址/账号等），首次使用按 README「配置说明」填写
- 界面与安装包全面嵌入作者信息（关于栏 / 窗口标题 / 托盘 / 安装包属性）
- 未配置校园网 IP 白名单时给出友好提示
- 网络探测改用中立公共地址

v1.0.2 更新：
- 主页添加每模块控制按钮（登录/登出/联网测试/隧道启停/挂载启停）
- 修复 QSpinBox +/- 按钮空白（删除自定义 subcontrol QSS，用 native 渲染）
- 修复消息框黑底（app.setStyle('fusion') + QPalette 白底 + QMessageBox 专用 QSS）
- 校园网认证识别"用户已在线"/"被冻结"特殊响应
- SSHFS 检测到外部挂载后不重挂载/不卸载（_external_mount 标志）

v1.0.1 更新：
- 新增 watermark.png 作为校徽水印背景（位于 _internal/watermark.png）

使用方法:
    pyinstaller build.spec --noconfirm

打包后产物:
    dist/汕头大学网络工具箱/
    ├── 汕头大学网络工具箱.exe       ← 启动器（很小）
    └── _internal/                   ← 所有依赖
        ├── PySide6/
        ├── python313.dll
        ├── plink.exe                ← 内置工具
        ├── icon.ico                ← 应用图标（exe + 窗口 + 托盘）
        ├── watermark.png           ← v1.0.1 校徽水印背景
        └── ...

然后用 Inno Setup 把 dist/汕头大学网络工具箱/ 打包成安装包:
    ISCC.exe installer.iss
"""

import os

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[
        # 内置 plink.exe（必须放在项目根目录）
        ('plink.exe', '.'),
        # icon.ico：编译时作为 exe 图标 + 运行时 main.py 读取作为窗口图标
        # + tray_icon.py 读取作为托盘图标
        # （打包后位于 _internal/icon.ico，即 sys._MEIPASS/icon.ico）
        ('icon.ico', '.'),
        # v1.0.1：校徽水印 PNG（高透明度），main_window.py 读取作为背景水印
        # （打包后位于 _internal/watermark.png，即 sys._MEIPASS/watermark.png）
        ('watermark.png', '.'),
    ],
    hiddenimports=[
        'PySide6.QtWidgets',
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtNetwork',
        # 子模块确保被收集
        'ssh_tunnel.worker',
        'ssh_tunnel.manager',
        'net_auth.auth_worker',
        'net_auth.scheduler',
        'net_auth.net_monitor',
        'net_auth.flow_query',
        'net_auth.flow_monitor',
        'sshfs_mount.worker',
        'sshfs_mount.manager',
        'smb_service.worker',
        'smb_service.manager',
        'smb_connection.worker',
        'smb_connection.manager',
        'tabs.ssh_tunnel_tab',
        'tabs.net_auth_tab',
        'tabs.flow_widget',
        'tabs.sshfs_mount_tab',
        'tabs.smb_tab',
        'tabs.smb_connection_tab',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# 目录模式：EXE 只包含 scripts，不打包 binaries/datas
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='汕头大学网络工具箱',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # 无控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',  # 主程序 exe 图标（多尺寸 ICO）
)

# COLLECT：将 exe 与所有依赖收集到 dist/汕头大学网络工具箱/ 目录
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='汕头大学网络工具箱',
)
