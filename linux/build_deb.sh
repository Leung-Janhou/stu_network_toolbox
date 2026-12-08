#!/usr/bin/env bash
# 汕头大学网络工具箱（Linux 版）- .deb 安装包构建脚本
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
#
# 用法:
#   ./build_deb.sh                # 完整构建: PyInstaller 打包 + 组装 .deb
#   ./build_deb.sh --skip-build   # 跳过 PyInstaller，复用现有 dist/ 产物
#
# 产物: stu-network-toolbox_<版本>_<架构>.deb
# 安装: sudo apt install ./stu-network-toolbox_*.deb
# 卸载: sudo apt remove stu-network-toolbox   （保留 ~/.config/stu_network_toolbox 用户配置）
#
# 安装布局（系统级）:
#   /opt/stu-network-toolbox/                      应用本体（PyInstaller onedir）
#   /usr/share/applications/stu-network-toolbox.desktop   应用菜单项
#   /usr/share/icons/hicolor/256x256/apps/         应用图标
#   /usr/share/doc/stu-network-toolbox/            README 与版权信息
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PKG="stu-network-toolbox"
# 维护者信息（按需修改）
MAINTAINER="Leung Janhou (Liang Renhao 梁仁豪) <leungjanhou@users.noreply.local>"

# ---- 版本号从 config.py 读取，保持单一来源 ----
PY=.venv/bin/python
[[ -x "$PY" ]] || PY=python3
VERSION="$($PY -c "import sys; sys.path.insert(0, '.'); from config import APP_VERSION; print(APP_VERSION)")"
ARCH="$(dpkg --print-architecture)"
DEB="${PKG}_${VERSION}_${ARCH}.deb"

# ---- 1. PyInstaller 打包 ----
if [[ "${1:-}" != "--skip-build" ]]; then
    .venv/bin/pyinstaller --clean --noconfirm \
        --name StuNetworkToolbox --windowed --onedir \
        --add-data "icon.png:." --add-data "watermark.png:." \
        main.py
fi
if [[ ! -x "dist/StuNetworkToolbox/StuNetworkToolbox" ]]; then
    echo "错误：缺少打包产物 dist/StuNetworkToolbox/StuNetworkToolbox（去掉 --skip-build 重新构建）" >&2
    exit 1
fi

# ---- 2. 组装 debian 目录树 ----
STAGE="$(mktemp -d)"
chmod 755 "$STAGE"  # mktemp 默认 700，规范为 755
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/opt" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons/hicolor/256x256/apps" \
         "$STAGE/usr/share/doc/$PKG"

# 应用本体
cp -r "dist/StuNetworkToolbox" "$STAGE/opt/$PKG"
chmod 755 "$STAGE/opt/$PKG/StuNetworkToolbox"

# 图标 + 菜单项（系统级；Exec 指向 /opt）
cp "icon.png" "$STAGE/usr/share/icons/hicolor/256x256/apps/$PKG.png"
sed -e "s|__EXEC__|/opt/$PKG/StuNetworkToolbox|g" \
    -e "s|__ICON__|$PKG|g" \
    "stu-network-toolbox.desktop" > "$STAGE/usr/share/applications/$PKG.desktop"
chmod 644 "$STAGE/usr/share/applications/$PKG.desktop" \
          "$STAGE/usr/share/icons/hicolor/256x256/apps/$PKG.png"

# 文档与版权
cp README.md "$STAGE/usr/share/doc/$PKG/README.md"
cat > "$STAGE/usr/share/doc/$PKG/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: $PKG
Source: 本地构建（作者私有项目）

Copyright: Copyright (c) 2026 Leung Janhou (Liang Renhao 梁仁豪). All rights reserved.
License: Proprietary
 本软件及其源码为作者个人作品，受《中华人民共和国著作权法》及国际版权公约保护。
 未经作者书面授权，任何单位和个人不得复制、修改、传播本软件或其源码，
 不得二次打包发布，不得用于商业用途。
EOF
chmod 644 "$STAGE/usr/share/doc/$PKG/README.md" "$STAGE/usr/share/doc/$PKG/copyright"

# ---- 3. DEBIAN 控制文件 ----
SIZE_KB="$(du -sk "$STAGE/opt" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: $MAINTAINER
Installed-Size: $SIZE_KB
Depends: openssh-client, sshfs, cifs-utils
Section: net
Priority: optional
Description: 汕头大学网络工具箱（Linux 版）
 校园网认证、SSH 隧道、SSHFS 挂载一体化桌面工具箱。
 支持一键联动、系统托盘常驻、每日定时登录、断线自动重连、
 开机自启与配置导入导出；基于 PySide6，经 PyInstaller 打包。
 .
 本软件为作者个人作品，未经授权不得复制、传播或用于商业用途。
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
echo "--------------------------------------------------------------"
echo " 汕头大学网络工具箱安装完成，可在应用菜单搜索启动。"
echo " 提示：若之前用过项目内 install.sh 的用户级安装，"
echo "       请在其项目目录执行 ./install.sh --uninstall，"
echo "       避免旧菜单项遮盖系统菜单项。"
echo "--------------------------------------------------------------"
EOF

cat > "$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
# 卸载不删除用户配置 ~/.config/stu_network_toolbox/（与 Windows 版卸载行为一致）
set -e
if [ "$1" = "remove" ] && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications || true
fi
exit 0
EOF

chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"
chmod 644 "$STAGE/DEBIAN/control"

# ---- 4. 构建 .deb ----
dpkg-deb --build --root-owner-group "$STAGE" "$SCRIPT_DIR/$DEB"
echo
echo "=== 构建完成: $DEB ==="
ls -lh "$SCRIPT_DIR/$DEB"
echo "安装: sudo apt install ./$DEB"
echo "卸载: sudo apt remove $PKG"
