简体中文 | [English](https://github.com/carrierselector/CarrierSelector/blob/v7.1.1/README.md) | [Русский](README.ru.md)

# CarrierSelector 7.1.1（简体中文版）

[![CarrierSelector Avalonia CI](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml/badge.svg)](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml)

> [!IMPORTANT]
> **原作者与源项目声明**
> - **原作者**：`yvl86`（Yuri Leontiev）及 CarrierSelector contributors
> - **源项目仓库**：https://github.com/carrierselector/CarrierSelector
> - **原版下载页（Releases）**：https://github.com/carrierselector/CarrierSelector/releases
> - **4PDA 原帖讨论**：https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834
> - **说明**：本分支（`zh-cn`）为基于上游仓库 [carrierselector/CarrierSelector](https://github.com/carrierselector/CarrierSelector) `v7.1.1` 的简体中文汉化分支，在 `v7.1.1` 原生 JSON / Bridge / Avalonia i18n 架构中新增了完整的 `zh`（简体中文）语言包与界面语言切换支持，**完全保留冻结核心 `engine/core/` 未作改动**，所有 Apple 原厂签名校验、兼容检查与防降级安全机制均保持原样，继续遵循原项目 [engine/core/ORIGINAL-LICENSE](engine/core/ORIGINAL-LICENSE)（MIT 许可）。

跨平台桌面工具，通过 USB 为 iPhone 安装、更新与恢复 **Apple 原厂签名运营商配置文件** —— **无需越狱**，也不会修改任何 Apple 原厂已签名文件。

基于 **Avalonia UI / .NET 10** 与经过完整性校验的 Python 核心引擎构建，支持 **iOS 18.0+**，兼容实体 SIM 卡与 eSIM，并可为每条线路独立选择配置包。

- [Releases 与原版下载](https://github.com/carrierselector/CarrierSelector/releases)
- [发行说明（英文）](release-notes/v7.1.1.en.md)
- [CI 工作流](.github/workflows/avalonia-ci.yml)

> **实验性软件提示：** 修改运营商配置文件可能会影响蜂窝数据、语音通话、短信、USSD、VoLTE、VoWiFi 与 5G 行为。可用功能取决于您的运营商套餐、iPhone 型号与 iOS 构建号。所有设备写入操作均需自行承担风险，并必须经过明确确认。

## 下载（原版 7.1.1）

| 平台 / 安装包 | 文件名 | 大小（字节） | SHA-256 |
| --- | --- | ---: | --- |
| macOS Apple Silicon (DMG) | `CarrierSelector-7.1.1-macOS-Apple-Silicon.dmg` | `82315169` | `e39421fb258382ba4a106eb3a07d09b930a523377474c01da8399c0fdf7b2c6e` |
| macOS Intel (DMG) | `CarrierSelector-7.1.1-macOS-Intel.dmg` | `88619428` | `da16456d32dd9aa20d0e05277e522949e47d4ecf28608c6c136148435173f20c` |
| Windows x64 (ZIP) | `CarrierSelector-7.1.1-Windows-x64.zip` | `109341716` | `c0d478293a605559860367c0dd2ac514d1e4bfdd55f00787fd9996286df5fc94` |
| Windows ARM64 (ZIP) | `CarrierSelector-7.1.1-Windows-arm64.zip` | `105208379` | `b160fee9d8907be08c7aeab4d422588a802102367cb4c59ed0014a2834800a8f` |
| Linux x64 (ZIP) | `CarrierSelector-7.1.1-Linux-x64.zip` | `132365235` | `6dce545a5c97e22083742ddeeace6a3d683f335bbc6ed4665bebec161555ecfc` |
| Linux ARM64 (ZIP) | `CarrierSelector-7.1.1-Linux-arm64.zip` | `112415052` | `21e8747063bf2d3c89e94cf77573f794106519882577451183b87bb71615a7c6` |
| 完整源码归档 | `CarrierSelector-7.1.1-source.zip` | 见 `SHA256SUMS.txt` | 见 `SHA256SUMS.txt` / GitHub Release 说明 |
| 校验文件 | `SHA256SUMS.txt` | — | 使用 SHA-256 校验下载包完整性 |

运行前请先校验 SHA-256：

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt

# Linux
sha256sum -c SHA256SUMS.txt

# Windows (PowerShell)
Get-FileHash .\CarrierSelector-7.1.1-Windows-x64.zip -Algorithm SHA256
```

## 核心特性与安全默认值

### 相比 `v7.0.1` 的主要变化

- **统一 Avalonia UI（.NET 10），覆盖 6 个发布目标：** 在 macOS Apple Silicon、macOS Intel、Windows x64、Linux x64 基础上，新增原生 **Windows ARM64** 与 **Linux ARM64** 构建以及确定性 `source.zip`。
- **原生多语言架构（`en` / `ru` / 本分支新增 `zh`）：** 共 **762** 个严格对齐的本地化键，占位符完全一致，支持系统语言自动检测、手动持久化切换（顶部状态栏 `EN` / `RU` / `中文` 切换器、`--lang <en|ru|zh|auto>` 或 `CARRIERSELECTOR_LANG`），以及无刷新实时切换（保持当前标签页、已选 SIM、安装方案与操作日志滚动位置）。
- **中性目录与区域隔离：** 俄语区专属运营商推荐与 APN/MMS 指南隔离在 `ru` 语言下。在 `en` 与 `zh` 语言下，目录仅展示中性技术元数据（包名、版本、主板/机型/iOS 兼容性、缓存/来源标记），并隐藏区域专属 APN/MMS 页面内容。
- **支持 Apple OTA ZIP（`carrier_cdn/ota.py`）：** 在 IPSW 固件包之外新增按需 HTTPS Range 下载与提取，按机型、硬件主板与 iOS 构建号缓存已校验配置包。
- **更直观的重启后进度与更严格的匹配（`wait_for_plan` / `execute_plan`）：**
  - 将原本静默的 `VERIFY_TIMEOUT = 240` 轮询调整为 `VERIFY_TIMEOUT = 90`，并周期性汇报剩余时间、各 SIM 当前观测到的配置以及预期目标。
  - 默认启用精确版本匹配（`exact=True`），避免同一运营商的其他旧版本被误判为目标版本已就绪。
  - 若超时后 iPhone 返回了不同配置，将明确提示可能发生拒绝或回滚诊断信息（并保留 `pending` 标记）。
- **Windows AMDS 助手：** 启动时只读探测 `Apple Mobile Device Service`，提供按需打开的辅助对话框下载 Apple 官方安装包或选择本地 `.exe`/`.msi`，验证 Apple 签名并仅安装 AMDS 而无需安装完整版 iTunes；不会自动弹出 UAC、下载或弹窗。
- **目录与日志体验改进：** 对齐筛选按钮（宽屏 4x1、窄屏 2x2），下载配置包后立即刷新目录而无需重读设备，清晰的 iOS/构建号/主板来源标记，改进事件日志自动跟随，支持 JSONL 已保存日志本地化（`translate_log_json`），按请求去重警告，显示层使用本地时间重试时间戳，并移除旧版控制台编号引用。
- **跨平台数据目录统一：** macOS、Windows、Linux 统一使用 `CarrierSelector` 数据目录；修复路径含空格时无法打开缓存与日志文件夹的问题。
- **Windows ARM64 打包修复：** 移除 Windows ARM64 Python 运行时中误打包的 x64 `vcruntime140_1.dll`。

### 安全默认值（强制保护）

- **默认关闭专家模式（`expert_mode`）：** 无论是全新配置还是从损坏的 `gui-settings.json` 恢复时，专家模式均保持关闭；手动开启后才会额外显示内置/缓存变体并附带明确警告。
- **以下核心安全保护在标准与专家模式下均强制开启：**
  - 对下载与缓存的配置包执行 Apple P-384 签名验证。
  - 型号、硬件主板与 iOS 构建号兼容性校验。
  - 每次写入前执行缓存完整性验证与设备身份校验。
  - 支持在无需预先存在 `baseline` 的情况下执行全新状态绑定更新（`更新绑定…`），同时保留 `baseline`/`RESET` 保护、标准回滚、跨进程 `device.lock` 与未决尝试（`RETRY`）锁定。
  - 每次写入操作前均需明确确认对话框确认；`autopair=False` 防止自动配对设备。

相比 `v7.0.1` 的完整变更说明请参阅 [release-notes/v7.1.1.en.md](release-notes/v7.1.1.en.md)。

## 首次启动与已知说明

- **macOS（12.0+）：** DMG 中的 `.app` 使用 **ad-hoc 临时签名**，无 Developer ID 或 Apple 公证。首次启动时 Gatekeeper 可能提示，请右键 → **打开** 或在 **系统设置 → 隐私与安全性 → 仍要打开** 中放行，切勿全局关闭 Gatekeeper 或 SIP。Intel 版本在 Apple Silicon 上通过 Rosetta 2 验证，未在原生 Intel 硬件上测试。
- **Windows（x64 / ARM64）：** 安装包不含 Authenticode 签名。请保持 `engine/` 目录与 `CarrierSelector.Avalonia.exe` 位于同一级目录。通过 USB 访问 iPhone 需要 **Apple Mobile Device Service**（可安装 Apple 设备、iTunes，或使用内置按需 AMDS 助手安装）。
- **Linux（x64 / ARM64）：** 需要 X11 或 Wayland、ICU（`libicu`）、`fontconfig` 与图形库；通过 USB 访问 iPhone 需要 `usbmuxd` 和 `libusb`。请保持 `engine/` 与 `CarrierSelector.Avalonia` 同级。
- **真机验证说明：** 自动化 CI 不连接物理 iPhone，真机安装、`RESET` 与回滚操作仍需用户在真机上自行核验。

### 用户数据与核心状态目录

| 操作系统 | 应用数据（设置、缓存、日志） | 核心设备状态（`bindings`、`baselines`、`recovery`、`device.lock`） |
| --- | --- | --- |
| macOS | `~/Library/Application Support/CarrierSelector/` | `~/Library/Application Support/CarrierSelector/` |
| Linux | `$XDG_DATA_HOME/CarrierSelector/`（默认 `~/.local/share/CarrierSelector/`） | `$XDG_STATE_HOME/CarrierSelector/`（默认 `~/.local/state/CarrierSelector/`） |
| Windows | `%LOCALAPPDATA%\CarrierSelector\` | `%LOCALAPPDATA%\CarrierSelector\` |

请勿同时使用两个 CarrierSelector 界面并发对同一台 iPhone 执行写入操作。

## 仓库目录结构

- `ui/CarrierSelector.Avalonia/` —— C# / .NET 10 / Avalonia 12.2.1 桌面端壳程序（`osx-arm64`、`osx-x64`、`linux-x64`、`linux-arm64`、`win-x64`、`win-arm64`）。
- `engine/bridge/` —— JSON stdio 适配器（`adapter.py`）、本地化引擎（`i18n.py`）与运行时本地化数据（`ru_recommendations.py`）。
- `engine/locales/{en,ru,zh}.json` —— 供 C# 与 Python 共用的界面与适配器语言字典。
- `engine/core/` —— 冻结的 CarrierSelector 7.1.1 核心（`CarrierSelector-7.1.1-SHA256.txt`、`CarrierSelector-7.1.1-PROVENANCE.json`，共 397 个已校验输入文件，本分支未作修改）。
- `engine/requirements-avalonia-*.lock` —— 全部 6 个目标平台的固定 Python wheel 清单。
- `scripts/` —— 打包、运行时准备、第三方声明生成、确定性源码归档与 VM CI 辅助脚本（`build-app.sh`、`build-app.py`、`make-source-archive.py`、`run-vm-ci.sh`）。
- `tests/` —— 适配器、本地化矩阵、桥接与重启/降级回归测试。
- `release-notes/` —— 上游双语发行说明（[v7.1.1.en.md](release-notes/v7.1.1.en.md)、[v7.1.1.md](release-notes/v7.1.1.md)）。
- `docs/` —— 许可文本、[THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)、[LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md) 以及各平台用户说明 `docs/user/README-*.txt`。
- `.github/workflows/avalonia-ci.yml` —— 跨平台 GitHub Actions CI 矩阵。

## 构建与测试

### 打包构建

```bash
scripts/build-app.sh osx-arm64   # macOS Apple Silicon DMG
scripts/build-app.sh osx-x64     # macOS Intel DMG
scripts/build-app.sh linux-x64   # Linux x64 ZIP
scripts/build-app.sh linux-arm64 # Linux ARM64 ZIP
scripts/build-app.sh win-x64     # Windows x64 ZIP
scripts/build-app.sh win-arm64   # Windows ARM64 ZIP
```

仅使用 .NET 10 SDK 构建桌面端界面：

```bash
dotnet build ui/CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj -c Release -nologo
```

### 本地检查与测试

```bash
# 校验冻结核心完整性与来源清单（397 个输入文件）
python3 engine/core/.github/scripts/verify_tree.py

# 核心测试发现检查
(cd engine/core && python3 -m tools.check_test_discovery tests)

# 语言包结构、占位符一致性与非俄语纯洁度检查
python3 -c 'import sys; sys.path.insert(0, "engine/bridge"); import i18n; errs = i18n.validate_locales(); assert errs == [], errs; print("locales OK")'

# Bridge / 适配器 / 本地化 / 重启与降级回归测试
python3 -m unittest \
  tests/test_adapter.py \
  tests/test_log_i18n_matrix.py \
  tests/test_reboot_and_downgrade_regressions.py \
  tests/test_v56_with_ru_data.py -q
```

无头虚拟测试台验证：

```bash
./CarrierSelector.Avalonia --self-test --lang en
./CarrierSelector.Avalonia --self-test --lang ru
./CarrierSelector.Avalonia --self-test --lang zh
./CarrierSelector.Avalonia --self-test --test-scenario ota22h352 --lang en
```

自动化 CI 通过 [.github/workflows/avalonia-ci.yml](.github/workflows/avalonia-ci.yml) 在 `ubuntu-22.04`、`macos-15` 与 `windows-2022`（Python 3.13/3.14 与 .NET 10）上运行。本地 VM CI 辅助脚本：[scripts/run-vm-ci.sh](scripts/run-vm-ci.sh)。

## 许可证与第三方声明

- 原核心项目许可证：[engine/core/ORIGINAL-LICENSE](engine/core/ORIGINAL-LICENSE)（MIT License）
- 第三方组件声明：[docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md) 与 [engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md](engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md)
- Windows ARM64 `lzfse` 构建说明：[docs/LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md)
- 内置 Python 依赖包含 GPL-3.0-or-later 与 LGPL-3.0-or-later 组件；完整对应源码、锁文件与许可文本随 `CarrierSelector-7.1.1-source.zip` 一并提供。
