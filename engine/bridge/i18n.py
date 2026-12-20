#!/usr/bin/env python3
"""Shared localization helpers for CarrierSelector 7.1.1.

The JSON dictionaries live in ``engine/locales`` and are loaded by both the
Python adapter and the C# UI.  This module intentionally uses only the standard
library so the release core can load it without extra dependencies.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SUPPORTED_LANGUAGES = ("en", "ru", "zh")
PLURAL_FORMS = {
    "en": ("one", "other"),
    "ru": ("one", "few", "many"),
    "zh": ("other",),
}
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_TAG = re.compile(r"^[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*$")
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_ALLOWED_EN_CYRILLIC_KEYS = {"language.russian"}


def _engine_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def locales_dir() -> Path:
    return _engine_dir() / "locales"


_RU_DATA: dict | None = None


def ru_data() -> dict:
    """Return the bridge-level Russian recommendations/APN dictionary."""
    global _RU_DATA
    if _RU_DATA is None:
        path = Path(__file__).resolve().with_name("ru_recommendations.py")
        spec = importlib.util.spec_from_file_location("cs_ru_recommendations", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault(spec.name, module)
        spec.loader.exec_module(module)
        _RU_DATA = module.RU_PRESET
    return _RU_DATA


def canonical_language(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace("_", "-")
    for code in SUPPORTED_LANGUAGES:
        if text == code.lower():
            return code
    return None


def map_language_tag(tag: object) -> str:
    """Map a BCP-47-like input tag to one of the supported UI languages."""
    text = str(tag or "").strip().lower().replace("_", "-")
    if text.startswith("ru"):
        return "ru"
    if text.startswith("zh"):
        return "zh"
    return "en"


def _valid_language_tag(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    if text.casefold() in ("c", "posix"):
        return False
    return bool(_TAG.match(text))


def _strip_posix_locale(value: str) -> str:
    text = value.strip()
    if "." in text:
        text = text.split(".", 1)[0]
    if "@" in text:
        text = text.split("@", 1)[0]
    return text


def _linux_environment_languages(env: dict[str, str] | None = None) -> list[str]:
    source = os.environ if env is None else env
    result: list[str] = []
    language = str(source.get("LANGUAGE", "") or "")
    for item in language.split(":"):
        tag = _strip_posix_locale(item.strip())
        if _valid_language_tag(tag):
            result.append(tag)
            break
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        raw = str(source.get(name, "") or "").strip()
        if not raw:
            continue
        tag = _strip_posix_locale(raw)
        if _valid_language_tag(tag):
            result.append(tag)
            break
    return result


def _macos_languages() -> list[str]:
    try:
        completed = subprocess.run(
            ["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
            capture_output=True, text=True, timeout=0.5, check=False,
        )
        if completed.returncode != 0:
            return []
        return re.findall(r'"([^"]+)"', completed.stdout)
    except (OSError, subprocess.SubprocessError):
        return []


def _windows_languages() -> list[str]:
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        MUI_LANGUAGE_NAME = 0x8
        count = wintypes.ULONG(0)
        size = wintypes.ULONG(0)
        if not kernel32.GetUserPreferredUILanguages(
                MUI_LANGUAGE_NAME, ctypes.byref(count), None, ctypes.byref(size)):
            size = wintypes.ULONG(0)
        if size.value:
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.GetUserPreferredUILanguages(
                    MUI_LANGUAGE_NAME, ctypes.byref(count), buffer,
                    ctypes.byref(size)):
                values = [part for part in buffer[:size.value].split("\0") if part]
                if values:
                    return values
        lcid = int(kernel32.GetUserDefaultUILanguage())
        table = getattr(__import__("locale"), "windows_locale", {})
        value = table.get(lcid)
        return [value] if value else []
    except Exception:
        return []


def detect_os_languages() -> list[str]:
    if sys.platform == "darwin":
        return _macos_languages()
    if os.name == "nt" or sys.platform == "win32":
        return _windows_languages()
    return _linux_environment_languages()


def resolve_language(saved: object = None, cli: object = None, env: object = None,
                     os_languages: list[str] | tuple[str, ...] | None = None) -> str:
    """Resolve UI language by the documented priority: saved > CLI/env > OS > en."""
    saved_code = canonical_language(saved)
    if saved_code:
        return saved_code
    for candidate in (cli, env):
        if candidate is None:
            continue
        text = str(candidate).strip()
        if not text or text.casefold() == "auto":
            continue
        return map_language_tag(text)
    if os_languages:
        for tag in os_languages:
            text = str(tag or "").strip()
            if text:
                return map_language_tag(text)
    return "en"


def plural_category(language: str, count: int) -> str:
    n = abs(int(count))
    if language == "ru":
        if n % 10 == 1 and n % 100 != 11:
            return "one"
        if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
            return "few"
        return "many"
    if language == "en":
        return "one" if n == 1 else "other"
    return "other"


def format_template(template: str, **params: object) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return str(params[name]) if name in params else match.group(0)
    return _PLACEHOLDER.sub(replace, str(template))


def placeholders_in(value: object) -> set[str]:
    found: set[str] = set()
    if isinstance(value, str):
        found.update(_PLACEHOLDER.findall(value))
    elif isinstance(value, dict):
        for item in value.values():
            found.update(placeholders_in(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(placeholders_in(item))
    return found


class Translator:
    def __init__(self, language: str = "en", directory: Path | str | None = None):
        self.directory = Path(directory) if directory is not None else locales_dir()
        self.language = canonical_language(language) or map_language_tag(language)
        self._cache: dict[str, dict] = {}
        self.missing: list[tuple[str, str]] = []
        self.fallbacks: list[tuple[str, str]] = []

    def _read(self, language: str) -> dict:
        if language not in self._cache:
            path = self.directory / f"{language}.json"
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    value = {}
            except (OSError, ValueError, UnicodeDecodeError):
                value = {}
            self._cache[language] = value
        return self._cache[language]

    def set_language(self, language: str) -> str:
        self.language = canonical_language(language) or map_language_tag(language)
        return self.language

    def raw(self, key: str, language: str | None = None) -> object | None:
        lang = canonical_language(language) or self.language
        value = self._read(lang).get(key)
        if value is not None:
            return value
        if lang != "en":
            return self._read("en").get(key)
        return None

    def _entry(self, key: str, language: str) -> object | None:
        primary = self._read(language).get(key)
        if primary is not None:
            return primary
        if language != "en":
            fallback = self._read("en").get(key)
            if fallback is not None:
                self.fallbacks.append((language, key))
            return fallback
        return None

    def t(self, key: str, **params: object) -> str:
        language = self.language
        value = self._entry(key, language)
        if value is None:
            self.missing.append((language, key))
            return key
        if isinstance(value, dict):
            count = int(params.get("count", 0) or 0)
            category = plural_category(language, count)
            template = value.get(category)
            if template is None:
                template = value.get("other")
            if template is None:
                fallback_value = self._read("en").get(key)
                if isinstance(fallback_value, dict):
                    template = fallback_value.get(plural_category("en", count))
                    if template is None:
                        template = fallback_value.get("other")
                if template is None:
                    self.missing.append((language, key))
                    return key
            return format_template(str(template), **params)
        return format_template(str(value), **params)

    def has(self, key: str, language: str | None = None) -> bool:
        lang = canonical_language(language) or self.language
        return key in self._read(lang)

    def validate(self) -> list[str]:
        return validate_locales(self.directory)


def load_locales(directory: Path | str | None = None) -> dict[str, dict]:
    base = Path(directory) if directory is not None else locales_dir()
    result = {}
    for language in SUPPORTED_LANGUAGES:
        path = base / f"{language}.json"
        result[language] = json.loads(path.read_text(encoding="utf-8"))
    return result


def _iter_strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


def validate_locales(directory: Path | str | None = None) -> list[str]:
    """Return human-readable parity/placeholder/plural problems (empty = OK)."""
    errors: list[str] = []
    try:
        locales = load_locales(directory)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return [f"cannot load locale files: {exc}"]
    for non_ru in ("en", "zh"):
        for key, value in locales.get(non_ru, {}).items():
            if key in _ALLOWED_EN_CYRILLIC_KEYS:
                continue
            if any(_CYRILLIC.search(text) for text in _iter_strings(value)):
                errors.append(f"{non_ru}: Cyrillic text in {key}")
    key_sets = {language: set(data.keys()) for language, data in locales.items()}
    reference = key_sets.get("en", set())
    for language, keys in key_sets.items():
        missing = sorted(reference - keys)
        extra = sorted(keys - reference)
        if missing:
            errors.append(f"{language}: missing keys {missing[:8]}")
        if extra:
            errors.append(f"{language}: unexpected keys {extra[:8]}")
    for key in sorted(reference):
        entries = {language: locales[language].get(key) for language in SUPPORTED_LANGUAGES}
        if any(value is None or value == "" for value in entries.values()):
            errors.append(f"{key}: empty or missing value")
            continue
        plural = any(isinstance(value, dict) for value in entries.values())
        if plural:
            if not all(isinstance(value, dict) for value in entries.values()):
                errors.append(f"{key}: plural object only in some languages")
                continue
            for language, value in entries.items():
                if tuple(value.keys()) != PLURAL_FORMS[language]:
                    errors.append(
                        f"{key}: {language} plural forms {sorted(value.keys())} != "
                        f"{list(PLURAL_FORMS[language])}")
                for form, text in value.items():
                    if not isinstance(text, str) or not text.strip():
                        errors.append(f"{key}.{form}: empty text")
            expected_placeholders = placeholders_in(entries["en"])
            for language, value in entries.items():
                found = placeholders_in(value)
                if found != expected_placeholders:
                    errors.append(
                        f"{key}: {language} placeholders {sorted(found)} != "
                        f"{sorted(expected_placeholders)}")
        else:
            if not all(isinstance(value, str) and value.strip() for value in entries.values()):
                errors.append(f"{key}: localized value must be a non-empty string")
                continue
            expected_placeholders = placeholders_in(entries["en"])
            for language, value in entries.items():
                found = placeholders_in(value)
                if found != expected_placeholders:
                    errors.append(
                        f"{key}: {language} placeholders {sorted(found)} != "
                        f"{sorted(expected_placeholders)}")
    return errors


def _apn_source(preset: dict | None) -> dict:
    if isinstance(preset, dict) and preset.get("apn"):
        return preset
    return ru_data()


def apn_state(preset: dict | None, language: str, active: bool, translator: Translator) -> dict:
    """Return the structured APN panel payload for the active language."""
    language = canonical_language(language) or "en"
    if language != "ru" or not active:
        message = translator.t("apn.neutral_message")
        return {
            "active": "", "available": False, "message": message,
            "prefix": "", "suffix": "", "countries": [],
        }
    source = _apn_source(preset)
    apn = source.get("apn") or {}
    countries = []
    operators = apn.get("operators") or {}
    for country in apn.get("countries") or []:
        cid = str(country.get("id") or "")
        label = (apn.get("country_labels") or {}).get(cid, {}).get(language, cid)
        ops = []
        for oid in country.get("operators") or []:
            entry = operators.get(oid) or {}
            ops.append({
                "id": oid,
                "label": (entry.get("labels") or {}).get(language, oid),
                "text": (entry.get("blocks") or {}).get(language, ""),
            })
        countries.append({"id": cid, "label": label, "operators": ops})
    return {
        "active": str(source.get("id") or ""),
        "available": True,
        "message": "",
        "prefix": (apn.get("prefix") or {}).get(language, ""),
        "suffix": (apn.get("suffix") or {}).get(language, ""),
        "countries": countries,
    }


def apn_help_text(preset: dict | None, language: str, active: bool,
                  translator: Translator) -> str:
    language = canonical_language(language) or "en"
    if language != "ru":
        return ""
    if not active:
        return translator.t("apn.neutral_message")
    help_map = (_apn_source(preset).get("apn") or {}).get("help") or {}
    return str(help_map.get(language) or help_map.get("en") or "")


_LOG_TEMPLATE_CACHE: dict[str, re.Pattern[str]] = {}

_COMPAT_KEYS = (
    "backend.compat_exact",
    "backend.compat_advisory",
    "backend.compat_advisory_short",
    "backend.compat_no_board",
    "backend.compat_other_boards",
    "backend.compat_other_override",
    "backend.compat_universal",
)
_WARNING_TEMPLATE_KEYS = (
    "backend.warn_unsuitable",
    "backend.warn_advisory",
    "backend.warn_cache_board",
    "backend.warn_cache_build",
    "backend.warn_cache_device",
    "backend.warn_cache_ios",
    "backend.warn_source_build",
    "backend.warn_source_ios",
)
_SOURCE_TEMPLATE_KEYS = (
    "backend.source_cache_full",
    "backend.source_cache",
    "backend.source_dynamic",
    "backend.source_dynamic_short",
    "backend.source_embedded",
    "backend.source_embedded_root",
    "backend.source_embedded_short",
    "backend.source_cache_short",
)


def _compile_placeholder_template(template: str) -> re.Pattern[str]:
    compiled = _LOG_TEMPLATE_CACHE.get(template)
    if compiled is not None:
        return compiled
    parts: list[str] = []
    used: set[str] = set()
    position = 0
    for match in _PLACEHOLDER.finditer(template):
        parts.append(re.escape(template[position:match.start()]))
        name = match.group(1)
        if name in used:
            parts.append(f"(?P={name})")
        else:
            used.add(name)
            parts.append(f"(?P<{name}>.+?)")
        position = match.end()
    parts.append(re.escape(template[position:]))
    compiled = re.compile(r"^" + "".join(parts) + r"$")
    _LOG_TEMPLATE_CACHE[template] = compiled
    return compiled


_EXACT_LOG_KEYS = {
    "Чтение данных iPhone и SIM…": "log.read_device",
    "Проверка кеша и рекомендаций для обнаруженных SIM…": "log.check_cache_recommendations",
    "Проверка подключённого iPhone и подготовка плана…": "log.check_prepare_plan",
    "Проверка подключённого iPhone и подготовка сброса…": "log.check_prepare_reset",
    "Получение каталога выбранной прошивки…": "log.fetch_selected_catalog",
    "План:": "log.plan",
    "Готово.": "log.done",
    "Результат:": "log.result",
    "После перезагрузки подтверждены:": "log.after_reboot_confirmed",
    "Пакеты отправлены. Перезагружаю iPhone один раз...": "log.packages_sent_reboot",
    "Пакеты сброса отправлены. Перезагружаю iPhone один раз...": "log.reset_packages_sent_reboot",
    "Команда перезагрузки принята; соединение с iPhone закрылось.": "log.reboot_accepted",
    "iPhone перезагружается. Разблокируйте его, когда он включится...": "log.iphone_rebooting",
    "Отменить можно на следующем шаге: не вводите INSTALL.": "log.cancel_next_step",
    "Отмена запрошена; завершается текущий пакет…": "download.cancel_requested_progress",
    "Отмена выполняющейся операции недоступна; дождитесь её завершения.": "log.cancel_unavailable",
    "IMSI и ICCID": "backend.fields_imsi_iccid",
    "iPhone заблокирован. Разблокируйте его, не отключая кабель, и повторите.": "backend.err_locked",
    "на iPhone ждёт ответа вопрос «Доверять этому компьютеру?». Нажмите «Доверять», введите код-пароль и повторите.": "backend.err_trust_pending",
    "на iPhone выбрано «Не доверять». Отключите и снова подключите кабель, затем нажмите «Доверять».": "backend.err_trust_denied",
    "компьютер не сопряжён с iPhone. Переподключите кабель, разблокируйте iPhone и подтвердите «Доверять этому компьютеру».": "backend.err_not_paired",
    "не запущена служба Apple Mobile Device Service. Установите приложение Apple Devices или iTunes и перезагрузите Windows.": "backend.err_amds_missing",
    "служба usbmuxd macOS недоступна. Переподключите iPhone или перезагрузите Mac.": "backend.err_usbmux_macos",
    "служба usbmuxd не запущена. Установите и запустите её: sudo systemctl start usbmuxd": "backend.err_usbmux_linux",
    "iPhone не ответил вовремя. Проверьте кабель, разблокируйте iPhone и повторите действие.": "backend.err_timeout",
    "соединение с iPhone не восстановилось после предыдущей SIM": "backend.reason_connection_not_restored",
    "не удалось сохранить состояние привязки перед отправкой; этот пакет не отправлен": "backend.reason_binding_not_saved",
    "RESET: удаление привязки выбранной SIM, а не сброс iPhone.": "log.reset_intro",
    "Подтверждение — только запись журнала CommCenter с новым временем. Проверка имени и версии "
    "после перезагрузки не доказывает встроенное происхождение профиля. Сохраняется риск "
    "задержанной записи журнала. Не отключайте кабель.": "log.reset_confirmation",
    "Возврат не требуется; телефон не изменён.": "log.restore_not_needed",
    "Отменено; телефон не изменён.": "log.cancelled_unchanged",
    "Все выбранные профили уже активны; установка не требуется.": "log.all_profiles_active",
    "Возвращается сохранённый подписанный пакет; системная запись может остаться.": "log.restoring_saved_package",
    "Проверка завершена; запись не выполнялась.": "log.check_completed_no_write",
    "ВНИМАНИЕ: перезагрузка не обнаружена, поэтому результат не окончательный.": "log.reboot_not_observed_warning",
    "iPhone не отключился после команды перезагрузки; проверяю текущее состояние...": "log.iphone_not_disconnected",
    "iPhone не принял команду перезагрузки.": "log.reboot_command_refused",
    "iPhone не появился для команды перезагрузки.": "log.reboot_not_appeared",
    "Перезагрузите его вручную один раз, разблокируйте и проверьте пунктом 4.": "log.reboot_manually",
    "Пакеты повторно отправлять не нужно.": "log.packages_no_resend",
    "Повторно отправлять пакет сброса не нужно.": "log.reset_no_resend",
    "НЕ ПОДТВЕРЖДЕНО (повторной отправки не было):": "log.not_confirmed_header",
    "Если iPhone был заблокирован или кабель отключался, подключите и разблокируйте его.": "log.iphone_locked_hint",
    "Жду восстановления USB-службы перед единственной перезагрузкой...": "log.waiting_usb_restore",
    "Соединение службы закрылось после отправки. Повторной отправки не будет.": "log.connection_closed_no_resend",
    "Проверяю соединение перед следующей SIM...": "log.connection_restored_next_sim",
    "Сохранённая копия пакета повреждена — готовлю её заново.": "log.recovery_corrupt",
    "iPhone не ответил": "log.iphone_no_answer",
    "У записи журнала не было времени новее отправки: подтверждением она не считается.": "log.reset_log_time_not_newer",
    "Обновление на ваш страх и риск. Возможны изменения интернета, звонков, VoLTE, VoWiFi, SMS и USSD. iOS может отказать в установке или откате. iPhone сообщает название и версию, но не хеш установленного пакета.": "log.update_risk_warning",
    "Beta-пакет: технические проверки пройдены, но канал экспериментальный": "log.update_beta_warning",
    "Не обнаружено SIM для проверки обновлений": "log.update_no_sim_for_check",
    "Обновление привязок заблокировано:": "log.outcome_update_blocked",
    "Обновления не требуются.": "log.outcome_update_none",
    "Откат заблокирован:": "log.outcome_rollback_blocked",
    "Откат не требуется.": "log.outcome_rollback_none",
    "выбрана SIM не России/Беларуси:": "log.foreign_sim_selected",
    "UPDATE для исторического пакета Telia_dk ранее был отключён; продолжено в экспертном режиме.": "log.expert_telia_disabled_note",
    # Adapter-side validation and transport messages.
    "Не удалось разобрать результат адаптера.": "adapter.error.format",
    "Ответ превышает допустимый размер.": "adapter.error.too_large",
    "iPhone не сопряжён с этим компьютером. CarrierSelector не создаёт сопряжение автоматически.":
        "backend.err_guard_no_pair",
    "iPhone не сопряжён с этим компьютером. CarrierSelector не создаёт сопряжение автоматически; "
    "сопрягите устройство штатной версией после отдельного разрешения.":
        "backend.err_guard_no_pair_strict",
    "Виртуальный стенд недоступен в этой сборке.": "adapter.error.bench_unavailable",
    "Сценарий обновления доступен только в сборке с тестовыми фикстурами.":
        "adapter.error.update_fixture_unavailable",
    "Локальный источник пакета недоступен": "adapter.error.bench_source_unavailable",
    "Некорректные аргументы bind.": "adapter.error.bad_bind_args",
    "Некорректный режим экспертной установки.": "adapter.error.bad_expert_mode",
    "Список выбранных пакетов пуст или некорректен.": "adapter.error.bad_choices",
    "Недопустимый слот SIM.": "adapter.error.bad_slot",
    "Некорректное описание пакета.": "adapter.error.bad_choice",
    "Некорректное поле пакета.": "adapter.error.bad_choice_field",
    "Слишком длинное имя пакета.": "adapter.error.choice_name_too_long",
    "Некорректные аргументы операции.": "adapter.error.bad_operation_args",
    "Не выбран ни один допустимый слот SIM.": "adapter.error.no_slots",
    "Некорректные аргументы прошивки.": "adapter.error.bad_target_args",
    "Некорректное описание прошивки.": "adapter.error.bad_target",
    "Некорректное поле прошивки.": "adapter.error.bad_target_field",
    "Некорректные аргументы применения плана.": "adapter.error.bad_plan_apply_args",
    "Некорректный идентификатор плана.": "adapter.error.bad_plan_id",
    "Некорректные аргументы кеша.": "adapter.error.bad_cache_args",
    "Некорректное описание комплекта кеша.": "adapter.error.bad_cache_set",
    "Некорректное поле комплекта кеша.": "adapter.error.bad_cache_field",
    "Некорректная версия комплекта кеша.": "adapter.error.bad_cache_version",
    "Некорректные аргументы модели.": "adapter.error.bad_model_args",
    "Некорректная модель iPhone.": "adapter.error.bad_model",
    "План устарел; выполните проверку заново.": "adapter.error.stale_plan",
    "hello не принимает аргументов.": "adapter.error.no_args_hello",
    "Некорректные аргументы языка.": "adapter.error.bad_language_args",
    "Некорректные аргументы перевода журнала.": "adapter.error.bad_translate_args",
    "usb не принимает аргументов.": "adapter.error.no_args_usb",
    "Не удалось проверить подключение USB.": "adapter.usb_error",
    "Некорректные аргументы view.": "adapter.error.bad_view_args",
    "device не принимает аргументов.": "adapter.error.no_args_device",
    "Некорректные аргументы экспертного режима.": "adapter.error.bad_expert_args",
    "refresh не принимает аргументов.": "adapter.error.no_args_refresh",
    "Некорректные аргументы update_plan.": "adapter.error.bad_update_plan_args",
    "Не выбрана ни одна SIM для обновления.": "adapter.error.empty_update_selection",
    "Некорректные аргументы rollback_plan.": "adapter.error.bad_rollback_plan_args",
    "Не выбрана ни одна SIM для отката.": "adapter.error.empty_rollback_selection",
    "cache_inventory не принимает аргументов.": "adapter.error.no_args_cache_inventory",
    "cache_clear не принимает аргументов.": "adapter.error.no_args_cache_clear",
    "saved_log не принимает аргументов.": "adapter.error.no_args_saved_log",
    "Неизвестный метод.": "adapter.error.unknown_method",
    "Не удалось завершить операцию.": "adapter.error.operation_failed",
    "Метод не разрешён.": "adapter.error.method_not_allowed",
    "Не удалось выполнить запрос.": "adapter.error.request_failed",
    "Дождитесь окончания операции.": "adapter.error.busy",
    "Не удалось запустить адаптер.": "adapter.error.startup_failed",
    # Core validation and state errors surfaced through the adapter.
    "Неоднозначные SIM-слоты; операции запрещены": "backend.err_slots_ambiguous",
    "Неизвестный запрос подтверждения ядра; действие остановлено": "backend.err_unknown_confirm",
    "Не получена точная идентичность устройства/прошивки": "backend.err_no_identity",
    "Сначала прочитайте подключённый iPhone": "backend.err_read_first",
    "Устройство или прошивка изменились. Обновите список": "backend.err_device_changed_refresh",
    "Состав SIM изменился. Обновите список": "backend.err_sims_changed",
    "Доступность SIM изменилась. Обновите список": "backend.err_sim_availability_changed",
    "SIM изменилась. Обновите список": "backend.err_sim_changed",
    "Текущий профиль или оператор изменился. Обновите список": "backend.err_profile_changed",
    "Нет актуальных данных iPhone": "backend.err_no_device_data",
    "Выбранная SIM недоступна": "backend.err_sim_unavailable",
    "Не выбрана ни одна SIM": "backend.err_no_sim_selected",
    "Устройство или прошивка изменились после чтения. Обновите список":
        "backend.err_device_changed_after_read",
    "нет проверенного индекса пакетов текущей сборки iOS": "backend.err_no_package_index",
    "пакет отката не подходит для платы iPhone": "backend.err_rollback_unsuitable",
    "План обновления не подтверждён: нет доступных обновлений": "backend.err_update_plan_empty",
    "Устройство или прошивка изменились после проверки; обновление не начато":
        "backend.err_device_changed_update",
    "Текущая привязка/профиль SIM изменились после проверки; обновление не начато":
        "backend.err_binding_changed_update",
    "План не содержит более новой версии этой привязки": "backend.err_update_not_newer",
    "Пакет изменился после утверждения плана; обновление не начато":
        "backend.err_package_changed_update",
    "Существует незавершённая точка восстановления; обновление не начато":
        "backend.err_pending_recovery_update",
    "Не удалось подготовить все выбранные обновления; телефон не изменён":
        "backend.err_prepare_updates_failed",
    "Подготовленный пакет отката не соответствует утверждённому": "backend.err_rollback_mismatch",
    "План отката не подтверждён: нет выбранных SIM": "backend.err_rollback_plan_empty",
    "Устройство или прошивка изменились после проверки отката":
        "backend.err_device_changed_rollback",
    "устройство или прошивка изменились после RESET; повторная установка не начата":
        "backend.err_device_changed_after_reset",
    "после RESET две линии совпали по слоту; повторная установка не начата":
        "backend.err_reset_duplicate_slots",
    "Пакет больше не предлагается для этой модели. Обновите список":
        "backend.err_package_not_offered",
    "Недопустимая идентичность модели, платы или прошивки": "backend.err_invalid_target",
    "Неизвестная модель iPhone": "backend.err_unknown_model",
    "Нет динамических пакетов для точной модели и сборки": "backend.err_no_dynamic_bundles",
    "Нестандартные пути кеша: удаление запрещено": "backend.err_cache_custom_paths_delete",
    "Нестандартные пути кеша: автоматическая очистка запрещена":
        "backend.err_cache_custom_paths_clear",
    "Небезопасный путь кеша; очистка запрещена": "backend.err_cache_unsafe_path",
    # Line status values returned by the frozen core in plan payloads.
    "готова": "backend.line_ready",
    "недоступно: iPhone сообщил одинаковые данные для двух SIM": "backend.line_duplicate",
    "недоступно: iPhone сообщил противоречивые данные SIM": "backend.line_conflict",
    "недоступно: iPhone сообщил неполные данные SIM": "backend.line_incomplete",
    "IMSI и ICCID": "backend.fields_imsi_iccid",
    # Cache mutation / settings errors from the frozen core.
    "Настройки являются символической ссылкой": "backend.err_settings_symlink",
    "Недопустимый комплект кеша": "backend.err_cache_invalid_set",
    "Небезопасный путь кеша; удаление запрещено": "backend.err_cache_unsafe_delete",
    "Небезопасный путь кеша: символическая ссылка": "backend.err_cache_symlink",
    "Очистить только кеш полных пакетов? Данные восстановления сохраняются. CLEAR": "cache.clear_prompt",
    # Device/operation validation errors from the frozen carrier_app.
    "повреждён встроенный каталог": "backend.err_built_in_catalog_damaged",
    "некорректная контрольная сумма установленного пакета": "backend.err_installed_checksum",
    "наблюдённый профиль SIM не содержит идентификатор и версию": "backend.err_observed_profile_incomplete",
    "для наблюдённого профиля SIM нет записи попытки установки": "backend.err_observed_profile_no_attempt",
    "не удалось сохранить квитанцию проверки этой SIM. Телефон уже изменён, не повторяйте операцию автоматически.": "backend.err_receipt_save_failed",
    "квитанция проверки этой SIM не подтвердилась после сохранения. Телефон уже изменён, не повторяйте операцию автоматически.": "backend.err_receipt_unconfirmed",
    "iPhone не сообщил модель и плату; без этого установка запрещена": "backend.err_device_model_missing",
    "недопустимый путь пакета кеша": "backend.err_cache_path_invalid",
    "пакет кеша не найден": "backend.err_cache_package_missing",
    "метаданные пакета кеша не соответствуют пути": "backend.err_cache_metadata_mismatch",
    "динамический провайдер недоступен": "backend.err_provider_unavailable",
    "недопустимый путь пакета восстановления": "backend.err_recovery_path_invalid",
    "недопустимый путь встроенного пакета": "backend.err_embedded_path_invalid",
    "имя встроенного профиля не совпадает": "backend.err_embedded_name_mismatch",
    "слот восстановления уже содержит другой пакет; откат/очистка не завершены": "backend.err_recovery_slot_occupied",
    "журнал фиксации восстановления содержит недопустимый путь архива": "backend.err_recovery_archive_path_invalid",
    "каталог архива восстановления повреждён или является ссылкой": "backend.err_recovery_archive_dir_damaged",
    "архив восстановления является ссылкой": "backend.err_recovery_archive_symlink",
    "не удалось проверить путь архива восстановления": "backend.err_recovery_archive_path_unverified",
    "архив восстановления находится вне защищённого каталога": "backend.err_recovery_archive_outside",
    "нет подготовленной pending-точки восстановления": "backend.err_pending_recovery_missing",
    "pending-точка восстановления повреждена": "backend.err_pending_recovery_damaged",
    "не удалось прочитать сохранённый исходный профиль": "backend.err_baseline_read_failed",
    "исходный профиль SIM изменился во время подготовки": "backend.err_baseline_changed",
    "обратный пакет находится вне защищённого каталога": "backend.err_reverse_outside",
    "отказ удалить каталог вне кэша пакетов": "backend.err_delete_outside_cache",
    "пакет восстановления изменился после проверки; установка не начата": "backend.err_recovery_changed",
    "кэшированный пакет подготовлен для другой SIM": "backend.err_cached_other_sim",
    "кэшированный пакет не совпадает с выбранным профилем": "backend.err_cached_not_selected",
    "кэшированный пакет не соответствует утверждённому recovery": "backend.err_cached_not_recovery",
    "не удалось подготовить профиль": "backend.err_profile_prepare_failed",
    "данные SIM пока недоступны; телефон не изменён": "backend.err_sim_data_unavailable",
    "неизвестный выбор SIM; телефон не изменён": "backend.err_sim_choice_unknown",
    "iPhone не вернулся по USB до повторной проверки; операция не начата": "backend.err_iphone_not_back",
    "iPhone не разблокирован; пакет восстановления не отправлялся.": "backend.err_iphone_locked_no_reset_send",
    "после подтверждения подключён другой iPhone; установка не выполнялась": "backend.err_other_iphone_confirmed",
    "текущий профиль SIM изменился после подтверждения UPDATE; телефон не изменён": "backend.err_profile_changed_confirmed_update",
    "текущий профиль SIM изменился перед отправкой; пакет не отправлялся": "backend.err_profile_changed_before_send",
    "текущий профиль SIM изменился перед отправкой UPDATE; пакет не отправлялся": "backend.err_profile_changed_before_update_send",
    "текущий профиль SIM изменился перед восстановлением; пакет не отправлялся": "backend.err_profile_changed_before_recovery_send",
    "подготовленный пакет должен содержать обе записи target и prepared_from; отправка запрещена": "backend.err_prepared_requires_both",
    "products должен быть непустым списком ProductType; отправка запрещена": "backend.err_products_empty",
    "hardwares должен быть непустым списком HardwareModel; отправка запрещена": "backend.err_hardwares_empty",
    "target/prepared_from не содержит полной модели, платы, версии и сборки; отправка запрещена": "backend.err_identity_incomplete",
    "подготовленный пакет содержит target/prepared_from без модели/платы/сборки; отправка запрещена": "backend.err_identity_missing",
    "для одновременной привязки нужны две доступные SIM-линии": "backend.err_dual_lines_required",
    "после подтверждения подключён другой iPhone; телефон не изменён": "backend.err_other_iphone_changed",
    "наблюдение CommCenter не запущено": "backend.err_commcenter_not_started",
    "наблюдение CommCenter прервалось перед отправкой": "backend.err_commcenter_interrupted",
    "профиль SIM изменился перед отправкой; RESET не начат": "backend.err_profile_changed_before_reset",
    "iPhone или выбранная SIM изменились перед отправкой": "backend.err_iphone_or_sim_changed",
    "iPhone ответил после перезагрузки, но оставил другие профили — вероятное отклонение или откат версии (запись попытки остаётся pending).": "log.wait_plan_rejected_rollback",
}

_EXPERT_INCOMPATIBLE = re.compile(
    r"^ВНИМАНИЕ: (?P<label>.+?) не содержит настроек для платы (?P<board>\S+) "
    r"\((?P<reason>.*)\); установка продолжена в экспертном режиме как несовместимый профиль\.$")
_EXPERT_POSSIBLE = re.compile(
    r"^ВНИМАНИЕ: (?P<label>.+?): (?P<reason>.*); возможна несовместимость\.$")
_SOURCE_CACHE_EVIDENCE = re.compile(
    r"^кеш: (?P<device>[^·]+?) · плата (?P<board>\S+) · iOS (?P<ios>.+?) \((?P<build>[^)]+)\)$")
_RESET_LINE = re.compile(
    r"^(?P<slot>SIM \d+) · (?P<plmn>\d+|оператор не определён) · сейчас (?P<current>.+?) → (?P<target>.+)$")

_LOG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern))
    for key, pattern in (
        ("log.fetch_catalog_version",
         r"^Получение каталога для iOS (?P<version>\S+) \((?P<build>[^)]+)\)…$"),
        ("log.wait_plan_progress_seen",
         r"^Ожидание iPhone после перезагрузки \(осталось (?P<remaining>\d+) с\): "
         r"сейчас (?P<seen>.+?); ожидается (?P<expected>.+)\.$"),
        ("log.wait_plan_progress",
         r"^Ожидание iPhone после перезагрузки \(осталось (?P<remaining>\d+) с\)…$"),
        ("log.unresolved_reset_attempt",
         r"^на (?P<slot>SIM \d+) прошлый сброс привязки отправлен, но его "
         r"результат не подтверждён: неизвестно, удалила ли iOS пакет\. Пока нет подтверждённого "
         r"сброса, пакет (?P<label>.+?) не отправляется\. Повторный сброс "
         r"\((?:пункт 3|раздел «Сброс привязок»)\) безопасен: "
         r"подтверждённый сброс снимает запрет\. Телефон не изменён$"),
        ("log.unresolved_install_attempt",
         r"^на (?P<slot>SIM \d+) прошлая установка (?P<sent>.+?) не доведена до "
         r"подтверждённого состояния: локальная запись осталась «отправлено, результат "
         r"неизвестен» \(сейчас на SIM: (?P<current>.+?)\)\. Пока нет сохранённого "
         r"подтверждения — квитанции проверки или записи о привязке, — пакет (?P<label>.+?) не "
         r"отправляется: ни тот же самый \(повтор RETRY\), ни другой — без явного подтверждения\. "
         r"Отправка поверх неизвестного результата может удалить привязку\. "
         r"(?:Пункт 4|главный экран, кнопка «Обновить устройство») только читает телефон и "
         r"показывает профили: он ничего не записывает и запрет не снимает\. Совпадение "
         r"текущего профиля с отправленным подтверждением не считается\. Чтобы продолжить, "
         r"выполните сброс \((?:пункт 3|раздел «Сброс привязок»)\): подтверждённый сброс снимает запрет и записывает SIM "
         r"как свободную, либо подтвердите повторную отправку в окне подтверждения\. Телефон не изменён$"),
        ("log.fetch_verify_package", r"^Получение и проверка пакета (?P<label>.+)…$"),
        ("log.package_error", r"^Ошибка (?P<label>.+?): (?P<message>.+)$"),
        ("log.downloads_summary",
         r"^Загрузки: проверено (?P<ok>\d+), ошибок (?P<failed>\d+), обработано "
         r"(?P<done>\d+)/(?P<total>\d+)\.$"),
        ("log.download_verify_variant", r"^Скачивание и проверка варианта (?P<label>.+)$"),
        ("log.install_line", r"^Установка: (?P<slot>SIM \d+) → (?P<label>.+)\.\.\.$"),
        ("log.package_sent_complete",
         r"^(?P<slot>SIM \d+): передача пакета завершена, iPhone ответил «Complete»\.$"),
        ("log.reset_sending", r"^Сброс: (?P<slot>SIM \d+) → отправляю пакет сброса\.\.\.$"),
        ("log.reset_waiting_log", r"^(?P<slot>SIM \d+): ожидание ответа журнала CommCenter…$"),
        ("log.reset_verified_no_native",
         r"^(?P<slot>SIM \d+): журнал iPhone сообщил об удалении привязки; своего профиля "
         r"у этой сети в iOS нет \(сейчас (?P<current>.+)\)\.$"),
        ("log.reset_verified_on_sim",
         r"^(?P<slot>SIM \d+): журнал iPhone сообщил об удалении привязки; на SIM сейчас "
         r"(?P<current>.+)\.$"),
        ("log.reset_not_confirmed",
         r"^(?P<slot>SIM \d+): сейчас (?P<current>.+)\. Журнал iPhone не подтвердил "
         r"удаление привязки\.$"),
        ("log.reset_removed_not_confirmed",
         r"^(?P<slot>SIM \d+): сейчас (?P<current>.+)\. Удаление привязки не подтверждено "
         r"журналом iPhone\.$"),
        ("log.update_available",
         r"^(?P<slot>SIM \d+): (?P<name>\S+) (?P<from>\S+) → (?P<to>\S+); подписанный пакет "
         r"отката найден; функциональность не гарантируется$"),
        ("log.check_previous_release",
         r"^Проверка предыдущего стабильного релиза (?P<ios>\S+) \((?P<build>[^)]+)\)$"),
        ("log.package_local_cache_check", r"^Пакет (?P<label>.+): проверяю локальный кеш…$"),
        ("log.package_download_cdn",
         r"^Пакет (?P<label>.+): скачиваю оригинальный пакет с Apple CDN…$"),
        ("log.package_ready_size",
         r"^Пакет готов: (?P<label>.+?) \((?P<size>\d+) байт, (?P<seconds>[\d.,]+) с\)$"),
        ("log.package_ready", r"^Пакет готов: (?P<label>.+)$"),
        ("log.rollback_not_found",
         r"^(?P<slot>SIM \d+): пакет отката (?P<name>\S+) (?P<version>\S+) не найден; "
         r"установка продолжится без заранее подготовленного пакета отката — штатный профиль "
         r"восстанавливается сбросом привязки \(раздел «Сброс привязок»\)\.$"),
        ("log.rollback_package_prepared",
         r"^(?P<slot>SIM \d+): пакет для отката (?P<name>\S+) (?P<version>\S+) "
         r"подготовлен и проверен\.$"),
        ("log.reverse_package_prepared",
         r"^(?P<slot>SIM \d+): обратный пакет (?P<label>.+) подготовлен\.$"),
        ("log.restore_already_active",
         r"^(?P<slot>SIM \d+): восстановление (?P<label>.+) уже активен; установка не нужна\.$"),
        ("log.profile_already_active",
         r"^(?P<label>.+) уже активен; установка не нужна\.$"),
        ("log.catalog_unavailable", r"^Каталог недоступен: (?P<message>.*)$"),
        ("log.variants_catalog_unavailable", r"^Каталог вариантов недоступен: (?P<message>.*)$"),
        ("log.profile_cache_unavailable", r"^Кеш профилей недоступен: (?P<message>.*)$"),
        ("log.cache_line", r"^Кеш: (?P<message>.*)$"),
        ("log.source_profile_error", r"^Исходный профиль: (?P<message>.*)$"),
        ("log.native_profile_error", r"^Штатный профиль: (?P<message>.*)$"),
        ("log.verified_profiles",
         r"^Проверено профилей: (?P<count>\d+), все подписи Apple в порядке\. "
         r"Телефон не изменён\.$"),
        ("log.package_not_sent", r"^(?P<slot>SIM \d+): пакет не отправлен — (?P<reason>.+)$"),
        ("log.reset_accepted_warning",
         r"^ВНИМАНИЕ: (?P<slot>SIM \d+): iOS приняла пакет сброса\. Так быть не должно — "
         r"возможно, изменилась iOS\. Проверьте результат после перезагрузки\.$"),
        ("log.update_native_active",
         r"^(?P<slot>SIM \d+): активен встроенный профиль, UPDATE не применяется\.?$"),
        ("log.update_sim_unavailable",
         r"^(?P<slot>SIM \d+): SIM недоступна\.?$"),
        ("log.update_binding_unknown",
         r"^(?P<slot>SIM \d+): текущая привязка не определена\.?$"),
        ("log.update_recovery_unreadable",
         r"^(?P<slot>SIM \d+): данные восстановления не читаются: (?P<message>.+)$"),
        ("log.update_recovery_damaged",
         r"^(?P<slot>SIM \d+): незавершённая точка восстановления повреждена \((?P<detail>.+)\)\.?$"),
        ("log.update_recovery_owner_damaged",
         r"^(?P<slot>SIM \d+): метаданные устройства незавершённой точки восстановления повреждены \((?P<detail>.+)\)\.?$"),
        ("log.update_recovery_other_iphone",
         r"^(?P<slot>SIM \d+): незавершённая точка восстановления сохранена на другом iPhone\.?$"),
        ("log.update_telia_disabled",
         r"^(?P<slot>SIM \d+): Telia_dk — UPDATE отключён; исторический донорский пакет сохраняется намеренно\.?$"),
        ("log.update_no_exact_package",
         r"^(?P<slot>SIM \d+): для (?P<name>\S+) нет пакета точной модели/платы/сборки\.?$"),
        ("log.update_old_package_only",
         r"^(?P<slot>SIM \d+): найден только старый пакет (?P<version>\S+)\.?$"),
        ("log.update_version_current",
         r"^(?P<slot>SIM \d+): (?P<name>\S+) (?P<version>\S+): номер версии актуален\.?$"),
        ("log.update_ambiguous_variant",
         r"^(?P<slot>SIM \d+): несколько разных вариантов (?P<name>\S+) (?P<version>\S+); новый пакет неоднозначен\.?$"),
        ("log.update_no_index",
         r"^(?P<slot>SIM \d+): нет проверенного индекса пакетов текущей сборки iOS\.?$"),
        ("log.update_unsupported_ios",
         r"^(?P<slot>SIM \d+): на этом iPhone iOS (?P<version>\S+) \((?P<build>[^)]+)\), "
         r"а установка разрешена только на iOS (?P<target>[^.!]+)\. Доступны чтение и загрузка "
         r"пакетов; телефон не изменён\.?$"),
        ("log.rollback_pending_damaged",
         r"^(?P<slot>SIM \d+): незавершённая точка восстановления повреждена "
         r"\((?P<detail>.+)\); откат запрещён$"),
        ("log.rollback_saved_damaged",
         r"^(?P<slot>SIM \d+): сохранённый пакет восстановления повреждён "
         r"\((?P<detail>.+)\); откат запрещён$"),
        ("log.rollback_other_iphone",
         r"^(?P<slot>SIM \d+): пакет восстановления сохранён на другом iPhone; "
         r"откат на этом устройстве запрещён$"),
        ("log.rollback_baseline_unreadable",
         r"^(?P<slot>SIM \d+): исходный профиль SIM не читается: (?P<message>.+)$"),
        ("log.rollback_no_baseline",
         r"^(?P<slot>SIM \d+): нет исходного baseline; откат запрещён$"),
        ("log.rollback_verify_failed",
         r"^(?P<slot>SIM \d+): пакет восстановления не прошёл проверку до RESET: (?P<message>.+)$"),
        ("log.rollback_already_active",
         r"^(?P<slot>SIM \d+): профиль восстановления уже активен$"),
        ("log.rollback_binding_unreadable",
         r"^(?P<slot>SIM \d+): состояние привязки не читается: (?P<message>.+)$"),
        ("log.rollback_profile_label", r"^восстановление (?P<label>\S+ \S+)$"),
        ("log.change_added", r"^добавлено: (?P<path>.+?) = (?P<value>.+)$"),
        ("log.change_removed", r"^удалено: (?P<path>.+?) \(было (?P<value>.+)\)$"),
        ("log.change_changed", r"^изменено: (?P<path>.+?): (?P<old>.+) → (?P<new>.+)$"),
        ("log.change_unknown", r"^неизвестное функциональное изменение: (?P<detail>.+)$"),
        ("log.change_unclassified",
         r"^неклассифицированное функциональное добавление: (?P<detail>.+)$"),
        ("log.change_regression", r"^регрессия: (?P<detail>.+)$"),
        ("log.update_compare_failed",
         r"^Не удалось сравнить функциональные настройки: (?P<message>.+)$"),
        ("log.expert_downgrade_note",
         r"^понижение версии (?P<name>\S+) (?P<version>\S+) → (?P<to>\S+) "
         r"в экспертном режиме\.$"),
        ("log.expert_reinstall_note",
         r"^повторная установка или замена варианта (?P<name>\S+) (?P<version>\S+) "
         r"в экспертном режиме\.$"),
        ("log.expert_rollback_incompatible_note",
         r"^пакет отката (?P<name>\S+) (?P<version>\S+) не содержит настроек для платы "
         r"(?P<board>\S+) \((?P<reason>.*)\); откат продолжится в экспертном режиме "
         r"как несовместимый профиль\.$"),
        ("log.expert_update_incompatible",
         r"^(?P<name>(?!SIM\b)\S+) (?P<version>\S+): пакет не содержит настроек для платы "
         r"(?P<board>\S+) \((?P<reason>.*)\); обновление продолжится в экспертном режиме "
         r"как несовместимый профиль\.$"),
        ("log.expert_update_possible",
         r"^(?P<name>(?!SIM\b)\S+) (?P<version>\S+): (?P<reason>.*); "
         r"возможна несовместимость\.$"),
        ("log.test_line", r"^Тестовая строка журнала (?P<index>\d+)$"),
        ("backend.err_ambiguous_rollback",
         r"^Несколько разных подписанных копий (?P<identifier>\S+) (?P<version>\S+) "
         r"с одинаковой совместимостью; пакет отката неоднозначен$"),
        ("backend.line_missing",
         r"^недоступно: iPhone не сообщил (?P<fields>.+)$"),
        ("backend.err_cdn_ambiguous_rollback",
         r"^Несколько разных подписанных копий (?P<identifier>\S+) (?P<version>\S+) "
         r"для этой модели/платы; пакет отката неоднозначен$"),
        ("log.rollback_package_cached",
         r"^Пакет отката (?P<identifier>\S+) (?P<version>\S+) найден в кеше этой модели и платы$"),
        ("backend.err_cdn_previous_stable_missing",
         r"^Предыдущий стабильный релиз не найден для (?P<device>\S+) (?P<current_version>\S+) "
         r"\((?P<current_build>[^)]+)\); история AppleDB не содержит более старого stable$"),
        ("backend.err_cdn_previous_index_missing",
         r"^Индекс предыдущего stable (?P<ios>\S+) \((?P<build>[^)]+)\) отсутствует; "
         r"пакет отката (?P<identifier>\S+) (?P<version>\S+) не найден$"),
        ("backend.err_cdn_previous_package_missing",
         r"^Пакет (?P<identifier>\S+) (?P<version>\S+) отсутствует в предыдущем stable "
         r"(?P<ios>\S+) \((?P<build>[^)]+)\) для (?P<device>\S+); обновление этой SIM не начато$"),
        ("backend.err_cdn_verify_incomplete",
         r"^Проверка пакета (?P<identifier>\S+) (?P<version>\S+) в stable (?P<ios>\S+) "
         r"\((?P<build>[^)]+)\) неполна: (?P<errors>.+)$"),
        ("backend.err_cdn_duplicate_copies",
         r"^Несколько разных копий (?P<identifier>\S+) (?P<version>\S+) в stable "
         r"(?P<ios>\S+) \((?P<build>[^)]+)\): (?P<digests>.+)$"),
    )
)


def _translate_reason(reason: str, translator: Translator) -> str:
    for key in _COMPAT_KEYS:
        ru_template = translator.raw(key, "ru")
        if not isinstance(ru_template, str) or not ru_template:
            continue
        match = _compile_placeholder_template(ru_template).fullmatch(reason)
        if match:
            return translator.t(key, **match.groupdict())
    return reason


_RECORD_REASON_KEYS = {
    "не читается": "backend.record_reason_unreadable",
    "повреждён": "backend.record_reason_damaged",
    "не соответствует этой SIM": "backend.record_reason_not_this_sim",
    "содержит неизвестное состояние": "backend.record_reason_unknown_state",
}
_RECORD_MESSAGE_KEYS = (
    "backend.baseline_unreadable",
    "backend.evidence_unreadable",
    "backend.binding_unreadable",
)


def _translate_record_message(body: str, translator: Translator) -> str | None:
    for key in _RECORD_MESSAGE_KEYS:
        ru_template = translator.raw(key, "ru")
        if not isinstance(ru_template, str) or not ru_template:
            continue
        match = _compile_placeholder_template(ru_template).fullmatch(body)
        if match:
            params = match.groupdict()
            reason = params.get("reason", "")
            reason_key = _RECORD_REASON_KEYS.get(reason)
            if reason_key:
                params["reason"] = translator.t(reason_key)
            return translator.t(key, **params)
    return None


_RECOVERY_DETAIL_EXACT = {
    "поле device имеет неверный формат": "backend.recovery_bad_device",
    "пакет восстановления или метаданные являются ссылкой": "backend.recovery_symlink",
    "нет файла метаданных": "backend.recovery_no_metadata",
    "метаданные не читаются": "backend.recovery_unreadable",
    "метаданные повреждены": "backend.recovery_corrupt",
    "метаданные имеют неверный формат": "backend.recovery_bad_metadata",
    "запись относится к другой SIM": "backend.recovery_other_sim",
    "пакет восстановления отсутствует или является ссылкой": "backend.recovery_bundle_missing",
    "пакет восстановления не читается": "backend.recovery_bundle_unreadable",
    "в метаданных нет контрольной суммы": "backend.recovery_no_digest",
    "контрольная сумма пакета не совпадает": "backend.recovery_digest_mismatch",
}


def _translate_recovery_detail(detail: str, translator: Translator) -> str:
    text = str(detail or "")
    if text in _RECOVERY_DETAIL_EXACT:
        return translator.t(_RECOVERY_DETAIL_EXACT[text])
    match = re.fullmatch(r"в поле device нет (.+)", text)
    if match:
        return translator.t("backend.recovery_missing_fields", fields=match.group(1))
    prefix = "метаданные устройства восстановления повреждены: "
    if text.startswith(prefix):
        inner = _translate_recovery_detail(text[len(prefix):], translator)
        return translator.t("backend.recovery_owner_damaged", detail=inner)
    return text


def _translate_source(source: str, translator: Translator) -> str | None:
    match = _SOURCE_CACHE_EVIDENCE.fullmatch(source)
    if match:
        params = match.groupdict()
        ios = params["ios"]
        ios_text = (translator.t("backend.source_ios_missing")
                    if ios.strip().casefold() == "неизвестна" else ios)
        return translator.t(
            "backend.source_cache_full", ios=ios_text, build=params["build"],
            device=params["device"].strip(), hardware=params["board"])
    for key in _SOURCE_TEMPLATE_KEYS:
        ru_template = translator.raw(key, "ru")
        if not isinstance(ru_template, str) or not ru_template:
            continue
        match = _compile_placeholder_template(ru_template).fullmatch(source)
        if match:
            return translator.t(key, **match.groupdict())
    return None


def _warning_entries() -> list[dict]:
    warnings = ru_data().get("warnings")
    if not isinstance(warnings, dict):
        return []
    return [entry for entry in warnings.values() if isinstance(entry, dict)]


def _translate_recommendation_warning(body: str, translator: Translator) -> str | None:
    for entry in _warning_entries():
        target = entry.get(translator.language) or entry.get("en") or entry.get("ru")
        if not isinstance(target, str) or not target:
            continue
        for source_language in ("ru", "en"):
            source = entry.get(source_language)
            if not isinstance(source, str) or not source:
                continue
            match = _compile_placeholder_template(source).fullmatch(body)
            if match:
                params = match.groupdict()
                if translator.language != "ru":
                    return translator.t("log.carrier_specific_note", **params)
                return format_template(target, **params)
    return None


def _translate_native_label(label: str, translator: Translator) -> str:
    suffix = " или новее"
    if label.endswith(suffix):
        base = label[:-len(suffix)]
        return translator.t("backend.native_or_newer", version=base)
    return label


def _translate_reset_target(target: str, translator: Translator) -> str:
    if target == "общий профиль iOS":
        return translator.t("log.reset_target_generic")
    if target == "общие настройки iOS (своего профиля у этой сети в iOS нет)":
        return translator.t("log.reset_target_common")
    prefix = "встроенный профиль iOS "
    if target.startswith(prefix):
        label = _translate_native_label(target[len(prefix):], translator)
        return translator.t("log.reset_target_native", label=label)
    return target


def _translate_locale_template(body: str, translator: Translator) -> str | None:
    for key in _WARNING_TEMPLATE_KEYS + _SOURCE_TEMPLATE_KEYS:
        ru_template = translator.raw(key, "ru")
        if not isinstance(ru_template, str) or not ru_template:
            continue
        match = _compile_placeholder_template(ru_template).fullmatch(body)
        if match:
            params = match.groupdict()
            if "reason" in params:
                params["reason"] = _translate_reason(params["reason"], translator)
            return translator.t(key, **params)
    return None


_RECOVERY_DETAIL_KEYS = {
    "log.update_recovery_damaged", "log.update_recovery_owner_damaged",
    "log.rollback_pending_damaged", "log.rollback_saved_damaged",
}
_RECURSIVE_DETAIL_KEYS = {
    "log.change_unknown", "log.change_unclassified", "log.change_regression",
}
_LABEL_PREFIX = re.compile(r"^(?P<label>[A-Za-z0-9_.\-]+ \S+(?: → \S+)?): (?P<detail>.+)$")


def _translate_body(body: str, translator: Translator) -> str:
    warning = _translate_recommendation_warning(body, translator)
    if warning is not None:
        if translator.language != "ru" and _CYRILLIC.search(warning):
            return translator.t("log.untranslated_message")
        return warning
    rollback_prefix = "План отката содержит блокирующие причины: "
    if body.startswith(rollback_prefix):
        details = body[len(rollback_prefix):]
        parts = []
        for part in details.split("; "):
            translated = _translate_body(part, translator)
            parts.append(translated if translated != part else part)
        return translator.t("backend.err_rollback_blockers", details="; ".join(parts))
    error_match = re.fullmatch(
        r"(?P<kind>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)): (?P<message>.*)", body)
    if error_match:
        inner = error_match.group("message")
        translated_inner = _translate_body(inner, translator)
        if translated_inner != inner:
            return error_match.group("kind") + ": " + translated_inner
    exact = _EXACT_LOG_KEYS.get(body)
    if exact is not None:
        return translator.t(exact)
    record_message = _translate_record_message(body, translator)
    if record_message is not None:
        return record_message
    compat = _translate_reason(body, translator)
    if compat != body:
        return compat
    template = _translate_locale_template(body, translator)
    if template is not None:
        return template
    if body.startswith("Предупреждение: "):
        rest = body[len("Предупреждение: "):]
        translated = _translate_body(rest, translator)
        if translated != rest:
            return translator.t("log.notice_prefix", message=translated)
    match = _EXPERT_INCOMPATIBLE.fullmatch(body)
    if match:
        params = match.groupdict()
        params["reason"] = _translate_reason(params["reason"], translator)
        return translator.t("log.warning_expert_incompatible", **params)
    match = _EXPERT_POSSIBLE.fullmatch(body)
    if match:
        params = match.groupdict()
        params["reason"] = _translate_reason(params["reason"], translator)
        return translator.t("log.warning_expert_possible", **params)
    if body.startswith("ВНИМАНИЕ: "):
        rest = body[len("ВНИМАНИЕ: "):]
        translated = _translate_body(rest, translator)
        if translated != rest:
            return translator.t("log.warning_prefix", message=translated)
    if body.endswith(". Продолжено в экспертном режиме."):
        base = body[:-len(". Продолжено в экспертном режиме.")]
        translated = _translate_body(base, translator)
        if translated != base:
            return f"{translated} {translator.t('log.continued_in_expert_mode')}"
    catalog_match = _CATALOG_LOADED_RE.fullmatch(body)
    if catalog_match:
        prefix = catalog_match.group("prefix") or ""
        return prefix + translator.t("log.catalog_loaded_line", count=catalog_match.group("count"))
    for key, pattern in _DOWNGRADE_PATTERNS:
        downgrade_match = pattern.fullmatch(body)
        if downgrade_match:
            return translator.t(key, **downgrade_match.groupdict())
    if body.startswith("Источник пакета: ") and body.endswith("."):
        source = body[len("Источник пакета: "):-1]
        translated = _translate_source(source, translator)
        if translated is not None:
            return translator.t("log.package_source", source=translated)
    match = _RESET_LINE.fullmatch(body)
    if match:
        params = match.groupdict()
        params["target"] = _translate_reset_target(params["target"], translator)
        return translator.t("log.reset_line", **params)
    for key, pattern in _LOG_PATTERNS:
        match = pattern.fullmatch(body)
        if match:
            params = match.groupdict()
            if "target" in params and params["target"] is not None:
                params["target"] = _translate_reset_target(params["target"], translator)
            if params.get("reason") is not None:
                raw_reason = params["reason"]
                translated_reason = _translate_reason(raw_reason, translator)
                if translated_reason == raw_reason and key == "log.package_not_sent":
                    candidates = [raw_reason]
                    if raw_reason.endswith("."):
                        candidates.append(raw_reason[:-1])
                    for candidate in candidates:
                        translated_candidate = _translate_body(candidate, translator)
                        if translated_candidate != candidate:
                            translated_reason = translated_candidate
                            break
                params["reason"] = translated_reason
            if params.get("message") is not None:
                translated_message = _translate_body(params["message"], translator)
                if translated_message != params["message"]:
                    params["message"] = translated_message
            if params.get("fields") is not None:
                translated_fields = _translate_body(params["fields"], translator)
                if translated_fields != params["fields"]:
                    params["fields"] = translated_fields
            if key in _RECOVERY_DETAIL_KEYS and params.get("detail") is not None:
                params["detail"] = _translate_recovery_detail(params["detail"], translator)
            if key in _RECURSIVE_DETAIL_KEYS and params.get("detail") is not None:
                translated_detail = _translate_body(params["detail"], translator)
                if translated_detail != params["detail"]:
                    params["detail"] = translated_detail
            return translator.t(key, **params)
    match = _LABEL_PREFIX.fullmatch(body)
    if match:
        detail = match.group("detail")
        translated_detail = _translate_body(detail, translator)
        if translated_detail != detail:
            return match.group("label") + ": " + translated_detail
    return body


_CATALOG_LOADED_RE = re.compile(
    r"^(?P<prefix>\d{2}:\d{2}:\d{2}\s+)?Каталог получен:\s*(?P<count>\d+)\s+пакетов\.?$"
)

_RESET_REF_RE = r"(?:\(пункт 3\)|\(раздел «Сброс привязок»\)|раздел «Сброс привязок»)"

_DOWNGRADE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern))
    for key, pattern in (
        (
            "log.downgrade_original_bundle",
            r"^на (?P<slot>SIM \d+) сейчас активен отправленный ранее пакет исходного профиля "
            r"(?P<live>.+?), а (?P<label>.+?) — более старая версия\. iOS может не принять такую "
            r"версию поверх пакета\. Надёжный порядок: сначала выполните сброс "
            + _RESET_REF_RE +
            r" — он удаляет пакет, — затем установите (?P<label_end>.+?)\. Телефон не изменён\.?$",
        ),
        (
            "log.downgrade_installed_bundle",
            r"^на (?P<slot>SIM \d+) сейчас активен ранее установленный пакет "
            r"(?P<live>.+?), а (?P<label>.+?) — более старая версия\. Поверх нашего пакета "
            r"iOS может такую версию не принять: удалить её и включить встроенный профиль "
            r"\(так было на iPhone 15 Pro с Telia_dk 68\.0 поверх Vodafone_ro 73\.0\)\. "
            r"Надёжный порядок: сначала верните исходный профиль "
            + _RESET_REF_RE +
            r", затем установите (?P<label_end>.+?)\. Телефон не изменён\.?$",
        ),
        (
            "log.downgrade_unconfirmed_binding",
            r"^на (?P<slot>SIM \d+) записан отправленный ранее пакет "
            r"(?P<recorded>.+?), а сейчас определяется (?P<live>.+?)\. "
            r"Привязка пакета к SIM не подтверждена, поэтому более старая версия "
            r"(?P<label>.+?) не отправляется\. Порядок: сначала выполните сброс "
            + _RESET_REF_RE +
            r", затем установите (?P<label_end>.+?)\. Телефон не изменён\.?$",
        ),
    )
)


_EN_RECOMMENDATION_HINT_RE = re.compile(
    r"(?:Wi-Fi calling on MTS|MTS gateway|Incoming calls on Beeline|"
    r"on Beeline,\s+internet works with a foreign APN|profile marked\s*★|"
    r"★\s*(?:recommended|conferences|HD voice|5G|VoLTE|network name|SMS))",
    re.IGNORECASE,
)


def _is_en_recommendation_hint(body: str) -> bool:
    return bool(_EN_RECOMMENDATION_HINT_RE.search(body))


from datetime import datetime, timezone


def _format_utc_to_local(when: str) -> str:
    """Convert 'YYYY-MM-DD HH:MM' UTC stamp from core text to local time."""
    text = str(when or "").strip()
    try:
        dt = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        offset = local_dt.utcoffset()
        if offset is None:
            return local_dt.strftime("%Y-%m-%d %H:%M")
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hours, minutes = divmod(abs(total_minutes), 60)
        return f"{local_dt.strftime('%Y-%m-%d %H:%M')} (UTC{sign}{hours:02d}:{minutes:02d})"
    except ValueError:
        return f"{text} UTC" if text else ""


_RETRY_DISPLAY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern))
    for key, pattern in (
        ("log.retry_same_plan_started",
         r"^ВНИМАНИЕ: такой же план уже запускался \((?P<when>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC\) "
         r"и не был подтверждён\.$"),
        ("log.retry_same_plan_started_no_time",
         r"^ВНИМАНИЕ: такой же план уже запускался и не был подтверждён\.$"),
        ("log.retry_last_phase",
         r"^Последний этап: (?P<phase>.+)\.$"),
        ("log.retry_now_on_iphone",
         r"^Сейчас на iPhone:$"),
        ("log.retry_sim_needed",
         r"^(?P<slot>SIM \d+): (?P<current>.+?) \(нужен (?P<needed>.+?)\)$"),
        ("log.retry_only_when_resolved",
         r"^RETRY разрешает повтор только тогда, когда запись этой попытки уже разрешена\.$"),
        ("log.retry_reboot_does_not_clear",
         r"^Сама перезагрузка и совпадение текущего профиля с отправленным запрет не снимают:$"),
        ("log.retry_check_profiles_line",
         r"^(?:ответьте Q|нажмите «Отмена»), проверьте профили "
         r"(?:пунктом 4|главный экран, кнопка «Обновить устройство»), "
         r"при необходимости выполните сброс$"),
        ("log.retry_reset_section_line",
         r"^(?:пунктом 3|раздел «Сброс привязок») — он снимает запрет и записывает SIM как свободную\.$"),
        ("log.retry_prompt_input",
         r"^Для повторной отправки введите RETRY \(или Q\):$"),
    )
)


def _translate_retry_display(body: str, translator: Translator) -> str | None:
    for key, pattern in _RETRY_DISPLAY_PATTERNS:
        match = pattern.fullmatch(body)
        if not match:
            continue
        params = match.groupdict()
        if "when" in params:
            params["when_local"] = _format_utc_to_local(params.pop("when"))
        if "phase" in params:
            phase_en = {
                "перезагрузка выполнена, профили не подтверждены": "reboot completed, profiles unconfirmed",
                "перезагрузка не обнаружена": "reboot not observed",
                "ожидание ручной перезагрузки": "awaiting manual reboot",
                "пакеты отправлены, перезагрузка не выполнена": "packages sent, reboot not performed",
                "проверка пройдена, отправка начата": "preflight passed, transfer started",
                "подтверждён, локальная запись не сохранена": "verified, local state not saved",
            }
            if translator.language != "ru":
                params["phase"] = phase_en.get(params["phase"], params["phase"])
        return translator.t(key, **params)
    return None


def _translate_log_line(line: str, translator: Translator) -> str:
    if not line:
        return line
    stripped = line.lstrip()
    indent = line[:len(line) - len(stripped)]
    body = stripped.rstrip()
    marked = body.startswith("⚠")
    inner = body[1:].lstrip() if marked else body
    retry_text = _translate_retry_display(inner, translator)
    if retry_text is not None:
        if translator.language != "ru" and _CYRILLIC.search(retry_text):
            retry_text = translator.t("log.untranslated_message")
        return indent + ("⚠ " if marked else "") + retry_text
    recommendation_warning = _translate_recommendation_warning(inner, translator)
    if recommendation_warning is not None:
        if translator.language != "ru" and _CYRILLIC.search(recommendation_warning):
            recommendation_warning = translator.t("log.untranslated_message")
        translated = ("⚠ " if marked else "") + recommendation_warning
        return indent + translated if translated != body else line
    if translator.language == "ru":
        return line
    if not _CYRILLIC.search(line):
        if _is_en_recommendation_hint(inner):
            return indent + ("⚠ " if marked else "") + translator.t("log.carrier_specific_note")
        return line
    if marked:
        translated = _translate_body(inner, translator)
        if translated != inner and not _CYRILLIC.search(translated):
            return indent + "⚠ " + translated
        return indent + "⚠ " + translator.t("log.untranslated_message")
    translated = _translate_body(body, translator)
    if translated != body:
        if _CYRILLIC.search(translated):
            return indent + translator.t("log.untranslated_message")
        return indent + translated
    return indent + translator.t("log.untranslated_message")


def translate_log(text: object, translator: Translator | None) -> str:
    """Translate backend/core log text into the active UI language line by line."""
    source = str(text or "")
    if translator is None or not source:
        return source
    pieces: list[str] = []
    for raw in source.splitlines(keepends=True):
        content = raw.rstrip("\r\n")
        ending = raw[len(content):]
        pieces.append(_translate_log_line(content, translator) + ending)
    return "".join(pieces)


def _translate_json_value(value: object, translator: Translator) -> object:
    if isinstance(value, str):
        return translate_log(value, translator)
    if isinstance(value, dict):
        return {key: _translate_json_value(item, translator) for key, item in value.items()}
    if isinstance(value, list):
        return [_translate_json_value(item, translator) for item in value]
    return value


def translate_log_json(text: object, translator: Translator | None) -> str:
    """Translate every string field in structured JSONL saved log records."""
    source = str(text or "")
    if translator is None or not source:
        return source
    pieces: list[str] = []
    for raw in source.splitlines(keepends=True):
        content = raw.rstrip("\r\n")
        ending = raw[len(content):]
        try:
            record = json.loads(content)
        except (ValueError, TypeError):
            pieces.append(translate_log(content, translator) + ending)
            continue
        if not isinstance(record, dict):
            pieces.append(translate_log(content, translator) + ending)
            continue
        translated_record = _translate_json_value(record, translator)
        if translated_record != record:
            rendered = json.dumps(translated_record, ensure_ascii=False, default=str)
            pieces.append(rendered + ending)
        else:
            pieces.append(raw)
    return "".join(pieces)
