# 交接文档 — Windows 编译与完整测试（v1.0.4 SMB 全功能版）

> **交接背景**：本轮在 Linux 侧（VM）完成了 Windows 端全部代码改造与验证（语法/桩测试/离屏冒烟全绿），但 **PyInstaller 不支持跨平台编译**——Windows 版必须回到 Windows 宿主机打包。仓库在共享盘上，宿主机直接可见最新代码，无需 git 操作。
>
> **本批 Windows 端改动摘要**（详见文末附录）：
> 1. 「SMB 服务」页重构为**多共享管理**（共享列表 + 防火墙规则实体化，四象限布局）
> 2. 新增「SMB 连接」页（客户端 `net use` 映射盘符，多配置 + 断线重连 + 守门）
> 3. 主页状态卡片拆五张 + 可配置显隐；单实例检测；存量 bug 修复；多账号管理
> 4. 版本号保持 **1.0.4**（同属 SMB 功能集）

---

## 一、编译前环境检查（宿主机 PowerShell/CMD）

```bat
:: 1. 确认 Python 与打包链（此前已装：Python 3.14 + PySide6-Essentials + pyinstaller 6.22.3）
py --version
py -m PyInstaller --version

:: 2. 进入仓库（共享盘盘符以实际为准，此前为 F:）
cd /d "F:\projects\stu_network_toolbox\windows"

:: 3. 确认关键文件在位
dir main.py build.spec plink.exe icon.ico watermark.png
dir smb_connection tabs\smb_connection_tab.py
```

## 二、编译步骤

### 主路径：PyInstaller 目录模式（宿主机无 Inno Setup，不出 Setup.exe）

```bat
py -m PyInstaller build.spec --noconfirm
```

