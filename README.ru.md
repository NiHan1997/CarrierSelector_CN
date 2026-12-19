[English](README.md) | Русский

# CarrierSelector 7.1.1

[![CarrierSelector Avalonia CI](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml/badge.svg)](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml)

Кроссплатформенная программа для установки, обновления и восстановления **оригинальных подписанных операторских профилей Apple** на iPhone через USB — **без джейлбрейка** и без изменения подписанных файлов Apple.

Построена на **Avalonia UI / .NET 10** и проверенном Python-ядре для **iOS 18.0+**, поддерживает физические SIM-карты и eSIM с индивидуальным выбором профиля для каждой линии.

- [Релизы и загрузки](https://github.com/carrierselector/CarrierSelector/releases)
- [Описание релиза (Русский)](release-notes/v7.1.1.md)
- [Workflow CI](.github/workflows/avalonia-ci.yml)
- [Обсуждение на 4PDA](https://4pda.to/forum/index.php?showtopic=1055886&view=findpost&p=145976834)

> **Экспериментальный инструмент:** изменение операторских профилей может влиять на мобильный интернет, звонки, SMS, USSD, VoLTE, VoWiFi и 5G. Доступность функций зависит от тарифа оператора, модели iPhone и сборки iOS. Все операции выполняются пользователем на свой страх и риск и требуют явного подтверждения.

## Загрузки (7.1.1)

| Платформа / пакет | Файл | Размер (Б) | SHA-256 |
| --- | --- | ---: | --- |
| macOS Apple Silicon (DMG) | `CarrierSelector-7.1.1-macOS-Apple-Silicon.dmg` | `82310892` | `c6b15a0ce1bf657211d1915e251735c74a45c1733d59c8279942020361cee574` |
| macOS Intel (DMG) | `CarrierSelector-7.1.1-macOS-Intel.dmg` | `88637188` | `222def265ba916ca8b62c6fc18b33182504de8a0637e75a9bb7de00a641f9408` |
| Windows x64 (ZIP) | `CarrierSelector-7.1.1-Windows-x64.zip` | `109361674` | `e14632fea6e3e731e45154aad6a3193cb122b0b2c6a11fff1b0778fda400954c` |
| Windows ARM64 (ZIP) | `CarrierSelector-7.1.1-Windows-arm64.zip` | `105228344` | `6d0ecfeeb54add1db60a47b2494b96aab6378130705665db2b2766d461b45311` |
| Linux x64 (ZIP) | `CarrierSelector-7.1.1-Linux-x64.zip` | `132375967` | `0aa037d34d647e9b048b9d6278e2428941e9622b05fb3d6f0512b95e81448697` |
| Linux ARM64 (ZIP) | `CarrierSelector-7.1.1-Linux-arm64.zip` | `112425791` | `acf6184b2ab9bfd920f28ace9aa882eb4223a189ad0fd472d234667d13d96a1d` |
| Полный архив исходников | `CarrierSelector-7.1.1-source.zip` | см. `SHA256SUMS.txt` | см. `SHA256SUMS.txt` / описание релиза GitHub |
| Контрольные суммы | `SHA256SUMS.txt` | — | Проверка целостности загруженных пакетов по SHA-256 |

Проверка контрольных сумм перед запуском:

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt

# Linux
sha256sum -c SHA256SUMS.txt

# Windows (PowerShell)
Get-FileHash .\CarrierSelector-7.1.1-Windows-x64.zip -Algorithm SHA256
```

## Основные возможности и безопасность по умолчанию

### Что изменилось по сравнению с `v7.0.1`

- **Единый интерфейс Avalonia UI (.NET 10) для 6 целей сборки:** добавлены нативные сборки **Windows ARM64** и **Linux ARM64** в дополнение к macOS Apple Silicon, macOS Intel, Windows x64 и Linux x64, а также детерминированный `source.zip`.
- **Два языка интерфейса (`en` и `ru`):** 760 парных ключей с точным паритетом плейсхолдеров, автоопределением языка ОС, сохранением ручного выбора (переключатель `EN` / `RU` в верхней панели, `--lang <en|ru|auto>` или `CARRIERSELECTOR_LANG`) и переключением языка на лету без сброса вкладки, выбранной SIM, плана установки и прокрутки журнала событий.
- **Строгое разделение региональных данных:** рекомендации для российских операторов, предупреждения и справка **APN и MMS** доступны только в русской локализации (`ru`). В английской локали (`en`) отображаются только нейтральные технические данные пакетов, а раздел APN и MMS скрыт.
- **Поддержка полных OTA-архивов Apple (`carrier_cdn/ota.py`):** выборочная загрузка и извлечение через HTTPS Range наряду с IPSW, с кешированием проверенных пакетов по модели, аппаратной плате и сборке iOS.
- **Информативный прогресс после перезагрузки и строгая проверка версии (`wait_for_plan` / `execute_plan`):**
  - Вместо тихого ожидания `VERIFY_TIMEOUT = 240` используется `VERIFY_TIMEOUT = 90` с периодическим выводом оставшегося времени, видимых профилей на каждой SIM и ожидаемых целей.
  - По умолчанию используется точное совпадение версии (`exact=True`), чтобы оставшаяся старая версия того же оператора не засчитывалась как успех установки целевой версии.
  - При истечении таймаута, если iPhone отвечал с другими профилями, выводится диагностика вероятного отклонения или отката версии (попытка остаётся `pending`).
- **Помощник Apple Mobile Device Support (Windows):** проверка службы `Apple Mobile Device Service` только на чтение при запуске; отдельное окно запускается вручную, скачивает официальный установщик Apple или принимает локальный `.exe`/`.msi`, проверяет подписи Apple и не требует установки полного iTunes. Никаких автоматических запросов UAC, загрузок или модальных окон.
- **Улучшенный каталог и журнал:** выровненная сетка фильтров (4×1 на широком экране, 2×2 на узком), мгновенное обновление каталога после загрузки профилей без повторного чтения устройства, наглядные метки источника iOS/сборки/платы, улучшенное автоследование журнала событий, перевод структурированных JSONL-записей сохранённого журнала (`translate_log_json`), дедупликация парных предупреждений в рамках запроса, отображение отметок времени retry в локальном времени и удаление устаревших консольных ссылок.
- **Единый каталог пользовательских данных:** `CarrierSelector` на macOS, Windows и Linux; исправлено открытие папок кеша и журналов с пробелами в пути.
- **Исправление сборки Windows ARM64:** из ARM64 Python runtime удалена ошибочная x64-библиотека `vcruntime140_1.dll`.

### Защита по умолчанию (обязательные проверки)

- **Экспертный режим (`expert_mode`) выключен по умолчанию**, как на чистом профиле, так и при восстановлении после повреждённого файла настроек (`gui-settings.json`). Ручное включение открывает дополнительные проверенные встроенные и кешированные варианты с явными предупреждениями.
- **Базовые проверки обязательны и в обычном, и в экспертном режиме:**
  - Проверка криптографических подписей Apple P-384 для загруженных и кешированных пакетов.
  - Проверка совместимости с моделью, аппаратной платой и сборкой iOS.
  - Проверка целостности кеша и идентичности устройства перед каждой записью.
  - Обновление привязок на чистом состоянии (`Обновить привязки…`) без заранее сохранённого `baseline`, защита `baseline`/`RESET`, штатный откат, межпроцессная блокировка `device.lock` и блокировка неразрешённых попыток (`RETRY`).
  - Явное подтверждение каждой операции записи; `autopair=False` исключает автоматическое сопряжение устройства.

Полный список отличий от `v7.0.1` доступен в [release-notes/v7.1.1.md](release-notes/v7.1.1.md).

## Первый запуск и известные особенности

- **macOS (12.0+):** пакеты `.app` внутри DMG подписаны **ad-hoc** (без Developer ID и нотаризации Apple). При первом запуске Gatekeeper может потребовать открыть приложение через контекстное меню «Открыть» или «Системные настройки → Конфиденциальность и безопасность → Всё равно открыть». Не отключайте Gatekeeper и SIP глобально. Сборка Intel проверялась под Rosetta 2 на Apple Silicon (нативный Intel Mac не проверялся).
- **Windows (x64 / ARM64):** подпись Authenticode отсутствует. Каталог `engine/` должен оставаться рядом с `CarrierSelector.Avalonia.exe`. Для USB-доступа к iPhone нужна служба **Apple Mobile Device Service** (из Apple Devices, iTunes или через помощник AMDS в приложении).
- **Linux (x64 / ARM64):** требуются X11 или Wayland, ICU (`libicu`), `fontconfig` и графические библиотеки; для USB-доступа к iPhone нужны `usbmuxd` и `libusb`. Каталог `engine/` должен оставаться рядом с `CarrierSelector.Avalonia`.
- **Проверка на физическом iPhone:** автоматизированный CI не подключает физический iPhone. Операции установки, `RESET` и отката требуют ручной проверки на устройстве.
- **Известный нюанс тестов на Linux:** при явно заданной переменной `XDG_DATA_HOME` тест `tests/test_adapter.py` (`test_real_mode_setup_isolates_all_state_roots`, строка 813) завершается ошибкой. Без `XDG_DATA_HOME` (как в CI) все тесты адаптера проходят; неблокирующий нюанс отложен на следующее обновление.

### Пользовательские данные и общее состояние ядра

| ОС | Данные приложения (настройки, кеш, журналы) | Состояние устройства (`bindings`, `baselines`, `recovery`, `device.lock`) |
| --- | --- | --- |
| macOS | `~/Library/Application Support/CarrierSelector/` | `~/Library/Application Support/CarrierSelector/` |
| Linux | `$XDG_DATA_HOME/CarrierSelector/` (по умолчанию `~/.local/share/CarrierSelector/`) | `$XDG_STATE_HOME/CarrierSelector/` (по умолчанию `~/.local/state/CarrierSelector/`) |
| Windows | `%LOCALAPPDATA%\CarrierSelector\` | `%LOCALAPPDATA%\CarrierSelector\` |

Не запускайте запись на один и тот же iPhone одновременно из двух интерфейсов CarrierSelector.

## Структура репозитория

- `ui/CarrierSelector.Avalonia/` — оболочка на C# / .NET 10 / Avalonia 12.2.1 (`osx-arm64`, `osx-x64`, `linux-x64`, `linux-arm64`, `win-x64`, `win-arm64`).
- `engine/bridge/` — JSON stdio-адаптер (`adapter.py`), движок локализации (`i18n.py`) и русские локализационные данные (`ru_recommendations.py`).
- `engine/locales/{en,ru}.json` — общие словари UI и адаптера для C# и Python.
- `engine/core/` — замороженное ядро CarrierSelector (`CarrierSelector-7.1.1-SHA256.txt`, `CarrierSelector-7.1.1-PROVENANCE.json`, 397 проверенных входов).
- `engine/requirements-avalonia-*.lock` — закреплённые списки Python wheel для всех 6 целей.
- `scripts/` — скрипты сборки, подготовки runtime, формирования уведомлений о лицензиях, детерминированного архива и VM CI (`build-app.sh`, `build-app.py`, `make-source-archive.py`, `run-vm-ci.sh`).
- `tests/` — регрессионные тесты адаптера, матрицы локализации, моста и перезагрузки/понижения версии.
- `release-notes/` — двуязычные описания релиза ([v7.1.1.md](release-notes/v7.1.1.md), [v7.1.1.en.md](release-notes/v7.1.1.en.md)).
- `docs/` — тексты лицензий, [THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md), [LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md) и платформенные `docs/user/README-*.txt`.
- `.github/workflows/avalonia-ci.yml` — кроссплатформенная матрица GitHub Actions CI.

## Сборка и тестирование

### Сборка пакетов

```bash
scripts/build-app.sh osx-arm64   # macOS Apple Silicon DMG
scripts/build-app.sh osx-x64     # macOS Intel DMG
scripts/build-app.sh linux-x64   # Linux x64 ZIP
scripts/build-app.sh linux-arm64 # Linux ARM64 ZIP
scripts/build-app.sh win-x64     # Windows x64 ZIP
scripts/build-app.sh win-arm64   # Windows ARM64 ZIP
```

Сборка только оболочки с .NET 10 SDK:

```bash
dotnet build ui/CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj -c Release -nologo
```

### Локальные проверки

```bash
# Целостность замороженного ядра и провенанс (397 входов)
python3 engine/core/.github/scripts/verify_tree.py

# Проверка обнаружения тестов ядра
(cd engine/core && python3 -m tools.check_test_discovery tests)

# Валидация словарей, паритета плейсхолдеров и чистоты EN
python3 -c 'import sys; sys.path.insert(0, "engine/bridge"); import i18n; errs = i18n.validate_locales(); assert errs == [], errs; print("locales OK")'

# Тесты адаптера, локализации, моста и перезагрузки/понижения
env -u XDG_DATA_HOME python3 -m unittest \
  tests/test_adapter.py \
  tests/test_log_i18n_matrix.py \
  tests/test_reboot_and_downgrade_regressions.py \
  tests/test_v56_with_ru_data.py -q
```

Автоматическая проверка на виртуальном стенде:

```bash
./CarrierSelector.Avalonia --self-test --lang en
./CarrierSelector.Avalonia --self-test --lang ru
./CarrierSelector.Avalonia --self-test --test-scenario ota22h352 --lang en
```

Автоматический CI запускается на `ubuntu-22.04`, `macos-15` и `windows-2022` (Python 3.13/3.14 и .NET 10) через [.github/workflows/avalonia-ci.yml](.github/workflows/avalonia-ci.yml). Локальный скрипт VM CI: [scripts/run-vm-ci.sh](scripts/run-vm-ci.sh).

## Лицензия и сторонние компоненты

- Лицензия основного проекта: [engine/core/ORIGINAL-LICENSE](engine/core/ORIGINAL-LICENSE) (MIT License)
- Уведомления о сторонних компонентах: [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md) и [engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md](engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md)
- Инструкции по сборке `lzfse` для Windows ARM64: [docs/LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md)
- Встроенные зависимости Python включают компоненты под лицензиями GPL-3.0-or-later и LGPL-3.0-or-later; полные исходники, lock-файлы и тексты лицензий поставляются в `CarrierSelector-7.1.1-source.zip`.
