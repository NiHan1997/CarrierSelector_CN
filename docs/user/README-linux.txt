CarrierSelector 7.1.1 — Linux (x64 / ARM64)
============================================

启动
----
完整解压 ZIP 压缩包后，会得到 CarrierSelector 文件夹。请在该目录内运行
./CarrierSelector.Avalonia。可执行文件同级的 engine/ 目录切勿删除、重命名
或单独移动，否则程序将无法启动。

系统要求
--------
需要 X11 或 Wayland、ICU 库（libicu）、fontconfig 以及图形库
（OpenGL/X11/Wayland）。通过 USB 连接 iPhone 需要正在运行的 usbmuxd 服务
与 libusb。已在 Debian 13 ARM64 上验证；x64 版本已在 qemu-x86_64 下测试
（未在原生 x64 GUI 环境下测试）。无需管理员权限。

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
本程序不会安装到系统目录。用户数据、缓存与日志位于
$XDG_DATA_HOME/CarrierSelector（默认为 ~/.local/share/CarrierSelector）。
设备状态、bindings、baselines、recovery、receipts 与 device.lock 位于
$XDG_STATE_HOME/CarrierSelector（默认为 ~/.local/state/CarrierSelector），
并与 CarrierSelector 7.0.1 兼容。请勿同时从 7.1.1 与 7.0.1 对同一台 iPhone
执行写入操作。

许可证与完整性校验
------------------
压缩包根目录包含 ORIGINAL-LICENSE 与 THIRD_PARTY_NOTICES.txt，载有完整
许可证文本。校验和位于压缩包旁的 SHA256SUMS.txt 中；校验命令：
sha256sum -c SHA256SUMS.txt。

已知限制
--------
该构建未进行数字签名。7.1.1 尚未在物理 iPhone 真机上完成配置文件写入测试，
安装与重置需由用户在自己的设备上核验。执行写入前，程序会校验 Apple 签名、
配置文件与型号/主板的兼容性以及设备身份。专家模式默认关闭。
