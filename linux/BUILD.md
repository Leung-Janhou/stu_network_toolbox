# 开发与构建指南（Linux 版）

本文档介绍汕头大学网络工具箱 **Linux 版** 的工程结构、开发环境搭建与打包发布流程。功能与使用说明请见 [README.md](README.md)。

> 本版本已与 Windows 版 v1.0.5 功能同步（1.0.5-linux.1），与 Windows 版各自独立维护。

## 目录结构

```
stu_network_toolbox_linux/
├── main.py              # 主入口
├── main_window.py       # 主窗口 + 一键联动逻辑 + 主页控制按钮 + 设置页
├── config.py            # 配置管理（XDG 路径，JSON 持久化，含导入/导出与 Windows 配置迁移）
├── theme.py             # 全局 QSS 主题
├── tray_icon.py         # 系统托盘（icon.png + 动态回退图标）
├── autostart.py         # 开机自启（XDG Autostart .desktop）
├── make_icon.py / make_watermark.py  # 图标与水印生成脚本
├── net_auth/            # 校园网认证模块（与 Windows 版完全相同）
│   ├── auth_worker.py   #   HTTP 认证请求工作线程
│   ├── scheduler.py     #   定时调度器
│   ├── net_monitor.py   #   网络连通性检测
│   ├── flow_query.py    #   当天流量查询与 HTML 解析（含 TLS 回退）
│   └── flow_monitor.py  #   流量定时查询与低流量告警
├── ssh_tunnel/          # SSH 隧道模块（Linux 版：系统 OpenSSH）
│   ├── manager.py       #   多隧道统一管理
│   └── worker.py        #   ssh 子进程管理（-N -L + ExitOnForwardFailure）
├── sshfs_mount/         # SSHFS 挂载模块（Linux 版：原生 sshfs/FUSE）
│   ├── manager.py       #   多挂载统一管理
│   └── worker.py        #   sshfs -f 子进程管理 + /proc/mounts 检测 + fusermount 卸载
├── tabs/                # 各功能标签页 UI（含 flow_widget.py 共享流量面板）
├── tests/               # 离线单元测试（python -m unittest discover -s tests）
├── icon.png / icon.ico / watermark.png  # 应用图标与校徽水印（png 为 Linux 主用）
├── stu-network-toolbox.desktop  # 桌面菜单模板（install.sh 填充 Exec/Icon）
├── install.sh           # 桌面集成安装/卸载脚本
├── run.sh               # 开发运行脚本（自动建 venv）
├── requirements.txt     # Python 依赖
└── README.md            # 使用说明
```

## 运行时依赖

- Python ≥ 3.10、PySide6 ≥ 6.6.0
- `openssh-client`（SSH 隧道；系统预装）
- `sshfs`（SSHFS 挂载；`sudo apt install sshfs`）
- `fuse3`（`fusermount3`，随 sshfs 安装）
- 托盘图标：GNOME 需 `gnome-shell-extension-appindicator`，KDE/Cinnamon/XFCE 开箱即用

## 开发运行

```bash
# Ubuntu 首次准备（venv 支持与编译依赖）
sudo apt install python3.14-venv

# 方式一：run.sh 自动创建 venv 并安装依赖（推荐）
./run.sh

# 方式二：手动
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

配置文件位于 `~/.config/stu_network_toolbox/config.json`；若存在旧位置 `~/.stu_network_toolbox/config.json` 会自动迁移。

## 桌面集成（应用菜单）

```bash
./install.sh            # 安装 .desktop 到 ~/.local/share/applications + hicolor 图标
./install.sh --uninstall
```

安装后可从应用菜单搜索「汕头大学网络工具箱」启动；「开机自启动」由软件设置页管理（写入 `~/.config/autostart/`）。

## 打包发布（PyInstaller）

```bash
# 目录模式打包（推荐：启动快；Qt 应用官方推荐 onedir）
.venv/bin/pyinstaller --clean --noconfirm \
    --name StuNetworkToolbox \
    --windowed --onedir \
    --add-data "icon.png:." \
    --add-data "watermark.png:." \
    main.py