- 产物：`dist\汕头大学网络工具箱\StuNetworkToolbox.exe`（onedir，`_internal\` 为依赖）
- 编译耗时约 2~5 分钟；`build\` 中间目录可留可删
- **若要出 Setup.exe**：先装 Inno Setup 6（https://jrsoftware.org/isinfo.php），再 `ISCC.exe installer.iss`（可选，完整测试用 onedir 即可）

### 编译前注意事项（重要）

1. **备份配置**：首次运行新版本会自动迁移配置（防火墙规则/专属账号实体化）。
   ```bat
   copy "%USERPROFILE%\.stu_network_toolbox\config.json" "%USERPROFILE%\.stu_network_toolbox\config.json.bak-手动备份"
   ```
   迁移是幂等的（重复启动不会重复迁移），但备份是保险。
2. **旧版并存**：`D:\汕头大学网络工具箱\` 部署的是旧单共享版（无单实例），新旧版可同时运行互不干扰；完整测试请一律跑 `dist\` 里的新版。
3. **管理员权限**：SMB 服务/共享/防火墙相关操作会弹 UAC，测试时选「是」。

## 三、完整测试清单

### A. 启动与回归

- [ ] 启动 dist 版 → 共 **7 个标签页**（主窗口/校园网认证/SSH 隧道/SSHFS 挂载/SMB 服务/SMB 连接/设置）
- [ ] 首页 **五张状态卡片**：认证/SSH 隧道/SSHFS（默认隐藏）/SMB 服务/SMB 挂载
- [ ] 首次启动配置迁移：SMB 服务页规则列表出现「SMB-Toolbox-VMnet8 ★全局」，共享列表出现原共享条目（备注含「迁移自」），专属账号列表出现 `smbshare`（密码沿用旧配置）
- [ ] 校园网认证 / SSH 隧道 / SSHFS 挂载 / 托盘四态 基本回归

### B. SMB 服务页（四象限布局）

页面结构自检：顶部实时状态（左状态右启动/关闭按钮）∥ 全局专用账号（三行两列：账号列表下拉/账号名/密码 + 新建/保存/删除）；下方 QTabWidget「规则与共享（四象限）/运行日志」；四象限列宽 列表:配置 = 1:2。

- [ ] **多共享**：新增第二条共享（如 ProjectWoking → F:\）→ 启动 SMB 服务 → VM 内 `\\192.168.82.1\` 下两个共享都可见
- [ ] **规则实体**：规则列表新增一条规则（名字/子网）→ 「启用配置」→ 系统创建（`netsh advfirewall firewall show rule name=<名>`）→ 「禁用配置」→ 系统删除
- [ ] **设为全局配置**：互斥（标新自动清旧）；共享的规则下拉置空 = 引用全局规则
- [ ] **删除双重校验**：系统已创建的规则点删除 → 拦截（先禁用）；被启用共享引用的规则点删除 → 拦截（列出引用方）；共享仍在系统运行时点删除条目 → 拦截（先停用）。**均无强制删除键**
- [ ] **关闭服务开关**：确认框勾选「同时禁用防火墙规则」→ 规则从系统消失但列表条目保留 → 「启用配置」一键重建；不勾选 → 规则保留
- [ ] **多账号**：账号区新建专属账号（如 bio_user）→ 共享配置「专用账号」下拉选它 → 启用该共享 → VM 用该账号挂载验证 → 删除被引用账号 → 拦截并列出引用共享
- [ ] **启用/停用共享**：停用后再启用不再报「专属账号不存在」（bug 已修）

### C. SMB 连接页（客户端）

- [ ] 添加连接（`\\192.168.82.1\某共享` → 盘符 Z:）→ 连接 → 资源管理器出现盘符
- [ ] 断开（守门：手动 `net use Z: \\其他路径` 后断开应被拒绝）
- [ ] 全部连接 / 全部断开；断线重连（VM 里暂停共享目录对应服务再恢复，观察自动重连）

### D. 主页与设置

- [ ] 设置页「主页面状态卡片」**五个勾选**（新增 SMB 服务/SMB 挂载）→ 保存 → 卡片即时增减
- [ ] 卡片按钮同行等大；SMB 服务卡 = 服务状态+共享 x/y；SMB 挂载卡 = 连接 n/m
- [ ] **单实例**：再开第二个程序 → 按「重复启动时」设置分流（唤起主窗口/弹窗提示）
- [ ] **配置导出→导入往返**：导出应含 `smb_rules/smb_shares/smb_accounts/smb_connections` 四个新模块，导入后无损

### E. 已知行为说明（非 bug）

- 共享「停用」/关闭服务只作用于**系统实例**，配置条目永远保留；共享未指定账号时以 **Everyone 授权**
- 「启用配置」单条启用会**重建**该规则（保证子网与配置一致）
- 全局账号标记互斥：标新自动清旧；取消全局标记时若有共享置空引用会拦截

## 四、常见坑速查

| 坑 | 对策 |
|---|---|
| 编译报 `plink.exe not found` | 确认 `windows\plink.exe` 在位（datas 必需） |
| exe 启动闪退 | 看 `dist\...\_internal\` 是否完整；用 cmd 手动运行 exe 看报错 |
| 微软账号挂载失败 | 用专用账号（smbshare/bio_user）凭据，PIN 无效 |
| 规则禁用报「被引用」 | 按提示先停用对应共享（以系统实际运行状态为准） |
| 配置迁移后缺东西 | 用备份的 config.json.bak 恢复并联系 Linux 侧分析 |

## 五、测试完成后

1. 回 Linux 侧告知结果（通过/问题清单 + 截图放 `服务器数据临时存放\VMware_SMB_交换区\`）
2. Linux 侧执行提交推送（版本保持 1.0.4；**是否出 Setup.exe 由你决定**，需先装 Inno Setup 6）

---

*交接人：ZCode (GLM) · 2026-12-09 · 前置验证：Windows 全树语法编译 PASS、桩测试（计划校验/规则校验/账号解析/迁移三形态/守门）全过、offscreen 冒烟 8 项 PASS*
