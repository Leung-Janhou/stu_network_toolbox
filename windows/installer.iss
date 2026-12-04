; -*- coding: utf-8 -*-
; ===========================================================================
;  汕头大学网络工具箱 - Inno Setup 安装包脚本
;  作者 Author: Leung Janhou (Liang Renhao 梁仁豪)  |  Copyright (c) 2026
; ===========================================================================
;  使用方法:
;    1. 先用 PyInstaller 生成 dist/汕头大学网络工具箱/ 目录:
;         py -m PyInstaller build.spec --noconfirm
;    2. 再用 ISCC 编译本脚本生成安装包:
;         "D:\Inno Setup 6\ISCC.exe" installer.iss
;
;  产物:
;    Output/汕头大学网络工具箱-Setup-1.0.3.exe
; ===========================================================================

#define MyAppName "汕头大学网络工具箱"
#define MyAppVersion "1.0.3"
#define MyAppPublisher "Leung Janhou (Liang Renhao 梁仁豪)"
#define MyAppExeName "汕头大学网络工具箱.exe"

[Setup]
; 应用基本信息
AppId={{B7E2A1F3-8C5D-4A2E-9F1B-3D6E8A7C9B11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=Copyright (C) 2026 Leung Janhou (Liang Renhao 梁仁豪)
VersionInfoVersion=1.0.3.0
VersionInfoProductVersion=1.0.3.0

; 默认安装目录（用户要求：默认 D 盘）
DefaultDirName=D:\{#MyAppName}
DefaultGroupName={#MyAppName}

; 卸载相关
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}

; 允许在 64 位 Windows 上安装（不强制 64 位）
ArchitecturesAllowed=x86 x64
ArchitecturesInstallIn64BitMode=x64

; 压缩（LZMA2 Ultra 级别，体积最小）
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes

; 安装包文件名（输出到 Output/ 子目录）
OutputDir=Output
OutputBaseFilename=汕头大学网络工具箱-Setup-{#MyAppVersion}

; 向导风格
WizardStyle=modern
UsePreviousAppDir=yes
UsePreviousTasks=yes

; 图标文件（安装包 Setup.exe 图标 + 快捷方式图标）
; 注意：SetupIconFile 接受 .ico 格式；WizardSmallImageFile 必须是 .bmp 格式，
; 此处不指定 WizardSmallImageFile，使用 Inno Setup 内置默认向导小图标。
SetupIconFile=icon.ico

; 权限：普通用户即可安装到 D 盘（不需要管理员）
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; 卸载时关闭程序
CloseApplications=force
RestartApplications=yes

; 语言：简体中文（默认）+ 英文（备用）
ShowLanguageDialog=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"; InfoBeforeFile: "info_before.txt"; InfoAfterFile: "info_after.txt"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; 任务：创建桌面快捷方式（默认勾选）
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
; 任务：安装完成后立即启动程序（默认不勾选，避免占用）
Name: "runapp"; Description: "安装完成后立即启动 {#MyAppName}"; GroupDescription: "其他任务:"

[Files]
; 打包 PyInstaller 生成目录的所有文件（保留子目录结构）
Source: "dist\汕头大学网络工具箱\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; 额外复制 icon.ico 到安装根目录（供快捷方式引用，PyInstaller 会把它放到 _internal/ 下，快捷方式需要根目录路径）
Source: "icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; 开始菜单快捷方式（指定图标）
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"; Comment: "启动 {#MyAppName}"
; 开始菜单卸载快捷方式
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"; Comment: "卸载 {#MyAppName}"
; 桌面快捷方式（指定图标，仅在用户勾选 desktopicon 任务时创建）
; 使用 {autodesktop}：管理员安装时=公共桌面（所有用户可见），普通权限安装时=当前用户桌面。
; 不能用 {commondesktop}：PrivilegesRequired=lowest 时无管理员权限，写公共桌面会失败
; （IPersistFile::Save 错误 0x80070005 拒绝访问）。
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon; Comment: "启动 {#MyAppName}"

[Run]
; 安装完成后立即启动（仅在用户勾选 runapp 任务时）
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent; Tasks: runapp

[UninstallRun]
; 卸载前先关闭程序（避免文件被占用导致卸载失败）
Filename: "{cmd}"; Parameters: "/C taskkill /IM ""{#MyAppExeName}"" /F /T"; Flags: runhidden; RunOnceId: "KillAppBeforeUninstall"

[UninstallDelete]
; 卸载时清理程序生成的文件（保留用户配置）
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\cache"
Type: files; Name: "{app}\*.log"

[Code]
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  // 安装前关闭正在运行的程序（静默）
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM "{#MyAppExeName}" /F /T', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;
