# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""汕头大学网络工具箱 - 半透明马卡龙配色主题 (v1.0.2)

设计理念：
- 纯白底色 + 校徽水印背景（高透明度，不影响使用）
- 柔和淡雅的马卡龙粉彩色系作为强调色
- 使用 rgba() 实现半透明效果
- 配色协调统一，避免强烈对比

v1.0.2 改动：
- 全局 QWidget 选择器改为 QMainWindow + QDialog，避免 QMessageBox 被强制白色背景
  覆盖（实际造成黑底）以及子控件被全局 background-color 影响导致水印不可见
- 添加 QMessageBox / QDialog 专用 QSS，确保消息框背景为白色、文字深色可读
- 修复 QSpinBox 上下箭头按钮消失问题（明确指定 subcontrol 位置 + 显示箭头）
- 修复 QScrollBar handle 半透明度过高导致几乎不可见的问题

配色方案（v1.0.2 白底 + 校徽水印）：
- 主背景      #FFFFFF  纯白（让水印清晰可见）
- 主色调蓝    rgba(137, 196, 244, 0.9)   天空蓝
- 强调色粉    rgba(244, 177, 188, 0.9)   马卡龙粉
- 成功色绿    rgba(168, 225, 188, 0.95)  薄荷绿
- 警告色黄    rgba(255, 222, 173, 0.95)  鹅黄
- 错误色红    rgba(244, 167, 167, 0.95)  珊瑚红
- 外部色紫    rgba(200, 177, 217, 0.95)  淡紫
- 空闲色灰    rgba(200, 200, 200, 0.9)   浅灰
"""


# ===== 颜色常量（供 Python 代码引用，如状态点颜色、卡片边框等）=====

# 主题色（v1.0.2：底色纯白，配合校徽水印背景）
COLOR_BG = "#FFFFFF"                       # 主背景：纯白（让水印更清晰）
COLOR_BG_PANEL = "rgba(255, 255, 255, 0.92)"  # 面板背景：半透明白
COLOR_TEXT = "#2D2D2D"                     # 主文字：深灰（高对比度）
COLOR_TEXT_LIGHT = "#5C5C5C"               # 次文字：中灰
COLOR_BORDER = "rgba(200, 200, 200, 0.5)"  # 边框：半透明浅灰

# 马卡龙主色（按钮、强调元素）
MACARON_BLUE = "rgba(137, 196, 244, 0.9)"       # 天空蓝（主操作）
MACARON_PINK = "rgba(244, 177, 188, 0.9)"        # 马卡龙粉（强调）
MACARON_GREEN = "rgba(168, 225, 188, 0.95)"     # 薄荷绿（成功/保存）
MACARON_YELLOW = "rgba(255, 222, 173, 0.95)"    # 鹅黄（警告）
MACARON_CORAL = "rgba(244, 167, 167, 0.95)"     # 珊瑚红（错误）
MACARON_PURPLE = "rgba(200, 177, 217, 0.95)"    # 淡紫（外部挂载）
MACARON_GRAY = "rgba(200, 200, 200, 0.9)"       # 浅灰（空闲/停止）
MACARON_MINT = "rgba(168, 225, 188, 0.9)"       # 薄荷（备用）

# 不透明版本（用于文字颜色，确保可读性）
COLOR_BLUE_SOLID = "#5B9BD5"
COLOR_PINK_SOLID = "#E29CA6"
COLOR_GREEN_SOLID = "#7FBF8E"
COLOR_YELLOW_SOLID = "#E0B964"
COLOR_CORAL_SOLID = "#D88888"
COLOR_PURPLE_SOLID = "#9B7DB4"
COLOR_GRAY_SOLID = "#999999"


# ===== 状态颜色映射（供各 Tab 使用）=====

# 通用状态颜色（不透明，用于状态点）
STATUS_COLORS = {
    "stopped":       COLOR_GRAY_SOLID,     # 已停止：灰
    "idle":          COLOR_GRAY_SOLID,     # 空闲：灰
    "mounting":      COLOR_BLUE_SOLID,     # 挂载中：蓝
    "connecting":    COLOR_BLUE_SOLID,     # 连接中：蓝
    "authenticating": COLOR_BLUE_SOLID,    # 认证中：蓝
    "mounted":       COLOR_GREEN_SOLID,    # 已挂载：绿
    "connected":     COLOR_GREEN_SOLID,    # 已连接：绿
    "success":       COLOR_GREEN_SOLID,    # 成功：绿
    "remounting":    COLOR_YELLOW_SOLID,   # 重挂载：黄
    "reconnecting":  COLOR_YELLOW_SOLID,   # 重连：黄
    "failed":        COLOR_CORAL_SOLID,    # 失败：珊瑚红
    "error":         COLOR_CORAL_SOLID,    # 错误：珊瑚红
    "external":      COLOR_PURPLE_SOLID,   # 外部挂载：紫
}

# 卡片边框颜色（半透明，用于状态卡片 QFrame）
CARD_BORDER_COLORS = {
    "auth":   MACARON_PINK,     # 校园网认证卡片：马卡龙粉
    "tunnel": MACARON_BLUE,     # SSH 隧道卡片：天空蓝
    "mount":  MACARON_PURPLE,   # SSHFS 挂载卡片：淡紫
}


# ===== 全局 QSS 样式表 =====

GLOBAL_QSS = f"""
/* ===== 全局字体与颜色（v1.0.2：不再对 QWidget 设 background-color，避免覆盖 QMessageBox 与水印）=====
   注：QMainWindow 自身的背景在 main_window.py 的 paintEvent 中绘制（白底 + 校徽水印）。
   其他子控件（QLabel/QPushButton 等）按需设置自己的背景色，默认透明继承父级。
*/
* {{
    color: {COLOR_TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}}

QMainWindow, QDialog {{
    background-color: {COLOR_BG};
}}

/* ===== 对话框 / 消息框（v1.0.2：彻底修复黑底问题）=====
   之前 `QWidget {{ background-color: white }}` 全局选择器在某些 Qt 版本下
   会与系统原生对话框冲突导致黑底。
   v1.0.2 解决方案：
   1. 在 main.py 中设置 app.setStyle("fusion") 强制 fusion 风格，让 QSS 完全控制外观
   2. 这里为 QDialog 系列指定完整的白色背景 + 深色文字 + 按钮样式
*/
QMessageBox, QDialog, QInputDialog, QFileDialog {{
    background-color: #FFFFFF;
    color: {COLOR_TEXT};
}}
QMessageBox QLabel, QDialog QLabel {{
    color: {COLOR_TEXT};
    background-color: transparent;
}}
QMessageBox QTextEdit, QMessageBox QPlainTextEdit {{
    background-color: #FAFAFA;
    color: {COLOR_TEXT};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
}}
/* 消息框内的按钮：明确指定浅色背景避免被全局 QPushButton 样式覆盖 */
QMessageBox QPushButton, QDialog QPushButton {{
    background-color: rgba(245, 245, 245, 0.95);
    color: {COLOR_TEXT};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    padding: 5px 16px;
    min-width: 70px;
}}
QMessageBox QPushButton:hover, QDialog QPushButton:hover {{
    background-color: rgba(137, 196, 244, 0.5);
    border: 1px solid rgba(137, 196, 244, 0.8);
}}
QMessageBox QPushButton:pressed, QDialog QPushButton:pressed {{
    background-color: rgba(137, 196, 244, 0.8);
}}

/* ===== QTabWidget 选项卡 ===== */
QTabWidget::pane {{
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
    background-color: {COLOR_BG_PANEL};
    padding: 4px;
}}

QTabBar::tab {{
    background-color: rgba(255, 255, 255, 0.7);
    color: {COLOR_TEXT_LIGHT};
    padding: 8px 18px;
    margin: 2px 2px 0 2px;
    border: 1px solid {COLOR_BORDER};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    min-width: 80px;
    font-weight: 500;
}}

QTabBar::tab:selected {{
    background-color: {MACARON_BLUE};
    color: white;
    font-weight: bold;
}}

QTabBar::tab:hover:!selected {{
    background-color: rgba(137, 196, 244, 0.5);
    color: {COLOR_TEXT};
}}

/* ===== 按钮 ===== */
QPushButton {{
    background-color: rgba(255, 255, 255, 0.85);
    color: {COLOR_TEXT};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 6px 14px;
    font-size: 12px;
    min-height: 18px;
}}

QPushButton:hover {{
    background-color: rgba(137, 196, 244, 0.5);
    border: 1px solid rgba(137, 196, 244, 0.8);
}}

QPushButton:pressed {{
    background-color: rgba(137, 196, 244, 0.8);
}}

QPushButton:disabled {{
    background-color: rgba(220, 220, 220, 0.5);
    color: #BBBBBB;
}}

/* ===== 输入框（QLineEdit / QComboBox）===== */
QLineEdit, QComboBox {{
    background-color: rgba(255, 255, 255, 0.85);
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    padding: 4px 6px;
    color: {COLOR_TEXT};
    selection-background-color: rgba(137, 196, 244, 0.6);
}}

QLineEdit:focus, QComboBox:focus {{
    border: 1px solid rgba(137, 196, 244, 0.9);
    background-color: rgba(255, 255, 255, 0.95);
}}

/* ===== QSpinBox（v1.0.2：不再自定义 subcontrol，让 Qt 用 native 渲染）=====
   之前为 QSpinBox 单独写 subcontrol-position / up-button / down-button 的 QSS，
   会导致 Qt 停用 native 渲染，按钮内空白无 ▲▼ 箭头。
   现在只设置背景/边框/最小高度，subcontrol 由 native style 自动绘制 ▲▼ 箭头。
   高度通过 min-height 保证可读性，宽度由内容自适应。
*/
QSpinBox {{
    background-color: rgba(255, 255, 255, 0.95);
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    padding: 3px 6px;
    color: {COLOR_TEXT};
    selection-background-color: rgba(137, 196, 244, 0.6);
    min-height: 22px;
    /* 让 SpinBox 可随窗口/布局缩放，最小宽度限制 */
    min-width: 80px;
}}

QSpinBox:focus {{
    border: 1px solid rgba(137, 196, 244, 0.9);
    background-color: #FFFFFF;
}}

/* ===== 列表 ===== */
QListWidget {{
    background-color: rgba(255, 255, 255, 0.7);
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 2px;
    color: {COLOR_TEXT};
}}

QListWidget::item {{
    padding: 6px 8px;
    border-radius: 4px;
}}

QListWidget::item:selected {{
    background-color: rgba(137, 196, 244, 0.6);
    color: {COLOR_TEXT};
    font-weight: bold;
}}

QListWidget::item:hover {{
    background-color: rgba(244, 177, 188, 0.3);
}}

/* ===== 文本编辑框（日志） ===== */
QTextEdit {{
    background-color: rgba(255, 255, 255, 0.85);
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 4px;
    color: {COLOR_TEXT};
    selection-background-color: rgba(137, 196, 244, 0.6);
}}

/* ===== QGroupBox ===== */
QGroupBox {{
    background-color: rgba(255, 255, 255, 0.6);
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 8px;
    color: {COLOR_TEXT};
    font-weight: bold;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: {COLOR_BLUE_SOLID};
}}

/* ===== QCheckBox ===== */
QCheckBox {{
    color: {COLOR_TEXT};
    spacing: 6px;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {COLOR_BORDER};
    border-radius: 3px;
    background-color: rgba(255, 255, 255, 0.85);
}}

QCheckBox::indicator:checked {{
    background-color: {MACARON_GREEN};
    border: 1px solid rgba(168, 225, 188, 0.95);
    image: none;
}}

/* ===== QScrollBar（v1.0.2：提高 handle 对比度，避免几乎不可见）===== */
QScrollBar:vertical {{
    background: rgba(255, 255, 255, 0.6);
    width: 12px;
    border: none;
    border-radius: 6px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background: rgba(150, 150, 150, 0.7);
    min-height: 30px;
    border-radius: 5px;
    margin: 1px;
}}

QScrollBar::handle:vertical:hover {{
    background: rgba(91, 155, 213, 0.85);
}}

QScrollBar::handle:vertical:pressed {{
    background: rgba(91, 155, 213, 1.0);
}}

/* 显式保留上下页翻按钮（避免被隐藏，显示 ▲▼ 箭头） */
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    background: rgba(245, 245, 245, 0.9);
    height: 14px;
    border: none;
    subcontrol-origin: margin;
}}
QScrollBar::add-line:vertical {{
    subcontrol-position: bottom;
}}
QScrollBar::sub-line:vertical {{
    subcontrol-position: top;
}}
QScrollBar::add-line:vertical:hover, QScrollBar::sub-line:vertical:hover {{
    background: rgba(137, 196, 244, 0.5);
}}

