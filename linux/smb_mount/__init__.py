# -*- coding: utf-8 -*-
# 作者 Author: Leung Janhou (Liang Renhao 梁仁豪)
# Copyright (c) 2026 Leung Janhou. All rights reserved. 保留所有权利，未经授权不得复制、传播或商用。
"""SMB 网络磁盘挂载模块：通过 pkexec + mount.cifs 挂载 SMB 共享到指定路径

凭据经临时 credentials 文件注入（mkstemp + 0700，用完即删）；
挂载成败以 /proc/self/mounts 中的 cifs 条目为准。
"""
