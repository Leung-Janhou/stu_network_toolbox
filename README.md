# 汕头大学网络工具箱

面向校园网环境的桌面工具箱，把日常联网操作整合到一个 PySide6 应用里：**校园网认证、SSH 隧道、SSHFS 挂载**，并通过「一键联动」把三步操作压缩成一次点击。支持系统托盘常驻、每日定时登录、断线自动重连、开机自启与配置导入导出。

> **作者**：Leung Janhou (Liang Renhao 梁仁豪)
> 本软件为作者个人作品，受版权保护，未经授权不得复制、传播或用于商业用途。

本仓库为 **Windows / Linux 双版本 monorepo**，两个版本各自独立维护（代码不共享、可独立构建发布）：

| 目录 | 平台 | 当前版本 | 关键差异 | 文档 |
|------|------|---------|---------|------|
| [`windows/`](windows/) | Windows 10/11 64 位 | v1.0.3 | 内置 plink.exe + SSHFS-Win（盘符映射）+ 注册表自启；PyInstaller + Inno Setup 出 Setup.exe | [windows/README.md](windows/README.md) |
| [`linux/`](linux/) | Linux x86_64（Debian 系） | v1.0.3-linux.2 | 系统 OpenSSH + 原生 sshfs/FUSE（目录挂载点）+ XDG Autostart；PyInstaller 打包，可出 deb | [linux/README.md](linux/README.md) |

## 目录结构

```
stu_network_toolbox/
├── README.md            # 本文件（仓库总览）
├── windows/             # Windows 版（自包含，独立构建）
└── linux/               # Linux 版（自包含，独立构建）
```

两版功能与界面保持一致（认证模块代码相同），仅平台实现层不同；配置文件互不兼容但支持通过「设置 → 导出/导入配置」互通（Linux 版导入 Windows 配置时自动做字段迁移）。

## 快速开始

- **Windows**：见 [windows/README.md](windows/README.md) 的「下载安装」（GitHub Releases 提供安装包）
- **Linux**：
  ```bash
  sudo apt install ./linux/ 下构建的 deb 包      # 安装
  # 或开发运行：
  cd linux && ./run.sh
  ```

## 构建

| 版本 | 产物 | 构建方式 |
|------|------|---------|
| Windows | `Setup-x.x.x.exe` | `windows/build_setup.bat`（PyInstaller + Inno Setup） |
| Linux | `stu-network-toolbox_*.deb` | `linux/build_deb.sh`（PyInstaller + dpkg-deb） |

## 作者与版权

**Leung Janhou (Liang Renhao 梁仁豪)**

Copyright (c) 2026 Leung Janhou. All rights reserved.

本软件及其源码为作者个人作品，受《中华人民共和国著作权法》及国际版权公约保护。未经作者书面授权，任何单位和个人不得复制、修改、传播本软件或其源码，不得二次打包发布，不得用于商业用途。
