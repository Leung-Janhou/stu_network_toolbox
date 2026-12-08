# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 服务管理模块：启动/关闭宿主机 SMB 服务（LanmanServer）、防火墙规则与共享管理

查询类操作（服务状态 / 445 端口 / 共享列表 / 防火墙规则）不提权；
变更类操作（启停服务 / 增删防火墙规则 / 增删共享）通过 PowerShell Start-Process -Verb RunAs 提权执行。
"""
