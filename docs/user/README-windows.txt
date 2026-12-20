CarrierSelector 7.1.1 — Windows (x64 / ARM64)
=============================================

启动
----
完整解压 ZIP 压缩包后，会得到 CarrierSelector 文件夹。请运行其中的
CarrierSelector.Avalonia.exe。与 .exe 同级的 engine/ 目录切勿删除、重命名
或单独移动，否则程序将无法启动。

系统要求
--------
需要 Windows 10/11 以及用于通过 USB 连接 iPhone 的 Apple Mobile Device 驱动
（可通过安装 Apple 设备或 iTunes 获得）。无需管理员权限；本程序不会自动安装
驱动。如果缺失或停止运行 Apple Mobile Device Service，“设备”卡片中会出现
“AMDS 帮助”按钮：打开对话框后，可从 Apple 官方网站下载 iTunes64Setup.exe，
校验 Authenticode 签名及发布者 Apple Inc.，解压并仅通过 msiexec 安装
AppleMobileDeviceSupport64.msi（仅在明确点击时弹出 UAC 提示）；也可手动选择
从 Apple 官方网站下载的本地 .exe/.msi 文件（不使用 Microsoft Store 或 winget）。
构建中不包含 Apple 二进制文件，也不会调用 pnputil。x64 与 ARM64 构建已完成静态
校验（PE、导入表与运行时）；当前构建环境未执行 Windows 原生启动、UAC、
WinVerifyTrust 与 AMDS 安装测试。

语言
----
界面支持简体中文、English 与 Русский：可通过右上角的 中文/EN/RU 切换器，
或使用 --lang <zh|en|ru|auto> 与环境变量 CARRIERSELECTOR_LANG 进行设置。
若未保存手动选择，程序将自动检测操作系统语言。语言字典位于 engine/locales。
俄罗斯运营商推荐（★、说明文本及“推荐”筛选器）属于俄语本地化内容，仅在俄语
界面下显示；在简体中文与 English 界面下，目录不显示分国家/地区的推荐与警告。
日志会按当前所选语言输出，切换语言时当前会话的日志条目会即时重建。

数据与日志
----------
本程序不会安装到系统目录。用户数据、缓存、日志与设备状态均位于
%LOCALAPPDATA%\CarrierSelector。共享状态目录与 CarrierSelector 7.0.1 兼容；
请勿同时从 7.1.1 与 7.0.1 对同一台 iPhone 执行写入操作。

许可证与完整性校验
------------------
压缩包根目录包含 ORIGINAL-LICENSE 与 THIRD_PARTY_NOTICES.txt，载有完整
许可证文本。校验和位于压缩包旁的 SHA256SUMS.txt 中；在 Windows 下可使用：
certutil -hashfile <文件> SHA256。

已知限制
--------
不含 Authenticode 签名与公证。7.1.1 尚未在物理 iPhone 真机上完成配置文件写入
测试。执行写入前，程序会校验 Apple 签名、配置文件与型号/主板的兼容性以及设备
身份。专家模式默认关闭。
