# CarrierSelector 7.0 — сторонние компоненты

Полные тексты лицензий упакованы в приложение:
`Contents/Resources/THIRD_PARTY_NOTICES.txt` (83 компонента) и
`BUILD-INVENTORY.txt` (модуль → дистрибутив → версия). Ниже — новые
компоненты динамического провайдера.

| Компонент | Версия | Лицензия | Использование |
|---|---:|---|---|
| pyhpke | 0.6.5 | MIT | HPKE для FCS-ключа AEA |
| libfsapfs-python (модуль `pyfsapfs`) | 20261030 | LGPL-3.0 (COPYING / COPYING.LESSER) | чтение APFS |
| lzfse | 0.4.2.post1 | MIT | LZFSE-декодирование на не-macOS |
| pymobiledevice3 | 11.49.1 | MIT (blacktop) | существующий USB/lockdown-слой |
| cryptography | 51.0.1 | Apache-2.0/BSD | HMAC/AES/HKDF/P-384 |
| PyInstaller | 6.22.3 | GPLv2 + special exception | упаковка |

`libfsapfs-python` — LGPL; его текст `COPYING`/`COPYING.LESSER` включён в
`THIRD_PARTY_NOTICES.txt`. Динамическое обновление каталога не заменяет и не
пересобирает эти библиотеки; оно загружает только подписанные Apple
операторские пакеты.

Лабораторные материалы перенесены в
`04-исследования/CarrierBundle-CDN/`; их лицензии и зависимости — в
`LICENSES/` и `DEPENDENCIES.txt` этого архива. Резервный Go-проект
`minimal-ipsw` включён только как исходники/документация; его бинарники в
7.0 не используются.
