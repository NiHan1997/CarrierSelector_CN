# CarrierSelector 7.0.1（简体中文版）

**iPhone Apple 官方运营商配置文件管理工具**

iOS 18.0+ · macOS Apple Silicon · macOS Intel · Windows · Linux

> [!IMPORTANT]
> **原作者与源项目声明**
> - **原作者**：`yvl86`（Yuri Leontiev）及 CarrierSelector contributors
> - **源项目仓库**：https://github.com/carrierselector/CarrierSelector
> - **原版下载页（Releases）**：https://github.com/carrierselector/CarrierSelector/releases
> - **4PDA 原帖讨论**：https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834
> - **说明**：本分支（`zh-cn`）为基于上游仓库 [carrierselector/CarrierSelector](https://github.com/carrierselector/CarrierSelector) 的简体中文汉化分支，仅对界面、命令行菜单、工具脚本与文档进行了汉化，未修改 Apple 原厂签名校验与防降级安全机制，并继续遵循原项目 [ORIGINAL-LICENSE](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/ORIGINAL-LICENSE)（MIT 许可）。

CarrierSelector 是一款通过 USB 连接管理 iPhone 运营商配置文件的工具，无需越狱，也不会修改 Apple 原厂已签名文件的任何内容，即可完成运营商配置包的安装、更新、回退与恢复。

支持实体 SIM 卡与 eSIM，并可为每张 SIM 卡分别独立选择配置文件。

[前往源仓库主页](https://github.com/carrierselector/CarrierSelector) · [下载原版 CarrierSelector](https://github.com/carrierselector/CarrierSelector/releases) · [4PDA 讨论帖](https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834)

---

## 主要功能

- 安装 Apple 原厂已签名的运营商配置包。
- 针对单张或双张 SIM 卡（实体 SIM 与 eSIM）分别独立管理配置。
- 读取并显示各张 SIM 卡当前正在使用的运营商配置文件。
- 按运营商与 iPhone 硬件型号提供针对性推荐配置。
- 动态加载适配机型的运营商配置包目录。
- 直接从 Apple 官方固件按需拉取所需配置包，无需下载完整 IPSW。
- 自动校验配置包硬件兼容性与 Apple 官方签名完整性。
- 检查并更新此前已安装的绑定配置。
- 安全回退到已保存的先前配置文件。
- 标准卸载/重置绑定功能 —— `RESET`（重置绑定）。
- 支持对中断操作的残留状态进行校验与恢复。
- 管理本地配置包下载缓存。
- 内置俄罗斯与白俄罗斯主要运营商 APN 与彩信参考手册。
- 实时操作日志记录与排查导出（自动隐藏 IMSI / ICCID / UDID 等隐私编号）。

根据所选配置包、iPhone 机型及运营商网络支持情况，可能解锁或改善 **5G**、**VoLTE**、**VoWiFi（Wi-Fi 通话）**、**HD Voice**、**EVS** 及更多蜂窝网络选项。

本工具无法替代运营商本身的业务开通，也不保证所有功能在每台设备和网络下均可开启。

## 7.0.1 版本新特性

### 全新图形界面

- 全面重构主窗口布局。
- 常驻已连接设备信息面板。
- 常驻实时事件日志视图。
- 独立 SIM 卡卡片清晰展示当前配置文件状态。
- 八个功能独立的侧边栏页面（配置包、重置绑定、下载配置包、缓存管理、APN 与彩信、操作日志、设置、关于）。
- 改进的搜索、推荐/完整目录过滤与平滑滚动体验。
- 更清晰直白的操作前确认卡片。
- 支持浅色、深色以及跟随系统外观主题。
- 固定使用 11 pt 主体字号，排版清晰稳定。
- 界面自适应窗口尺寸变化。
- 自动保存用户个性化设置。

### 动态目录与按需提取

运营商配置目录根据当前 iPhone 的产品型号、主板硬件标识（Board/Hardware）、iOS 版本与构建版本（Build）动态匹配。

所需配置包可直接按需从 Apple 官方固件中提取，无需下载动辄数 GB 的完整 IPSW 刷机包。

通过本地缓存保存已校验的配置包，便于离线或重复安装使用。

### 更新与恢复机制

重构了配置更新、回退及中断恢复流程。

在写入任何更改之前，程序会依次校验设备一致状态、硬件板卡兼容性以及回退所需的恢复点数据完整性。

## 支持设备

内置与动态目录共覆盖 31 种 iPhone 硬件标识符，包含各类地区版本机型。

支持的机型系列：

- iPhone 12 系列
- iPhone 13 系列
- iPhone 14 系列
- iPhone 15 系列
- iPhone 16 系列
- iPhone 17 系列
- iPhone 18 系列
- iPhone SE（第 3 代）
- iPhone Air 与 iPhone Duo

执行写入操作的最低系统要求：**iOS 18.0**。

具体配置文件是否可用取决于已连接设备的硬件与系统匹配情况。若高版本 iOS 固件中的配置不符合当前设备与系统兼容性规则，程序不会提供安装，以防系统拒收或回退。

目录中列出某一机型，并不代表所有配置组合均已在对应真机上做过实机验证。

在 iOS Beta 测试版上使用需自行承担额外兼容性风险，不保证对未来 iOS 版本的兼容性。

## 从源码运行（当前 `zh-cn` 汉化分支）

若已克隆本仓库并准备好 Python 虚拟环境（包含 `tkinter`、`Pillow`、`pymobiledevice3`、`cryptography`）：

- 启动图形界面（GUI）：
  ```zsh
  .venv/bin/python gui_app.py
  ```
- 启动交互式命令行菜单（CLI）：
  ```zsh
  .venv/bin/python carrier_app.py
  ```

> 说明：如使用本地开发虚拟环境，界面、USB 读写与内置目录功能均可直接运行；仅“下载配置包”中直接从 Apple 在线固件（IPSW/AEA）提取的功能额外需要安装 `requirements-build.txt` 中的 `pyhpke` 与 `libfsapfs-python`。

## 原版程序下载

原作者预编译安装包可在 [Releases 页面](https://github.com/carrierselector/CarrierSelector/releases) 获取（注意：上游发布包为原版俄语界面）：

| 操作系统 | 安装包文件名 |
|---|---|
| macOS — Apple Silicon | CarrierSelector-v7.0.1-macOS-Apple-Silicon.dmg |
| macOS — Intel | CarrierSelector-v7.0.1-macOS-Intel.dmg |
| Windows x64 | CarrierSelector-v7.0.1-Windows-x64.zip |
| Linux x64 | CarrierSelector-v7.0.1-Linux-x64.zip |

安装包校验和公布在对应发布页的 `SHA256SUMS.txt` 文件中。

原版预编译分发包已内置 Python、Tcl/Tk 及全部运行依赖，无需单独配置环境。

## 安装与首次启动（预编译版）

### macOS

最低系统要求：macOS 11。

1. 下载对应 Mac 芯片架构的 DMG 镜像。
2. 打开镜像文件。
3. 将 `CarrierSelector` 拖入「应用程序」文件夹。
4. 运行应用程序。

CarrierSelector 仅使用 ad-hoc 临时签名，不带有 Apple Developer ID 证书，也未经过 Apple 公证（Notarization）。

如果首次启动被 macOS 拦截：

1. 打开「系统设置」。
2. 进入「隐私与安全性」。
3. 找到关于 CarrierSelector 的拦截提示。
4. 点击「仍要打开」并确认启动。

请务必在核对下载来源和文件哈希完整性后再允许运行。

[Apple 官方指引](https://support.apple.com/zh-cn/102445)

无需关闭 Gatekeeper 或 SIP（系统完整性保护）。

### Windows

1. 如系统尚未安装 Apple 驱动，请先安装「Apple 设备（Apple Devices）」或 iTunes。
2. 下载并完整解压 ZIP 压缩包。
3. 运行 `CarrierSelector.exe`。

如出现 Windows SmartScreen 提示，请先确认安装包来源与哈希校验无误后再继续。

### Linux

支持 x86_64 架构，要求 glibc 2.35 及以上版本。

需要系统已安装 `usbmuxd`、`libusb`、`libXft` 与 `libfontconfig` 组件。

解压后在其目录中执行：

```bash
./CarrierSelector
```

在 Windows 与 Linux 环境下，请保持解压目录的完整结构，切勿将可执行文件单独移出 `_internal` 同级目录。

## 使用指南

### 连接 iPhone

通过 USB 数据线将已解锁的 iPhone 连接到电脑。如手机屏幕弹出「信任此电脑？」，请点击「信任」并输入锁屏密码。

CarrierSelector 会自动读取设备型号、主板板卡、iOS 版本、可用 SIM 线路及当前激活的运营商配置文件。

### 安装配置包

1. 打开左侧「配置包」页面。
2. 选择目标 SIM 卡（`SIM 1` 或 `SIM 2`）。
3. 可按需在「推荐配置」与「全部配置包」之间切换筛选。
4. 为对应 SIM 卡选取合适的运营商配置包。
5. 点击「绑定所选配置包」，仔细核对并确认安装计划。
6. 等待传输完成及设备重启后，程序会自动校验安装结果。

可分别为两张 SIM 卡指定不同的配置文件。

操作过程中请勿拔出 iPhone 数据线。

根据所执行的操作类型，iPhone 可能需要重启一次或两次。

## 推荐配置说明

推荐列表结合所属运营商、iPhone 硬件板卡及当前可用兼容配置包综合生成，评估维度包括：

- 5G 与 VoLTE 支持情况。
- Wi-Fi 通话（VoWiFi）兼容性。
- HD Voice 与 EVS 高清语音支持。
- 基于 IMS 的短信与 USSD 功能。
- 是否允许在 iOS 设置中手动编辑 APN。
- 多方通话 / 电话会议可用性。
- 实际设备测试结果与社区反馈。

推荐列表不保证具体某一台设备上的全部网络特性都能正常生效。

针对 MTS 在兼容的 iPhone 机型上保留了历史配置 `Telia_dk 68.0` 与 `62.0`。这些版本已被特意排除在自动更新检查之外，以保留其特定兼容性表现。

更多关于各运营商配置的实测反馈与讨论可参考 [4PDA 讨论帖](https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834)。

## 下载运营商配置包

支持提前下载配置包到本地缓存，即使当前未连接 iPhone 也可操作：

1. 切换到「下载配置包」页面。
2. 选择目标 iPhone 机型（已连接设备时也可一键填入当前设备参数）。
3. 获取可用固件版本列表。
4. 选择对应的 iOS 版本与构建版本（Build）。
5. 点击「下载全部配置包…」。

程序会自动识别对应主板型号，直接从 Apple 原厂固件提取所需文件，校验签名与完整性后写入本地缓存目录，不下载完整 IPSW。

下载过程不会对 iPhone 产生任何改动，可随时在当前配置包处理完成后安全停止。

## 更新绑定配置

每当系统升级 iOS（包括 OTA 无线更新）后，建议检查此前安装的运营商配置包是否有适配新固件的更新版本。

请在「配置包」页面点击「更新绑定…」，CarrierSelector 将自动完成以下步骤：

1. 识别各 SIM 卡当前激活的配置包。
2. 检查当前 iOS 构建版本下是否有更新的兼容配置包。
3. 校验原厂签名与主板兼容性。
4. 评估并准备后续可供回退的旧版本包。
5. 对比新旧配置包的功能字段语义差异。
6. 生成更新计划并交由用户确认。

若无法确保更新或回退安全，程序会明确给出原因并阻止执行。

未经用户明确确认，程序不会自动修改任何配置。

## 回退与恢复

CarrierSelector 支持将配置包回退至更新前保存的先前版本。

在执行绑定更新前，程序会自动保存安全回退所需的元数据与原厂配置包副本。若前一次操作意外中断，程序会在后续步骤校验设备身份与恢复点完整性。

仅当本地存在有效的兼容恢复包且校验无误时才会执行回退。

存在未完成的恢复或挂起状态时，请勿手动删除 CarrierSelector 的用户数据目录。

## 重置绑定 — RESET

需要卸载所安装的第三方运营商配置包并恢复 iOS 系统内置配置时，请使用独立的「重置绑定」（`RESET`）页面：

1. 点击选中需要重置的 SIM 卡卡片。
2. 确认重置计划并启动。
3. 等待 iPhone 重启后，程序通过读取 iOS `CommCenter` 日志确认绑定已成功删除。

`RESET` 仅用于按标准流程解除 CarrierSelector 管理的运营商配置包绑定，不支持清除通过 CarrierSIM 等其他工具建立的绑定。

重置运营商配置绑定**不会**抹除 iPhone 数据，也不是恢复出厂设置。

## 缓存管理

「缓存管理」页面用于管理已下载到本地磁盘的配置包套件（按机型、主板与 iOS 构建版本分类展示）：

- 支持刷新与查看本地索引及磁盘完整性。
- 支持删除选中的单个缓存套件或清空全部配置包缓存。
- 删除或清空本地缓存**不会**影响已在 iPhone 上生效的配置文件，也不会删除基线（Baseline）与恢复点数据。

## APN 与彩信

内置俄罗斯与白俄罗斯主要运营商的蜂窝数据与彩信（MMS）设置参数参考表。

iPhone 的「蜂窝数据网络」中是否显示可手动编辑的 APN 输入框，取决于当前已激活的运营商配置包策略。

## 安全性声明

CarrierSelector 仅分发和使用 Apple 原厂数字签名的运营商配置文件，不对其进行篡改。

每次写入操作前都会校验配置包兼容性、文件完整性、已连接设备标识与所选 SIM 卡状态；重启后会再次回读验证，只有明确确认成功后才会解除防降级挂起保护。

**CarrierSelector 属于实验性工具。** 更换运营商配置文件可能影响移动数据、语音通话、VoLTE、Wi-Fi 通话、短信、USSD 及其他蜂窝网络功能。

一切操作由用户自行评估风险并承担后果。

## 分发包完整性校验

将下载文件计算得到的 SHA-256 校验和与发布页的 `SHA256SUMS.txt` 进行比对：

- **macOS：** `shasum -a 256 <文件名>`
- **Linux：** `sha256sum <文件名>`
- **Windows PowerShell：** `Get-FileHash <文件名> -Algorithm SHA256`

## 测试与质量保障（上游 7.0.1 发布基准）

上游 7.0.1 原版在四大桌面平台上均通过了自动化功能验收与完整压力测试：

| 平台 | 构建与验收 | 压力测试 |
|---|---|---|
| macOS Apple Silicon | PASS | PASS |
| macOS Intel | PASS | PASS |
| Windows x64 | PASS | PASS |
| Linux x64 | PASS | PASS |

覆盖核心引擎、图形界面、安全策略、虚拟 iPhone 端到端操作、更新、回退、恢复、响应速度与稳定性测试；详情参见上游 [CI 技术文档](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/.github/CI.md)。

自动化测试不能完全替代真机实测，也无法保证所有硬件环境下的性能完全一致。

## 相关文档与开发

- [构建说明（英文/俄文原文）](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/README-BUILD.md)
- [测试与发布基础设施说明](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/.github/CI.md)
- [4PDA 讨论帖](https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834)

## 开源许可与第三方声明

[ORIGINAL-LICENSE](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/ORIGINAL-LICENSE) · [ORIGINAL-THIRD_PARTY_NOTICES.md](https://github.com/carrierselector/CarrierSelector/blob/v7.0.1/ORIGINAL-THIRD_PARTY_NOTICES.md)

---

**CarrierSelector 7.0.1**

Apple 原厂签名配置 · 双卡独立管理 · 跨平台支持
