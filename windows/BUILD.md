# 开发与构建指南

本文档介绍汕头大学网络工具箱的工程结构、开发环境搭建与打包发布流程。功能与使用说明请见 [README.md](README.md)。

## 目录结构

```
stu_network_toolbox/
├── main.py              # 主入口
├── main_window.py       # 主窗口 + 一键联动逻辑 + 主页控制按钮 + 设置页
├── config.py            # 配置管理（JSON 持久化，含导入/导出）
├── theme.py             # 全局 QSS 主题
├── tray_icon.py         # 系统托盘（四态图标）
├── autostart.py         # 开机自启（注册表）
├── make_icon.py / make_watermark.py  # 图标与水印生成脚本
├── net_auth/            # 校园网认证模块
│   ├── auth_worker.py   #   HTTP 认证请求工作线程
│   ├── scheduler.py     #   定时调度器
│   ├── net_monitor.py   #   网络连通性检测
│   ├── flow_query.py    #   当天流量查询与 HTML 解析
│   └── flow_monitor.py  #   流量定时查询与低流量告警
├── ssh_tunnel/          # SSH 隧道模块
│   ├── manager.py       #   多隧道统一管理
│   └── worker.py        #   plink 进程管理（单隧道工作线程）
├── sshfs_mount/         # SSHFS 挂载模块
│   ├── manager.py       #   多挂载统一管理
│   └── worker.py        #   sshfs-win.exe 进程管理
├── tabs/                # 各功能标签页 UI
│   └── flow_widget.py   #   主页/校园网页共享的流量面板
├── tests/               # 离线单元测试（python -m unittest discover -s tests）
├── plink.exe            # PuTTY plink（内置 SSH 客户端，随包分发）
├── icon.ico / watermark.png          # 应用图标与校徽水印
├── build.spec           # PyInstaller 打包配置（--onedir）
├── build.bat            # PyInstaller 单步打包脚本
├── build_setup.bat      # 一键完整打包脚本（PyInstaller + Inno Setup）
├── installer.iss        # Inno Setup 安装包脚本
├── info_before.txt / info_after.txt  # 安装包前后页文案
├── requirements.txt     # Python 依赖
└── UI设计说明文档.txt     # UI 结构与样式设计说明
```

## 开发环境

- Windows 10/11 64 位
- Python 3.13（打包依赖 `python313.dll`）
- PySide6 >= 6.6.0、PyInstaller >= 6.0.0（见 `requirements.txt`）
- 运行时依赖：当前目录下的 `plink.exe`（缺失时从 [PuTTY 官网](https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html) 下载）；SSHFS 挂载功能需本机安装 [SSHFS-Win](https://github.com/winfsp/sshfs-win)

## 开发运行

```bash
pip install -r requirements.txt
python main.py
```

## 打包发布

### 方式一：一键完整打包（推荐）

执行 `build_setup.bat`，自动完成：环境检查（plink.exe / Inno Setup / Python）→ 关闭残留进程 → 清理旧构建 → 安装依赖 → PyInstaller 打包 → Inno Setup 编译安装包。

- 默认假设 Inno Setup 6 安装在 `D:\Inno Setup 6\`，路径不同请修改脚本中的 `ISCC_EXE`。

### 方式二：分步打包

1. **PyInstaller 打包**（目录模式 `--onedir`）：

   ```bash
   build.bat
   # 或: pyinstaller build.spec --noconfirm
   ```

   产物：`dist/汕头大学网络工具箱/`，内含启动器 exe 与 `_internal/` 依赖目录（PySide6、plink.exe、icon.ico、watermark.png 等）。

2. **Inno Setup 编译安装包**：

   ```bash
   ISCC.exe installer.iss
   ```

   产物：`Output/汕头大学网络工具箱-Setup-<版本>.exe`（默认安装到 `D:\汕头大学网络工具箱`，不写系统目录、无需管理员权限、卸载不删用户配置）。

### 发布新版本时的版本号更新点

- `build.spec` 顶部注释及版本说明
- `installer.iss` 中的 `AppVersion`
- `build_setup.bat` 中的产物文件名
- `info_before.txt` / `info_after.txt` 中的版本号

`build/`、`dist/`、`Output/`、`__pycache__/` 均为构建产物，已通过 `.gitignore` 排除，不会进入版本库。