QScrollBar:horizontal {{
    background: rgba(255, 255, 255, 0.6);
    height: 12px;
    border: none;
    border-radius: 6px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background: rgba(150, 150, 150, 0.7);
    min-width: 30px;
    border-radius: 5px;
    margin: 1px;
}}

QScrollBar::handle:horizontal:hover {{
    background: rgba(91, 155, 213, 0.85);
}}

QScrollBar::handle:horizontal:pressed {{
    background: rgba(91, 155, 213, 1.0);
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    background: rgba(245, 245, 245, 0.9);
    width: 14px;
    border: none;
    subcontrol-origin: margin;
}}
QScrollBar::add-line:horizontal {{
    subcontrol-position: right;
}}
QScrollBar::sub-line:horizontal {{
    subcontrol-position: left;
}}
QScrollBar::add-line:horizontal:hover, QScrollBar::sub-line:horizontal:hover {{
    background: rgba(137, 196, 244, 0.5);
}}

/* ===== QSplitter ===== */
QSplitter::handle {{
    background-color: {COLOR_BORDER};
}}

QSplitter::handle:horizontal {{ width: 2px; }}
QSplitter::handle:vertical {{ height: 2px; }}

/* ===== QLabel（特殊样式通过对象名区分） ===== */
QLabel {{
    background-color: transparent;
    color: {COLOR_TEXT};
}}

