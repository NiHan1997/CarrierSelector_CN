"""Russian carrier recommendations and APN/MMS reference data for CarrierSelector 7.1.1.

Russian recommendations, operator names and the APN/MMS reference are part of
the Russian localization.  The frozen 7.0.2 core expects the former preset
structure; the adapter injects a private copy at startup instead of shipping
an engine/presets directory.
"""
from __future__ import annotations

import copy
from typing import Any

RU_PRESET: dict[str, Any] = {'schema': 1,
 'id': 'ru',
 'mcc': ['250', '257'],
 'operators': {'250/01': {'id': 'mts',
                          'mcc': '250',
                          'mnc': '01',
                          'names': {'en': 'MTS', 'ru': 'МТС'}},
               '250/99': {'id': 'beeline',
                          'mcc': '250',
                          'mnc': '99',
                          'names': {'en': 'Beeline', 'ru': 'Билайн'}},
               '250/02': {'id': 'megafon',
                          'mcc': '250',
                          'mnc': '02',
                          'names': {'en': 'MegaFon', 'ru': 'МегаФон'}},
               '250/20': {'id': 't2', 'mcc': '250', 'mnc': '20', 'names': {'en': 'T2', 'ru': 'T2'}},
               '250/11': {'id': 'yota',
                          'mcc': '250',
                          'mnc': '11',
                          'names': {'en': 'Yota', 'ru': 'Yota'}},
               '257/02': {'id': 'mts_by',
                          'mcc': '257',
                          'mnc': '02',
                          'names': {'en': 'MTS BY', 'ru': 'МТС BY'}},
               '257/01': {'id': 'a1_by',
                          'mcc': '257',
                          'mnc': '01',
                          'names': {'en': 'A1', 'ru': 'A1'}},
               '257/04': {'id': 'life_by',
                          'mcc': '257',
                          'mnc': '04',
                          'names': {'en': 'life:)', 'ru': 'life:)'}}},
 'recommended': {'mts': [{'profile': 'Vodafone_tr',
                          'version': None,
                          'notes': {'ru': 'имя от сети, SMS по Wi-Fi, USSD через IMS, Wi-Fi-звонки '
                                          'и в роуминге; конференции через Турцию'}},
                         {'profile': 'Telia_dk',
                          'version': '68.0',
                          'notes': {'ru': 'конференции через МТС; надпись «Norlys», SMS в '
                                          'авиарежиме не работают, нет роуминга'}},
                         {'profile': 'Telia_dk',
                          'version': '62.0',
                          'notes': {'ru': 'как 68.0, но надпись «TELIA»'}},
                         {'profile': 'Vodafone_ro',
                          'version': None,
                          'notes': {'ru': 'имя от сети, SMS по Wi-Fi; конференции через Румынию, '
                                          'нет роуминга и USSD через IMS'}}],
                 'beeline': [{'profile': 'Ncell_np',
                              'version': None,
                              'notes': {'ru': 'HD-голос EVS, SMS и USSD через IMS, конференции '
                                              'через Билайн; APN «web» не правится'}},
                             {'profile': 'MobiCom_mn',
                              'version': None,
                              'notes': {'ru': 'как Ncell_np: HD-голос EVS, SMS и USSD через IMS; '
                                              'APN «internet» не правится'}},
                             {'profile': 'MTN_cy',
                              'version': None,
                              'notes': {'ru': 'HD-голос EVS, правка APN; SMS и USSD не через IMS, '
                                              'нет переключателя VoLTE'}},
                             {'profile': 'Vodafone_hu',
                              'version': None,
                              'notes': {'ru': 'HD-голос EVS, правка APN; конференции через '
                                              'Венгрию'}}],
                 'megafon': [{'profile': 'MTN_cy',
                              'version': None,
                              'notes': {'ru': 'HD-голос EVS, правка APN; много отзывов'}},
                             {'profile': 'Ncell_np',
                              'version': None,
                              'notes': {'ru': 'HD-голос EVS, USSD через IMS; APN «web» не '
                                              'правится'}}],
                 't2': [{'profile': 'MTN_cy',
                         'version': None,
                         'notes': {'ru': '5G и VoLTE, правка APN'}}],
                 'yota': [{'profile': 'MTN_cy',
                           'version': None,
                           'notes': {'ru': 'сеть МегаФона: HD-голос EVS, правка APN'}}],
                 'mts_by': [{'profile': 'Telia_dk',
                             'version': None,
                             'notes': {'ru': '5G, VoLTE и HD-голос EVS, конференции через МТС '
                                             'BY'}}],
                 'life_by': [{'profile': 'MTS_ua',
                              'version': None,
                              'notes': {'ru': '5G; VoLTE у life официально не запущен'}}]},
 'without_modem_file': ['MTS_ua'],
 'warnings': {'mts_wifi': {'ru': 'С {label} звонков по Wi-Fi на МТС не будет: шлюз МТС принимает '
                                 'только шифры AES-128/SHA2-256/DH14 или AES-256/SHA1/DH14, а в '
                                 'этом профиле их нет. 5G и VoLTE это не касается. Для звонков по '
                                 'Wi-Fi на МТС подходят Vodafone_tr, Vodafone_ro и Telia_dk '
                                 '62.0/68.0.',
                           'en': 'With {label}, Wi-Fi calling on MTS will not work: the MTS '
                                 'gateway only accepts AES-128/SHA2-256/DH14 or AES-256/SHA1/DH14, '
                                 'and this profile does not contain them. This does not affect 5G '
                                 'or VoLTE. Vodafone_tr, Vodafone_ro and Telia_dk 62.0/68.0 '
                                 'support Wi-Fi calling on MTS.'},
              'beeline_incoming': {'ru': 'С этим профилем входящие звонки на Билайне не проходят: '
                                         'звонящий слышит „абонент недоступен“. Выберите профиль с '
                                         'пометкой ★.',
                                   'en': 'Incoming calls on Beeline will not work with this '
                                         'profile: callers hear “subscriber unavailable”. Choose a '
                                         'profile marked ★.'},
              'apn_locked': {'ru': 'В {label} правка APN недоступна: останется APN профиля '
                                   '«{internet}», свой APN оператора прописать не получится. На '
                                   'Билайне интернет с чужим APN работает; если у вас не '
                                   'заработает — выберите профиль с правкой APN.',
                             'en': 'APN editing is unavailable in {label}: the profile APN '
                                   '“{internet}” remains active, and the carrier’s own APN cannot '
                                   'be entered. On Beeline, internet works with a foreign APN; if '
                                   'it does not work for you, choose a profile with editable '
                                   'APN.'}},
 'apn': {'help': {'en': 'APN and MMS help for Russia and Belarus\n'
                        '=========================================\n'
                        '\n'
                        'Path on iPhone:\n'
                        '  Settings → Cellular → the desired line → Cellular Data Network.\n'
                        '\n'
                        'This section is available only when the active carrier bundle allows '
                        'manual\n'
                        'APN editing. If the section is missing, iOS will not apply manual values: '
                        'choose\n'
                        "a bundle that allows editing or use the carrier's automatic settings.\n"
                        'IMS/VoLTE/Wi-Fi Calling fields are not filled manually — the bundle sets '
                        'them.\n'
                        '\n'
                        'MTS\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.mts.ru · username mts '
                        '· password mts\n'
                        '  MMS: APN mms.mts.ru · username mts · password mts\n'
                        '       MMSC http://mmsc · proxy 192.168.192.192:8080 · size 512000\n'
                        '\n'
                        'MegaFon\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet · username and '
                        'password empty\n'
                        '  MMS: APN mms · username mms · password mms\n'
                        '       MMSC http://mmsc:8002 · proxy 10.10.10.10:8080 · size 307200\n'
                        '\n'
                        'Yota\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.yota · username and '
                        'password empty\n'
                        '  MMS: APN mms.yota · username and password empty\n'
                        '       MMSC http://mmsc:8002 · proxy 10.10.10.10:8080 · size 307200\n'
                        '\n'
                        'Beeline\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.beeline.ru\n'
                        '  Username: beeline · password: beeline\n'
                        '  MMS: APN mms.beeline.ru · username beeline · password beeline\n'
                        '       MMSC http://mms/ · proxy 192.168.94.23:8080 · size 512000\n'
                        '\n'
                        'T2 / Tele2\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.tele2.ru · username '
                        'and password empty\n'
                        '  MMS: APN mms.tele2.ru · username and password empty\n'
                        '       MMSC http://mmsc.tele2.ru · proxy 193.12.40.65:8080 · size '
                        '1048576\n'
                        '\n'
                        'SberMobile\n'
                        '  Cellular Data / LTE / Personal Hotspot: sberbank · username and '
                        'password empty\n'
                        '  MMS: leave the carrier’s automatic settings.\n'
                        '\n'
                        'Rostelecom Mobile\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.rtk.ru · username and '
                        'password empty\n'
                        '  MMS: leave the carrier’s automatic settings.\n'
                        '\n'
                        'T-Bank Mobile\n'
                        '  Cellular Data / LTE / Personal Hotspot: tt · username and password '
                        'empty\n'
                        '  MMS: leave the carrier’s automatic settings.\n'
                        '\n'
                        'VTB Mobile\n'
                        '  Cellular Data / LTE / Personal Hotspot: vtb · username and password '
                        'empty\n'
                        '  MMS: leave the carrier’s automatic settings.\n'
                        '\n'
                        'Gazprombank Mobile\n'
                        '  Cellular Data / LTE / Personal Hotspot: gpb · username and password '
                        'empty\n'
                        '  MMS: leave the carrier’s automatic settings.\n'
                        '\n'
                        'Belarus — MTS BY\n'
                        '  Cellular Data / LTE / Personal Hotspot: mts · username mts · password '
                        'mts\n'
                        '  MMS: APN mts · username mts · password mts\n'
                        '       MMSC http://mmsc · proxy 192.168.192.168:8080 · size 614400\n'
                        '\n'
                        'Belarus — A1\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet · username and '
                        'password empty\n'
                        '  MMS: APN mms · username and password empty\n'
                        '       MMSC http://mmsc · proxy 10.200.15.15:8080 · size 307200\n'
                        '\n'
                        'Belarus — life:)\n'
                        '  Cellular Data / LTE / Personal Hotspot: internet.life.com.by · username '
                        'and password empty\n'
                        '  MMS: APN mms.life.com.by · username and password empty\n'
                        '       MMSC http://mms.life.com.by/mmsc · proxy 10.10.10.20:8080 · size '
                        '307200\n'
                        '\n'
                        'Important:\n'
                        '  • enter values in Latin characters, with no leading or trailing '
                        'spaces;\n'
                        '  • after changing, restart the iPhone or turn Airplane Mode on and off;\n'
                        '  • manual APN values are stored per SIM and may remain after changing '
                        'bundles;\n'
                        '  • “Reset Settings” at the bottom of the page restores the active '
                        "bundle's values;\n"
                        '  • for regional carriers and other MVNOs, use the values from their '
                        'support:\n'
                        '    there is no single setting for all virtual operators.\n'
                        '\n'
                        'The main values for MTS, MegaFon, Yota, Beeline, T2, SberMobile and '
                        'Belarusian\n'
                        'carriers (MTS BY, A1, life:)) were read from the built-in Apple carrier '
                        'bundles.\n'
                        'Other APNs were checked against the official support pages of the '
                        'carriers.\n',
                  'ru': 'Справка: APN и MMS операторов России и Беларуси\n'
                        '=============================================\n'
                        '\n'
                        'Путь на iPhone:\n'
                        '  Настройки → Сотовая связь → нужная линия → Сотовая сеть передачи '
                        'данных.\n'
                        '\n'
                        'Раздел виден только тогда, когда активный операторский пакет разрешает '
                        'ручную\n'
                        'правку APN. Если раздела нет, iOS не применит ручные значения: выберите '
                        'пакет,\n'
                        'разрешающий правку, либо используйте автоматические настройки оператора.\n'
                        'Поля IMS/VoLTE/Wi-Fi Calling вручную не заполняются — их задаёт пакет.\n'
                        '\n'
                        'МТС\n'
                        '  Сотовые данные / LTE / Режим модема: internet.mts.ru · пользователь mts '
                        '· пароль mts\n'
                        '  MMS: APN mms.mts.ru · пользователь mts · пароль mts\n'
                        '       MMSC http://mmsc · прокси 192.168.192.192:8080 · размер 512000\n'
                        '\n'
                        'МегаФон\n'
                        '  Сотовые данные / LTE / Режим модема: internet · имя и пароль пустые\n'
                        '  MMS: APN mms · пользователь mms · пароль mms\n'
                        '       MMSC http://mmsc:8002 · прокси 10.10.10.10:8080 · размер 307200\n'
                        '\n'
                        'Yota\n'
                        '  Сотовые данные / LTE / Режим модема: internet.yota · имя и пароль '
                        'пустые\n'
                        '  MMS: APN mms.yota · имя и пароль пустые\n'
                        '       MMSC http://mmsc:8002 · прокси 10.10.10.10:8080 · размер 307200\n'
                        '\n'
                        'Билайн\n'
                        '  Сотовые данные / LTE / Режим модема: internet.beeline.ru\n'
                        '  Пользователь: beeline · пароль: beeline\n'
                        '  MMS: APN mms.beeline.ru · пользователь beeline · пароль beeline\n'
                        '       MMSC http://mms/ · прокси 192.168.94.23:8080 · размер 512000\n'
                        '\n'
                        'T2 / Tele2\n'
                        '  Сотовые данные / LTE / Режим модема: internet.tele2.ru · имя и пароль '
                        'пустые\n'
                        '  MMS: APN mms.tele2.ru · имя и пароль пустые\n'
                        '       MMSC http://mmsc.tele2.ru · прокси 193.12.40.65:8080 · размер '
                        '1048576\n'
                        '\n'
                        'СберМобайл\n'
                        '  Сотовые данные / LTE / Режим модема: sberbank · имя и пароль пустые\n'
                        '  MMS: оставить автоматические значения оператора.\n'
                        '\n'
                        'Ростелеком Мобайл\n'
                        '  Сотовые данные / LTE / Режим модема: internet.rtk.ru · имя и пароль '
                        'пустые\n'
                        '  MMS: оставить автоматические значения оператора.\n'
                        '\n'
                        'Т-Банк Мобайл\n'
                        '  Сотовые данные / LTE / Режим модема: tt · имя и пароль пустые\n'
                        '  MMS: оставить автоматические значения оператора.\n'
                        '\n'
                        'ВТБ Мобайл\n'
                        '  Сотовые данные / LTE / Режим модема: vtb · имя и пароль пустые\n'
                        '  MMS: оставить автоматические значения оператора.\n'
                        '\n'
                        'Газпромбанк Мобайл\n'
                        '  Сотовые данные / LTE / Режим модема: gpb · имя и пароль пустые\n'
                        '  MMS: оставить автоматические значения оператора.\n'
                        '\n'
                        'Беларусь — МТС BY\n'
                        '  Сотовые данные / LTE / Режим модема: mts · пользователь mts · пароль '
                        'mts\n'
                        '  MMS: APN mts · пользователь mts · пароль mts\n'
                        '       MMSC http://mmsc · прокси 192.168.192.168:8080 · размер 614400\n'
                        '\n'
                        'Беларусь — A1\n'
                        '  Сотовые данные / LTE / Режим модема: internet · имя и пароль пустые\n'
                        '  MMS: APN mms · имя и пароль пустые\n'
                        '       MMSC http://mmsc · прокси 10.200.15.15:8080 · размер 307200\n'
                        '\n'
                        'Беларусь — life:)\n'
                        '  Сотовые данные / LTE / Режим модема: internet.life.com.by · имя и '
                        'пароль пустые\n'
                        '  MMS: APN mms.life.com.by · имя и пароль пустые\n'
                        '       MMSC http://mms.life.com.by/mmsc · прокси 10.10.10.20:8080 · '
                        'размер 307200\n'
                        '\n'
                        'Важно:\n'
                        '  • вводите значения латиницей, без пробелов до и после;\n'
                        '  • после изменения перезагрузите iPhone или включите и выключите '
                        'авиарежим;\n'
                        '  • ручные APN хранятся отдельно для SIM и могут сохраниться после смены '
                        'пакета;\n'
                        '  • «Сбросить настройки» внизу страницы возвращает значения активного '
                        'пакета;\n'
                        '  • для региональных операторов и других MVNO используйте значения их '
                        'поддержки:\n'
                        '    единых настроек для всех виртуальных операторов не существует.\n'
                        '\n'
                        'Основные значения МТС, МегаФона, Yota, Билайна, T2, СберМобайла и '
                        'операторов\n'
                        'Беларуси (МТС BY, A1, life:)) прочитаны из встроенных Apple carrier '
                        'bundles. Остальные APN сверены с официальными\n'
                        'справочными страницами соответствующих операторов.\n'},
         'prefix': {'en': 'APN and MMS help for Russia and Belarus\n'
                          '=========================================\n'
                          '\n'
                          'Path on iPhone:\n'
                          '  Settings → Cellular → the desired line → Cellular Data Network.\n'
                          '\n'
                          'This section is available only when the active carrier bundle allows '
                          'manual\n'
                          'APN editing. If the section is missing, iOS will not apply manual '
                          'values: choose\n'
                          "a bundle that allows editing or use the carrier's automatic settings.\n"
                          'IMS/VoLTE/Wi-Fi Calling fields are not filled manually — the bundle '
                          'sets them.',
                    'ru': 'Справка: APN и MMS операторов России и Беларуси\n'
                          '=============================================\n'
                          '\n'
                          'Путь на iPhone:\n'
                          '  Настройки → Сотовая связь → нужная линия → Сотовая сеть передачи '
                          'данных.\n'
                          '\n'
                          'Раздел виден только тогда, когда активный операторский пакет разрешает '
                          'ручную\n'
                          'правку APN. Если раздела нет, iOS не применит ручные значения: выберите '
                          'пакет,\n'
                          'разрешающий правку, либо используйте автоматические настройки '
                          'оператора.\n'
                          'Поля IMS/VoLTE/Wi-Fi Calling вручную не заполняются — их задаёт пакет.'},
         'suffix': {'en': 'Important:\n'
                          '  • enter values in Latin characters, with no leading or trailing '
                          'spaces;\n'
                          '  • after changing, restart the iPhone or turn Airplane Mode on and '
                          'off;\n'
                          '  • manual APN values are stored per SIM and may remain after changing '
                          'bundles;\n'
                          '  • “Reset Settings” at the bottom of the page restores the active '
                          "bundle's values;\n"
                          '  • for regional carriers and other MVNOs, use the values from their '
                          'support:\n'
                          '    there is no single setting for all virtual operators.\n'
                          '\n'
                          'The main values for MTS, MegaFon, Yota, Beeline, T2, SberMobile and '
                          'Belarusian\n'
                          'carriers (MTS BY, A1, life:)) were read from the built-in Apple carrier '
                          'bundles.\n'
                          'Other APNs were checked against the official support pages of the '
                          'carriers.',
                    'ru': 'Важно:\n'
                          '  • вводите значения латиницей, без пробелов до и после;\n'
                          '  • после изменения перезагрузите iPhone или включите и выключите '
                          'авиарежим;\n'
                          '  • ручные APN хранятся отдельно для SIM и могут сохраниться после '
                          'смены пакета;\n'
                          '  • «Сбросить настройки» внизу страницы возвращает значения активного '
                          'пакета;\n'
                          '  • для региональных операторов и других MVNO используйте значения их '
                          'поддержки:\n'
                          '    единых настроек для всех виртуальных операторов не существует.\n'
                          '\n'
                          'Основные значения МТС, МегаФона, Yota, Билайна, T2, СберМобайла и '
                          'операторов\n'
                          'Беларуси (МТС BY, A1, life:)) прочитаны из встроенных Apple carrier '
                          'bundles. Остальные APN сверены с официальными\n'
                          'справочными страницами соответствующих операторов.'},
         'country_labels': {'ru': {'en': 'Russia', 'ru': 'Россия'},
                            'by': {'en': 'Belarus', 'ru': 'Беларусь'}},
         'countries': [{'id': 'ru',
                        'operators': ['mts',
                                      'megafon',
                                      'yota',
                                      'beeline',
                                      't2',
                                      'sber',
                                      'rtk',
                                      'tbank',
                                      'vtb',
                                      'gpb']},
                       {'id': 'by', 'operators': ['mts_by', 'a1_by', 'life_by']}],
         'operators': {'mts': {'labels': {'en': 'MTS', 'ru': 'МТС'},
                               'blocks': {'en': 'MTS\n'
                                                '  Cellular Data / LTE / Personal Hotspot: '
                                                'internet.mts.ru · username mts · password mts\n'
                                                '  MMS: APN mms.mts.ru · username mts · password '
                                                'mts\n'
                                                '       MMSC http://mmsc · proxy '
                                                '192.168.192.192:8080 · size 512000',
                                          'ru': 'МТС\n'
                                                '  Сотовые данные / LTE / Режим модема: '
                                                'internet.mts.ru · пользователь mts · пароль mts\n'
                                                '  MMS: APN mms.mts.ru · пользователь mts · пароль '
                                                'mts\n'
                                                '       MMSC http://mmsc · прокси '
                                                '192.168.192.192:8080 · размер 512000'}},
                       'megafon': {'labels': {'en': 'MegaFon', 'ru': 'МегаФон'},
                                   'blocks': {'en': 'MegaFon\n'
                                                    '  Cellular Data / LTE / Personal Hotspot: '
                                                    'internet · username and password empty\n'
                                                    '  MMS: APN mms · username mms · password mms\n'
                                                    '       MMSC http://mmsc:8002 · proxy '
                                                    '10.10.10.10:8080 · size 307200',
                                              'ru': 'МегаФон\n'
                                                    '  Сотовые данные / LTE / Режим модема: '
                                                    'internet · имя и пароль пустые\n'
                                                    '  MMS: APN mms · пользователь mms · пароль '
                                                    'mms\n'
                                                    '       MMSC http://mmsc:8002 · прокси '
                                                    '10.10.10.10:8080 · размер 307200'}},
                       'yota': {'labels': {'en': 'Yota', 'ru': 'Yota'},
                                'blocks': {'en': 'Yota\n'
                                                 '  Cellular Data / LTE / Personal Hotspot: '
                                                 'internet.yota · username and password empty\n'
                                                 '  MMS: APN mms.yota · username and password '
                                                 'empty\n'
                                                 '       MMSC http://mmsc:8002 · proxy '
                                                 '10.10.10.10:8080 · size 307200',
                                           'ru': 'Yota\n'
                                                 '  Сотовые данные / LTE / Режим модема: '
                                                 'internet.yota · имя и пароль пустые\n'
                                                 '  MMS: APN mms.yota · имя и пароль пустые\n'
                                                 '       MMSC http://mmsc:8002 · прокси '
                                                 '10.10.10.10:8080 · размер 307200'}},
                       'beeline': {'labels': {'en': 'Beeline', 'ru': 'Билайн'},
                                   'blocks': {'en': 'Beeline\n'
                                                    '  Cellular Data / LTE / Personal Hotspot: '
                                                    'internet.beeline.ru\n'
                                                    '  Username: beeline · password: beeline\n'
                                                    '  MMS: APN mms.beeline.ru · username beeline '
                                                    '· password beeline\n'
                                                    '       MMSC http://mms/ · proxy '
                                                    '192.168.94.23:8080 · size 512000',
                                              'ru': 'Билайн\n'
                                                    '  Сотовые данные / LTE / Режим модема: '
                                                    'internet.beeline.ru\n'
                                                    '  Пользователь: beeline · пароль: beeline\n'
                                                    '  MMS: APN mms.beeline.ru · пользователь '
                                                    'beeline · пароль beeline\n'
                                                    '       MMSC http://mms/ · прокси '
                                                    '192.168.94.23:8080 · размер 512000'}},
                       't2': {'labels': {'en': 'T2 / Tele2', 'ru': 'T2 / Tele2'},
                              'blocks': {'en': 'T2 / Tele2\n'
                                               '  Cellular Data / LTE / Personal Hotspot: '
                                               'internet.tele2.ru · username and password empty\n'
                                               '  MMS: APN mms.tele2.ru · username and password '
                                               'empty\n'
                                               '       MMSC http://mmsc.tele2.ru · proxy '
                                               '193.12.40.65:8080 · size 1048576',
                                         'ru': 'T2 / Tele2\n'
                                               '  Сотовые данные / LTE / Режим модема: '
                                               'internet.tele2.ru · имя и пароль пустые\n'
                                               '  MMS: APN mms.tele2.ru · имя и пароль пустые\n'
                                               '       MMSC http://mmsc.tele2.ru · прокси '
                                               '193.12.40.65:8080 · размер 1048576'}},
                       'sber': {'labels': {'en': 'SberMobile', 'ru': 'СберМобайл'},
                                'blocks': {'en': 'SberMobile\n'
                                                 '  Cellular Data / LTE / Personal Hotspot: '
                                                 'sberbank · username and password empty\n'
                                                 '  MMS: leave the carrier’s automatic settings.',
                                           'ru': 'СберМобайл\n'
                                                 '  Сотовые данные / LTE / Режим модема: sberbank '
                                                 '· имя и пароль пустые\n'
                                                 '  MMS: оставить автоматические значения '
                                                 'оператора.'}},
                       'rtk': {'labels': {'en': 'Rostelecom Mobile', 'ru': 'Ростелеком Мобайл'},
                               'blocks': {'en': 'Rostelecom Mobile\n'
                                                '  Cellular Data / LTE / Personal Hotspot: '
                                                'internet.rtk.ru · username and password empty\n'
                                                '  MMS: leave the carrier’s automatic settings.',
                                          'ru': 'Ростелеком Мобайл\n'
                                                '  Сотовые данные / LTE / Режим модема: '
                                                'internet.rtk.ru · имя и пароль пустые\n'
                                                '  MMS: оставить автоматические значения '
                                                'оператора.'}},
                       'tbank': {'labels': {'en': 'T-Bank Mobile', 'ru': 'Т-Банк Мобайл'},
                                 'blocks': {'en': 'T-Bank Mobile\n'
                                                  '  Cellular Data / LTE / Personal Hotspot: tt · '
                                                  'username and password empty\n'
                                                  '  MMS: leave the carrier’s automatic settings.',
                                            'ru': 'Т-Банк Мобайл\n'
                                                  '  Сотовые данные / LTE / Режим модема: tt · имя '
                                                  'и пароль пустые\n'
                                                  '  MMS: оставить автоматические значения '
                                                  'оператора.'}},
                       'vtb': {'labels': {'en': 'VTB Mobile', 'ru': 'ВТБ Мобайл'},
                               'blocks': {'en': 'VTB Mobile\n'
                                                '  Cellular Data / LTE / Personal Hotspot: vtb · '
                                                'username and password empty\n'
                                                '  MMS: leave the carrier’s automatic settings.',
                                          'ru': 'ВТБ Мобайл\n'
                                                '  Сотовые данные / LTE / Режим модема: vtb · имя '
                                                'и пароль пустые\n'
                                                '  MMS: оставить автоматические значения '
                                                'оператора.'}},
                       'gpb': {'labels': {'en': 'Gazprombank Mobile', 'ru': 'Газпромбанк Мобайл'},
                               'blocks': {'en': 'Gazprombank Mobile\n'
                                                '  Cellular Data / LTE / Personal Hotspot: gpb · '
                                                'username and password empty\n'
                                                '  MMS: leave the carrier’s automatic settings.',
                                          'ru': 'Газпромбанк Мобайл\n'
                                                '  Сотовые данные / LTE / Режим модема: gpb · имя '
                                                'и пароль пустые\n'
                                                '  MMS: оставить автоматические значения '
                                                'оператора.'}},
                       'mts_by': {'labels': {'en': 'MTS BY', 'ru': 'МТС BY'},
                                  'blocks': {'en': 'Belarus — MTS BY\n'
                                                   '  Cellular Data / LTE / Personal Hotspot: mts '
                                                   '· username mts · password mts\n'
                                                   '  MMS: APN mts · username mts · password mts\n'
                                                   '       MMSC http://mmsc · proxy '
                                                   '192.168.192.168:8080 · size 614400',
                                             'ru': 'Беларусь — МТС BY\n'
                                                   '  Сотовые данные / LTE / Режим модема: mts · '
                                                   'пользователь mts · пароль mts\n'
                                                   '  MMS: APN mts · пользователь mts · пароль '
                                                   'mts\n'
                                                   '       MMSC http://mmsc · прокси '
                                                   '192.168.192.168:8080 · размер 614400'}},
                       'a1_by': {'labels': {'en': 'A1', 'ru': 'A1'},
                                 'blocks': {'en': 'Belarus — A1\n'
                                                  '  Cellular Data / LTE / Personal Hotspot: '
                                                  'internet · username and password empty\n'
                                                  '  MMS: APN mms · username and password empty\n'
                                                  '       MMSC http://mmsc · proxy '
                                                  '10.200.15.15:8080 · size 307200',
                                            'ru': 'Беларусь — A1\n'
                                                  '  Сотовые данные / LTE / Режим модема: internet '
                                                  '· имя и пароль пустые\n'
                                                  '  MMS: APN mms · имя и пароль пустые\n'
                                                  '       MMSC http://mmsc · прокси '
                                                  '10.200.15.15:8080 · размер 307200'}},
                       'life_by': {'labels': {'en': 'life:)', 'ru': 'life:)'},
                                   'blocks': {'en': 'Belarus — life:)\n'
                                                    '  Cellular Data / LTE / Personal Hotspot: '
                                                    'internet.life.com.by · username and password '
                                                    'empty\n'
                                                    '  MMS: APN mms.life.com.by · username and '
                                                    'password empty\n'
                                                    '       MMSC http://mms.life.com.by/mmsc · '
                                                    'proxy 10.10.10.20:8080 · size 307200',
                                              'ru': 'Беларусь — life:)\n'
                                                    '  Сотовые данные / LTE / Режим модема: '
                                                    'internet.life.com.by · имя и пароль пустые\n'
                                                    '  MMS: APN mms.life.com.by · имя и пароль '
                                                    'пустые\n'
                                                    '       MMSC http://mms.life.com.by/mmsc · '
                                                    'прокси 10.10.10.20:8080 · размер 307200'}}}}}

