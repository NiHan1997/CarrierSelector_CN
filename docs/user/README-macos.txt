CarrierSelector 7.1.1 — macOS (Apple Silicon / Intel)
=====================================================

启动
----
打开 DMG 并将 CarrierSelector.app 拖入 /Applications（或直接从已挂载镜像
启动）。要求 macOS 12.0 或更新版本。
若在本仓库中从源码运行，可直接双击仓库根目录的 一键运行(Mac).command。

首次启动
--------
本构建采用 ad-hoc 临时签名（不含 Developer ID 与 Apple 公证）。Gatekeeper
可能会要求确认：请通过右键菜单选择“打开”，或前往“系统设置 → 隐私与安全性 →
仍要打开”放行。切勿全局关闭 Gatekeeper 或 SIP。

语言
----
界面支持简体中文、English 与 Русский：可通过右上角的 中文/EN/RU 切换器，
或使用 --lang <zh|en|ru|auto> 与环境变量 CARRIERSELECTOR_LANG 进行设置。
若未保存手动选择，程序将从 AppleLanguages 自动读取系统语言。语言字典位于
engine/locales。
俄罗斯运营商推荐（★、说明文本及“推荐”筛选器）属于俄语本地化内容，仅在俄语
界面下显示；在简体中文与 English 界面下，目录不显示分国家/地区的推荐与警告。
日志会按当前所选语言输出，切换语言时当前会话的日志条目会即时重建。

数据与日志
----------
用户数据、设置、缓存与日志位于 ~/Library/Application Support/CarrierSelector。
设备状态、bindings、baselines、recovery、receipts 与 device.lock 同样位于
~/Library/Application Support/CarrierSelector，并与 7.0.1 兼容；请勿同时从
7.1.1 与 7.0.1 对同一台 iPhone 执行写入操作。

许可证与完整性校验
------------------
应用包内（Contents/Resources）包含 ORIGINAL-LICENSE、THIRD_PARTY_NOTICES.txt
以及本 README.txt。校验和位于 DMG 旁的 SHA256SUMS.txt 中；校验命令：
shasum -a 256 -c SHA256SUMS.txt。

已知限制
--------
Apple Silicon 构建已在原生环境验证；Intel 构建已在 Apple Silicon 的
Rosetta 2 下验证（未在原生 Intel Mac 上测试）。7.1.1 尚未在物理 iPhone 真机上
完成配置文件写入测试。执行写入前，程序会校验 Apple 签名、配置文件与型号/主板的
兼容性以及设备身份。专家模式默认关闭。
