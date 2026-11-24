#!/usr/bin/env bash
# 汕头大学网络工具箱（Linux 版）- 安装脚本
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
#
# 用法:
#   ./install.sh          安装到当前用户（~/.local/share/applications + hicolor 图标）
#   ./install.sh --uninstall  卸载桌面集成（不删除项目目录与用户配置）
#
# 说明:
#   - 安装后可在应用菜单搜索「汕头大学网络工具箱」启动
#   - 「开机自启动」由软件内部管理（写入 ~/.config/autostart/）
#   - 用户配置位于 ~/.config/stu_network_toolbox/，卸载不会删除
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="stu-network-toolbox"
DESKTOP_SRC="$SCRIPT_DIR/stu-network-toolbox.desktop"

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DESKTOP_DST="$DATA_HOME/applications/$APP_ID.desktop"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"
ICON_DST="$ICON_DIR/$APP_ID.png"

uninstall() {
    rm -f "$DESKTOP_DST" "$ICON_DST"
    update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true
    echo "已卸载桌面集成: $DESKTOP_DST"
    echo "（项目目录与用户配置 ~/.config/stu_network_toolbox/ 未删除）"
}

if [[ "${1:-}" == "--uninstall" ]]; then
    uninstall
    exit 0
fi

if [[ "$(uname -s)" != "Linux" ]]; then
    echo "错误：本脚本仅支持 Linux" >&2
    exit 1
fi
if [[ ! -f "$DESKTOP_SRC" ]]; then
    echo "错误：找不到 $DESKTOP_SRC，请在项目根目录运行" >&2
    exit 1
fi

# 生成 Exec 命令：优先 PyInstaller 打包产物（onedir / onefile），回退 run.sh 开发模式
if [[ -x "$SCRIPT_DIR/dist/StuNetworkToolbox/StuNetworkToolbox" ]]; then
    EXEC_CMD="$SCRIPT_DIR/dist/StuNetworkToolbox/StuNetworkToolbox"
elif [[ -x "$SCRIPT_DIR/dist/StuNetworkToolbox" && ! -d "$SCRIPT_DIR/dist/StuNetworkToolbox" ]]; then
    EXEC_CMD="$SCRIPT_DIR/dist/StuNetworkToolbox"
elif [[ -f "$SCRIPT_DIR/main.py" ]]; then
    EXEC_CMD="\"$SCRIPT_DIR/run.sh\""
else
    echo "错误：项目目录中既无打包产物也无 main.py" >&2
    exit 1
fi

mkdir -p "$DATA_HOME/applications" "$ICON_DIR"

# 写入 .desktop（替换 Exec / Icon 占位符）
sed -e "s|__EXEC__|$EXEC_CMD|g" -e "s|__ICON__|$ICON_DST|g" \
    "$DESKTOP_SRC" > "$DESKTOP_DST"

# 安装图标
if [[ -f "$SCRIPT_DIR/icon.png" ]]; then
    cp "$SCRIPT_DIR/icon.png" "$ICON_DST"
fi

update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true

echo "安装完成："
echo "  菜单项: $DESKTOP_DST"
echo "  启动命令: $EXEC_CMD"
echo "  图标: $ICON_DST"
echo ""
echo "提示：SSHFS 挂载功能需要系统安装 sshfs（sudo apt install sshfs）"
