# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
r"""从 STU.svg 生成高透明度校徽水印 PNG

输出 watermark.png（512×512，透明度 ~8%），用作主窗口背景水印。
依赖：svglib, reportlab, rlPyCairo, Pillow
"""
import os
import sys
from svglib.svglib import svg2rlg
from reportlab.graphics import renderPM
from PIL import Image


def svg_to_png(svg_path, png_path, size=512):
    """SVG → PNG（指定尺寸）"""
    drawing = svg2rlg(svg_path)
    if drawing is None:
        raise RuntimeError(f"无法解析 SVG: {svg_path}")
    renderPM.drawToFile(drawing, png_path, fmt='PNG', width=size, height=size, dpi=300)
    return png_path


def make_watermark(src_png, out_png, alpha=20):
    """将原始 PNG 转为半透明水印

    alpha: 0-255，越小越透明。20 ≈ 8% 不透明度
    """
    img = Image.open(src_png)
    if img.mode != 'RGBA':
        img = img.convert('RGBA')

    # 调整 alpha 通道实现整体透明度
    r, g, b, a = img.split()
    # 原始 alpha 乘以目标比例
    new_alpha = a.point(lambda v: int(v * alpha / 255))
    img.putalpha(new_alpha)

    img.save(out_png, format='PNG')
    return out_png


def main():
    # 默认 SVG 路径
    svg_path = r"H:\1x\SVG\STU.svg"
    if len(sys.argv) >= 2:
        svg_path = sys.argv[1]

    if not os.path.exists(svg_path):
        print(f"错误: SVG 文件不存在: {svg_path}")
        sys.exit(1)

    out_png = "watermark.png"
    tmp_png = "_tmp_stu_512.png"

    try:
        print(f"[1/2] SVG → PNG (512×512)...")
        svg_to_png(svg_path, tmp_png, size=512)
        print(f"      ✓ 临时 PNG: {tmp_png}")

        print(f"[2/2] 生成水印 PNG（alpha=20, 约 8% 不透明度）...")
        make_watermark(tmp_png, out_png, alpha=20)
        print(f"      ✓ 水印输出: {out_png}")

        verify = Image.open(out_png)
        print(f"\n完成！水印文件: {os.path.abspath(out_png)}")
        print(f"     尺寸: {verify.size}, 模式: {verify.mode}")
    finally:
        if os.path.exists(tmp_png):
            os.remove(tmp_png)


if __name__ == '__main__':
    main()
