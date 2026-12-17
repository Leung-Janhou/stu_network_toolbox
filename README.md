# 汕头大学网络工具箱

面向校园网环境的桌面工具箱，把日常联网操作整合到一个 PySide6 应用里：**校园网认证、当天流量查询与告警、SSH 隧道、SSHFS 挂载、SMB 服务与连接**，并通过「一键联动」把认证、隧道、挂载压缩成一次点击。支持系统托盘常驻、每日定时登录、断线自动重连、低流量/时段提醒、开机自启与配置导入导出。

> **作者**：Leung Janhou (Liang Renhao 梁仁豪)
> 本软件为作者个人作品，受版权保护，未经授权不得复制、传播或用于商业用途。

本仓库为 **Windows / Linux 双版本 monorepo**，两个版本各自独立维护（代码不共享、可独立构建发布）：

| 目录 | 平台 | 当前版本 | 关键差异 | 文档 |
|------|------|---------|---------|------|
| [`windows/`](windows/) | Windows 10/11 64 位 | **v1.0.5** | 内置 plink.exe + SSHFS-Win（盘符映射）+ 注册表自启；新增当天流量实时查询/告警/时段提示、SMB 共享规则/账号与 SMB 连接页、全透明水印主题与小屏滚动；PyInstaller + Inno Setup 出 Setup.exe | [windows/README.md](windows/README.md) |
| [`linux/`](linux/) | Linux x86_64（Debian 系） | v1.0.3-linux.2 | 系统 OpenSSH + 原生 sshfs/FUSE（目录挂载点）+ XDG Autostart；PyInstaller 打包，可出 deb；**尚未同步 Windows v1.0.5 的流量查询/告警、SMB 服务/连接等新功能** | [linux/README.md](linux/README.md) |

## 目录结构

```
stu_network_toolbox/
├── README.md            # 本文件（仓库总览）
├── windows/             # Windows 版（自包含，独立构建）
├── linux/               # Linux 版（自包含，独立构建）
└── stu_flux.py          # 流量接口参考脚本（独立命令行工具）
```

两个版本各自独立维护；配置文件互不兼容，但支持通过「设置 → 导出/导入配置」互通（Linux 版导入 Windows 配置时自动做字段迁移）。Windows 版已更新到 v1.0.5，Linux 版仍为 v1.0.3-linux.2。

## 主要功能

- **校园网认证**：多账号、每日定时登录（QTimeEdit 时间选择）、断线自动重连、失败重试；账号配置 / 定时设置 / 当天流量 / 运行日志四块同屏
- **当天流量**：查询 AC 门户 `userflux` 实时接口，显示当天已用、日流量额、剩余、使用率与更新时间；默认每 30 秒自动刷新（间隔可配置为 10–3600 秒）并支持手动刷新
- **低流量告警**：剩余百分比阈值默认 20% / 10% / 5%，可在界面增删；托盘气泡 + 日志，每账号每档位每天一次
- **每日时段提示**：23:30 提示进入免费流量时段，06:30 提示重新登录；查询失败时自动复用现有登录流程尝试恢复
- **SSH 隧道 / SSHFS 挂载**：一键联动、自动重连、批量启停；SSHFS 支持外部挂载识别
- **SMB 服务**：共享规则、专用账号、共享列表与防火墙规则管理
- **SMB 连接**：映射远端共享为本地盘符（`net use`），支持自动重连
- **界面与体验**：全透明面板透出校徽水印；各页小屏滚动不挤压；QTimeEdit 时间选择、原生 SpinBox 箭头；单实例检测
- **其他**：系统托盘常驻、开机自启、配置导入/导出、重复启动行为可选择

## 快速开始

- **Windows**：前往 [Releases](../../releases) 下载最新安装包 `STU-Network-Toolbox-Setup-1.0.5.exe`，或见 [windows/README.md](windows/README.md) 的「下载安装」
- **Linux**（v1.0.3-linux.2）：
  ```bash
  sudo apt install ./linux/ 下构建的 deb 包      # 安装
  # 或开发运行：
  cd linux && ./run.sh
  ```

## 构建

| 版本 | 产物 | 构建方式 |
|------|------|---------|
| Windows | `Output/汕头大学网络工具箱-Setup-1.0.5.exe`（Release 附件为 `STU-Network-Toolbox-Setup-1.0.5.exe`） | `windows/build_setup.bat`（PyInstaller + Inno Setup） |
| Linux | `stu-network-toolbox_*.deb` | `linux/build_deb.sh`（PyInstaller + dpkg-deb） |

Windows 端离线单测：`cd windows && python -m unittest discover -s tests`。

## 作者与版权

**Leung Janhou (Liang Renhao 梁仁豪)**

Copyright (c) 2026 Leung Janhou. All rights reserved.

本软件及其源码为作者个人作品，受《中华人民共和国著作权法》及国际版权公约保护。未经作者书面授权，任何单位和个人不得复制、修改、传播本软件或其源码，不得二次打包发布，不得用于商业用途。