/* ===== QMenu（托盘右键菜单） ===== */
QMenu {{
    background-color: rgba(255, 255, 255, 0.97);
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 4px;
    color: {COLOR_TEXT};
}}

QMenu::item {{
    padding: 6px 24px 6px 16px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: rgba(137, 196, 244, 0.6);
}}

QMenu::separator {{
    height: 1px;
    background: {COLOR_BORDER};
    margin: 4px 8px;
}}
"""


# ===== 按钮样式快捷函数 =====

def primary_button_style():
    """主操作按钮样式（马卡龙蓝）"""
    return (
        f"background-color: {MACARON_BLUE}; color: white; "
        f"padding: 8px 20px; font-size: 14px; font-weight: bold; "
        f"border: none; border-radius: 6px;"
    )


def success_button_style():
    """成功/保存按钮样式（薄荷绿）"""
    return (
        f"background-color: {MACARON_GREEN}; color: #2D5F3F; "
        f"padding: 8px 20px; font-size: 14px; font-weight: bold; "
        f"border: none; border-radius: 6px;"
    )


def danger_button_style():
    """危险/删除按钮样式（珊瑚红）"""
    return (
        f"background-color: {MACARON_CORAL}; color: white; "
        f"padding: 8px 20px; font-size: 14px; font-weight: bold; "
        f"border: none; border-radius: 6px;"
    )


def warning_button_style():
    """警告按钮样式（鹅黄）"""
    return (
        f"background-color: {MACARON_YELLOW}; color: #6B5A2D; "
        f"padding: 6px 16px; "
        f"border: none; border-radius: 6px;"
    )


def status_card_style(accent_color):
    """状态卡片样式（带半透明边框，白色底，v1.0.1）"""
    return (
        f"QFrame {{ "
        f"  border: 2px solid {accent_color}; "
        f"  border-radius: 10px; "
        f"  background-color: rgba(255, 255, 255, 0.92); "
        f"  padding: 10px; "
        f"}}"
    )