# 产物: dist/StuNetworkToolbox/StuNetworkToolbox（依赖在同级 _internal/ 目录）

# 单文件模式（--onefile，分发更简单但每次启动需解压，较慢）
# .venv/bin/pyinstaller --clean --noconfirm --name StuNetworkToolbox --windowed --onefile \
#     --add-data "icon.png:." --add-data "watermark.png:." main.py
```

说明：

- Linux 上 PyInstaller 产物**不跨发行版通用**，建议在与目标系统相同（或更老）的发行版上打包。
- `--windowed`：无控制台窗口（GUI 应用）。
- 打包后运行 `./install.sh` 会自动检测 `dist/` 产物并写入应用菜单（onedir/onefile 均支持）。
- 若需分发给其他同学，推荐直接构建 .deb 包（见下节）。

## 构建 .deb 安装包

```bash
./build_deb.sh                # 完整构建: PyInstaller 打包 + 组装 .deb
./build_deb.sh --skip-build   # 复用现有 dist/ 产物，只重新组装 .deb
# 产物: stu-network-toolbox_<版本>_<架构>.deb
```

安装布局（系统级，版本号自动从 `config.py` 的 `APP_VERSION` 读取）：

| 路径 | 内容 |
|---|---|
| `/opt/stu-network-toolbox/` | 应用本体（PyInstaller onedir） |
| `/usr/share/applications/stu-network-toolbox.desktop` | 应用菜单项 |
| `/usr/share/icons/hicolor/256x256/apps/` | 应用图标 |
| `/usr/share/doc/stu-network-toolbox/` | README 与版权信息 |

```bash
sudo apt install ./stu-network-toolbox_*.deb   # 自动安装依赖 openssh-client / sshfs
sudo apt remove stu-network-toolbox            # 卸载（保留 ~/.config/stu_network_toolbox 配置）
```

说明：

- 包内 `Depends: openssh-client, sshfs`，目标机器无需预装 Python/PySide6。
- deb 由 PyInstaller 产物组装，同样**不跨发行版/架构通用**（amd64 包只能在 x86_64 Debian 系发行版上安装）。
- 维护者信息（`MAINTAINER`）在 `build_deb.sh` 顶部修改。
- 若之前用过 `./install.sh` 的用户级桌面集成，安装 deb 后请执行 `./install.sh --uninstall`，
  避免旧的用户级菜单项遮盖系统级菜单项。

## 与 Windows 版的主要代码差异

| 文件 | 差异 |
|---|---|
| `config.py` | XDG 配置路径、`mount_point` 替代 `drive_letter`、`ssh_path` 替代 `plink_path`、Windows 配置导入迁移 |
| `autostart.py` | winreg → XDG Autostart `.desktop` |
| `ssh_tunnel/worker.py` | plink.exe → 系统 `ssh -N -L`，`ExitOnForwardFailure` + 端口探测判定成功，/proc 清理残留进程，私钥权限自动收紧 |
| `sshfs_mount/worker.py` | sshfs-win.exe + 盘符 → 原生 `sshfs -f` + 挂载点目录；/proc/self/mounts 检测；fusermount3 卸载；SSH_ASKPASS 密码注入；net use/cmd/PowerShell 后备检测全部移除 |
| `tabs/sshfs_mount_tab.py` | 盘符下拉 → 挂载点目录输入；移除 UNC 前缀与「盘符被占用视为成功」选项 |
| `main.py` / `tray_icon.py` | 图标优先 icon.png |
| `main_window.py` | 设置页 SSH/SSHFS 路径、文案（挂载点替代盘符）、日志等宽字体跟随系统 |

`net_auth/`、`theme.py`、`tabs/net_auth_tab.py`、`tabs/ssh_tunnel_tab.py`（除文案/字体）与 Windows 版保持一致。

## 作者与版权

**Leung Janhou (Liang Renhao 梁仁豪)** — Copyright (c) 2026 Leung Janhou. All rights reserved. 未经授权不得复制、修改、传播或用于商业用途。
