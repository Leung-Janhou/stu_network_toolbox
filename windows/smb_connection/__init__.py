# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 连接模块（客户端）：net use 映射网络驱动器，连接其他机器共享出来的 SMB 目录

与 smb_service（服务端，共享出去）互补；多配置管理与断线重连的编排风格
对齐 Linux 端 smb_mount 模块。
"""