_EMPTY_PRESET: dict[str, Any] = {
    "schema": 0, "id": "", "mcc": [], "operators": {}, "recommended": {},
    "without_modem_file": [], "warnings": {},
    "apn": {"help": {}, "prefix": {}, "suffix": {}, "country_labels": {},
            "countries": [], "operators": {}},
}


def preset_copy() -> dict[str, Any]:
    return copy.deepcopy(RU_PRESET)


def apn_data() -> dict[str, Any]:
    return RU_PRESET.get("apn") or {}


def warning_entries() -> list[dict[str, Any]]:
    warnings = RU_PRESET.get("warnings")
    if not isinstance(warnings, dict):
        return []
    return [entry for entry in warnings.values() if isinstance(entry, dict)]


def install_core_data(core: Any) -> None:
    """Give the frozen core the Russian dictionary without engine/presets files."""
    preset = preset_copy()

    def load_preset(name: str = "ru") -> dict[str, Any]:
        return preset_copy() if name == "ru" else copy.deepcopy(_EMPTY_PRESET)

    load_preset.cache_clear = lambda: None  # type: ignore[attr-defined]
    core.RU_PRESET = preset
    core.load_preset = load_preset
    operators: dict[tuple[str, str], str] = {}
    ru_names: dict[str, str] = {}
    for entry in (preset.get("operators") or {}).values():
        if not isinstance(entry, dict):
            continue
        names = entry.get("names") or {}
        operators[(str(entry.get("mcc", "")), str(entry.get("mnc", "")))] = str(
            names.get("ru") or names.get("en") or "")
        ru_names[str(entry.get("id", ""))] = str(names.get("ru") or entry.get("id", ""))
    core.OPERATORS = operators
    core._OPERATOR_RU_NAMES = ru_names
    core.RECOMMENDED = {
        ru_names.get(operator_id, operator_id): tuple(
            (str(item.get("profile", "")), item.get("version"),
             str((item.get("notes") or {}).get("ru") or ""))
            for item in items if isinstance(item, dict))
        for operator_id, items in (preset.get("recommended") or {}).items()
        if isinstance(items, list)
    }
    core.WITHOUT_MODEM_FILE = set(preset.get("without_modem_file") or [])
    core.APN_HELP_RU = str(
        (((preset.get("apn") or {}).get("help") or {}).get("ru")) or "")
