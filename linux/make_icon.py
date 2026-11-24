# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
r"""SVG → 多尺寸 PNG → 多尺寸 ICO 转换脚本

用法:
    py make_icon.py <input.svg> [output.ico]

示例:
    py make_icon.py "H:\1x\SVG\STU.svg" icon.ico
    py make_icon.py "H:\1x\SVG\STU.svg"  # 默认输出 icon.ico
"""
import sys
import os
from svglib.svglib import svg2rlg
from reportlab.graphics import renderPM
from PIL import Image

# ICO 包含的所有尺寸（Windows 推荐全集）
ICON_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def svg_to_png(svg_path, png_path, size=512):
    """SVG → PNG（指定尺寸，最大 512 以保证清晰度）"""
    drawing = svg2rlg(svg_path)
    if drawing is None:
        raise RuntimeError(f"无法解析 SVG: {svg_path}")
    # 用 renderPM 的 width/height 参数直接指定输出尺寸（自动缩放）
    renderPM.drawToFile(drawing, png_path, fmt='PNG', width=size, height=size, dpi=300)
    return png_path


def png_to_ico(png_path, ico_path, sizes=None):
    """PNG → 多尺寸 ICO"""
    if sizes is None:
        sizes = ICON_SIZES
    img = Image.open(png_path)
    # 确保是 RGBA 模式（支持透明）
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    # Pillow 9.1+ 直接接受 sizes 参数，会自动缩放
    img.save(ico_path, format='ICO', sizes=sizes)
    return ico_path


def main():
    if len(sys.argv) < 2:
        print("用法: py make_icon.py <input.svg> [output.ico]")
        print("示例: py make_icon.py STU.svg icon.ico")
        sys.exit(1)

    svg_path = sys.argv[1]
    if not os.path.exists(svg_path):
        print(f"错误: SVG 文件不存在: {svg_path}")
        sys.exit(1)

    # 默认输出到当前目录的 icon.ico
    if len(sys.argv) >= 3:
        ico_path = sys.argv[2]
    else:
        ico_path = "icon.ico"

    # 临时 PNG 文件
    tmp_png = "_tmp_icon_512.png"

    try:
        # Step 1: SVG → PNG (512×512)
        print(f"[1/3] SVG → PNG (512×512)...")
        print(f"      输入: {svg_path}")
        svg_to_png(svg_path, tmp_png, size=512)
        png_size = os.path.getsize(tmp_png)
        print(f"      ✓ 临时 PNG: {tmp_png} ({png_size} bytes)")

        # Step 2: PNG → ICO (多尺寸)
        print(f"[2/3] PNG → ICO (多尺寸 {ICON_SIZES})...")
        png_to_ico(tmp_png, ico_path, ICON_SIZES)
        ico_size = os.path.getsize(ico_path)
        print(f"      ✓ ICO 输出: {ico_path} ({ico_size} bytes)")

        # Step 3: 验证 ICO 内容
        print(f"[3/3] 验证 ICO...")
        verify = Image.open(ico_path)
        print(f"      ✓ ICO 格式: {verify.format}")
        print(f"      ✓ 包含尺寸: {verify.info.get('sizes', '未知')}")

        print(f"\n完成！ICO 文件: {os.path.abspath(ico_path)}")
        print(f"  尺寸: {ICON_SIZES}")
        print(f"  大小: {ico_size} bytes ({ico_size/1024:.1f} KB)")
    finally:
        # 清理临时文件
        if os.path.exists(tmp_png):
            os.remove(tmp_png)


if __name__ == '__main__':
    main()
