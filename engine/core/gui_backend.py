"""Structured GUI adapter for the CarrierSelector 7.0.0 engine.
Only one worker may use an Engine. No CLI output parsing for profile selection.
"""
from __future__ import annotations
import asyncio
import contextlib
from dataclasses import dataclass
import inspect
import os
import re
from pathlib import Path
import shutil
import sys
import tempfile

_BRIDGE_DIR = Path(__file__).resolve().parent.parent / "bridge"
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))
import i18n as ui_i18n


@dataclass(frozen=True)
class Choice:
    identifier: str
    version: str
    path: str


@dataclass(frozen=True)
class OperationOutcome:
    status: str
    message: str
    message_key: str = ""
    message_args: tuple = ()


def operation_outcome(operation, code, transcript, translator=None):
    """Interpret the exact 7.0 core completion contract, never code 0 alone.

    This is presentation only. Unknown or changed output fails closed.
    """
    t = translator.t if translator is not None else None
    lines = [line.strip() for line in ''.join(transcript).splitlines() if line.strip()]
    if code == 0:
        if lines and lines[-1] == 'Отменено; телефон не изменён.':
            message = t('outcome.cancelled_reset') if t else 'Операция отменена. iPhone не изменён.'
            return OperationOutcome('cancelled', message, 'outcome.cancelled_reset')
        if lines and lines[-1] in ('Все выбранные профили уже активны; телефон не изменён.',
                                  'Все выбранные профили уже активны; установка не требуется.'):
            message = t('outcome.unchanged_active') if t else 'Выбранные профили уже активны. Изменений нет.'
            return OperationOutcome('unchanged', message, 'outcome.unchanged_active')
        if lines and lines[-1] == 'Готово.':
            if operation == 'RESET' and any('журнал iPhone сообщил об удалении привязки;' in x for x in lines):
                message = t('outcome.reset_verified') if t else 'Сброс подтверждён: iOS удалила выбранные привязки.'
                return OperationOutcome('verified', message, 'outcome.reset_verified')
            if operation in ('INSTALL', 'UPDATE', 'ROLLBACK') and 'После перезагрузки подтверждены:' in lines:
                keys = {'INSTALL': 'outcome.install_verified',
                        'UPDATE': 'outcome.update_verified',
                        'ROLLBACK': 'outcome.rollback_verified'}
                defaults = {
                    'INSTALL': 'Привязка выполнена. Профили подтверждены после перезагрузки.',
                    'UPDATE': 'Обновление выполнено. Целевые профили подтверждены после перезагрузки.',
                    'ROLLBACK': 'Откат выполнен. Восстановленные профили подтверждены после перезагрузки.',
                }
                text_value = t(keys[operation]) if t else defaults[operation]
                return OperationOutcome('verified', text_value, keys[operation])
    if code == 2:
        reason = next((line for line in reversed(lines)
                       if line and line not in ('Готово.', 'Отменено; телефон не изменён.')), '')
        if reason:
            message = t('outcome.not_complete_details', reason=reason) if t else ('Операция не завершена: ' + reason)
            return OperationOutcome('failed', message, 'outcome.not_complete_details',
                                    (('reason', reason),))
        message = t('outcome.not_complete') if t else 'Операция не завершена. Подробности в журнале.'
        return OperationOutcome('failed', message, 'outcome.not_complete')
    message = (t('outcome.unconfirmed') if t else
               'Результат не подтверждён полностью. Проверьте журнал и текущие профили; не повторяйте отправку автоматически.')
    return OperationOutcome('unconfirmed', message, 'outcome.unconfirmed')


def identity(row):
    return Choice(str(row['identifier']), str(row['version']), str(row['path']))


def update_disabled(identifier: str, version: str) -> bool:
    return identifier == 'com.apple.Telia_dk' and version in ('62.0', '68.0')


def firmware_identity(overview):
    return tuple(str(overview.get(k, '')) for k in ('udid', 'product', 'hardware', 'version', 'build'))


def slot_map(core, overview):
    out = {}
    for line in overview.get('lines', []):
        slot = str(line.get('slot', ''))
        if slot not in ('kOne', 'kTwo') or slot in out:
            raise core.BuildError('Неоднозначные SIM-слоты; операции запрещены')
        out[slot] = line
    return out


def gui_message(value):
    """Translate old console navigation in display text only, not commands."""
    names = {3: 'Сброс привязок', 4: 'Пакеты'}
    value = str(value).replace('ответьте Q', 'нажмите «Отмена»')
    return re.sub(r'\bпункт(?:ом|а|е|у)?\s+([347])\b',
                  lambda m: ('резервный механизм восстановления (через поддержку)' if m[1]=='7' else ('главный экран, кнопка «Обновить устройство»' if m[1]=='4' else f'раздел «{names[int(m[1])]}»')), value, flags=re.IGNORECASE)


def older_note(row, rows, translator=None):
    version = lambda r: tuple(int(x) for x in re.findall(r'(?<=\.)\d+|^\d+', str(r['version'])))
    try:
        older = any(str(other['identifier']) == str(row['identifier']) and
                    version(other) > version(row) for other in rows)
    except (ValueError, KeyError):
        older = False
    if not (older or row.get('legacy')):
        return ''
    key = str(row.get('key', ''))
    curated = (not row.get('cdn') and not row.get('cached') and not row.get('cache_override')
               and bool(key) and not key.startswith('catalog-')
               and not key.startswith('cache-'))
    tested = row.get('tested') is True or (curated and 'tested' not in row)
    if translator is not None:
        return translator.t('backend.older_tested' if tested else 'backend.older')
    return 'Проверенная старая версия' if tested else 'Старая версия'


def _board_short(value):
    return re.sub(r'AP$', '', str(value or ''), flags=re.IGNORECASE)


def _path_root(path):
    text = str(path or '')
    return text.split('/', 1)[0] if '/' in text else ''


def _root_board(root):
    if not root:
        return ''
    suffix = str(root).rsplit('-', 1)[-1]
    return suffix.upper() if re.fullmatch(r'[a-z]\d+[a-z]*', suffix, flags=re.IGNORECASE) else ''


def row_source_metadata(row, overview, catalog=None, translator=None):
    """Describe where a catalog/cache row comes from, including its source iOS."""
    cache = row.get('cache') if isinstance(row.get('cache'), dict) else {}
    cdn = row.get('cdn') if isinstance(row.get('cdn'), dict) else {}
    path = str(row.get('path') or '')
    root = _path_root(path)
    cached = bool(row.get('cached') or row.get('cache_override'))
    t = translator.t if translator is not None else None
    if translator is None:
        # Stable Russian default for core tests/callers.
        if cached:
            source_ios = str(cache.get('source_ios') or row.get('ios') or '')
            source_build = str(cache.get('build') or row.get('build') or '')
            device = str(cache.get('device') or '')
            hardware = str(cache.get('hardware') or '')
            source = str(row.get('source') or '')
            if not source:
                parts = [f'iOS {source_ios}' if source_ios else 'iOS не указана']
                if source_build:
                    parts.append(f'сборка {source_build}')
                if device:
                    parts.append(device)
                if hardware:
                    parts.append(f'плата {hardware}')
                source = 'кеш: ' + ' · '.join(parts)
            elif source_ios and f'iOS {source_ios}' not in source:
                source = f'{source} · iOS {source_ios}'
            short = 'кеш ' + (f'iOS {source_ios}' if source_ios else (source_build or 'iOS ?'))
            if hardware:
                short += f' · {hardware}'
            elif device:
                short += f' · {device}'
            return {'origin': 'cache', 'source': source, 'short': short,
                    'ios': source_ios, 'build': source_build}
        if cdn:
            source_ios = str(row.get('ios') or cdn.get('index_ios') or cdn.get('ios_version') or '')
            source_build = str(row.get('build') or cdn.get('build') or '')
            device = str(cdn.get('device') or '')
            hardware = str(cdn.get('hardware') or '')
            if overview and device:
                current_build = str(overview.get('build') or '')
                current_board = _board_short(overview.get('hardware')).casefold()
                native = (device.casefold() == str(overview.get('product') or '').casefold()
                          and (not source_build or source_build == current_build)
                          and (not hardware or hardware.casefold() == current_board))
                if native:
                    if not source_ios:
                        source_ios = str(overview.get('version') or '')
                    if not source_build:
                        source_build = current_build
            parts = [f'iOS {source_ios}' if source_ios else 'iOS не указана']
            if source_build:
                parts.append(f'сборка {source_build}')
            if device:
                parts.append(device)
            if hardware:
                parts.append(f'плата {hardware.upper()}')
            source = 'динамический каталог · ' + ' · '.join(parts)
            short = f'iOS {source_ios}' if source_ios else 'iOS ?'
            if source_build:
                short += f' · {source_build}'
            if hardware:
                short += f' · {hardware.upper()}'
            elif device:
                short += f' · {device}'
            return {'origin': 'dynamic', 'source': source, 'short': short,
                    'ios': source_ios, 'build': source_build}
        source_ios = str(row.get('ios') or '')
        source_build = str(row.get('build') or '')
        if not source_ios and isinstance(catalog, dict) and root:
            roots = catalog.get('root_ios')
            if isinstance(roots, dict):
                for prefix, release in sorted(roots.items(), key=lambda item: len(str(item[0])), reverse=True):
                    if root.startswith(str(prefix)):
                        source_ios = str(release)
                        break
        board = _root_board(root)
        if not (source_ios or board or root):
            return {'origin': 'embedded', 'source': '', 'short': '', 'ios': '', 'build': source_build}
        parts = [f'iOS {source_ios}' if source_ios else 'iOS не указана']
        if board:
            parts.append(f'плата {board}')
        elif root:
            parts.append(f'каталог {root}')
        source = 'встроенный каталог · ' + ' · '.join(parts)
        short = f'iOS {source_ios}' if source_ios else 'iOS ?'
        if board:
            short += f' · {board}'
        elif root:
            short += f' · {root}'
        return {'origin': 'embedded', 'source': source, 'short': short,
                'ios': source_ios, 'build': source_build}

    def ios_text(value):
        return f'iOS {value}' if value else t('backend.source_ios_missing')

    if cached:
        source_ios = str(cache.get('source_ios') or row.get('ios') or '')
        source_build = str(cache.get('build') or row.get('build') or '')
        device = str(cache.get('device') or '')
        hardware = str(cache.get('hardware') or '')
        parts = [ios_text(source_ios)]
        if source_build:
            parts.append(t('backend.label_build') + ' ' + source_build)
        if device:
            parts.append(device)
        if hardware:
            parts.append(t('backend.label_board') + ' ' + hardware)
        source = t('backend.label_cache') + ': ' + ' · '.join(parts)
        if hardware:
            short = t('backend.source_cache_short', ios=source_ios or '?', board=hardware)
        elif device:
            short = t('backend.source_cache_short', ios=source_ios or '?', board=device)
        else:
            short = t('backend.source_cache_short', ios=source_ios or '?', board=source_build or '?')
        return {'origin': 'cache', 'source': source, 'short': short,
                'ios': source_ios, 'build': source_build}
    if cdn:
        source_ios = str(row.get('ios') or cdn.get('index_ios') or cdn.get('ios_version') or '')
        source_build = str(row.get('build') or cdn.get('build') or '')
        device = str(cdn.get('device') or '')
        hardware = str(cdn.get('hardware') or '')
        if overview and device:
            current_build = str(overview.get('build') or '')
            current_board = _board_short(overview.get('hardware')).casefold()
            native = (device.casefold() == str(overview.get('product') or '').casefold()
                      and (not source_build or source_build == current_build)
                      and (not hardware or hardware.casefold() == current_board))
            if native:
                if not source_ios:
                    source_ios = str(overview.get('version') or '')
                if not source_build:
                    source_build = current_build
        parts = [ios_text(source_ios)]
        if source_build:
            parts.append(t('backend.label_build') + ' ' + source_build)
        if device:
            parts.append(device)
        if hardware:
            parts.append(t('backend.label_board') + ' ' + hardware.upper())
        source = t('backend.label_dynamic') + ' · ' + ' · '.join(parts)
        short = ios_text(source_ios)
        if source_build:
            short += ' · ' + source_build
        if hardware:
            short += ' · ' + hardware.upper()
        elif device:
            short += ' · ' + device
        return {'origin': 'dynamic', 'source': source, 'short': short,
                'ios': source_ios, 'build': source_build}
    source_ios = str(row.get('ios') or '')
    source_build = str(row.get('build') or '')
    if not source_ios and isinstance(catalog, dict) and root:
        roots = catalog.get('root_ios')
        if isinstance(roots, dict):
            for prefix, release in sorted(roots.items(), key=lambda item: len(str(item[0])), reverse=True):
                if root.startswith(str(prefix)):
                    source_ios = str(release)
                    break
    board = _root_board(root)
    if not (source_ios or board or root):
        return {'origin': 'embedded', 'source': '', 'short': '', 'ios': '', 'build': source_build}
    parts = [ios_text(source_ios)]
    if board:
        parts.append(t('backend.label_board') + ' ' + board)
    elif root:
        parts.append(t('backend.label_catalog') + ' ' + root)
    source = t('backend.label_embedded') + ' · ' + ' · '.join(parts)
    short = ios_text(source_ios or '?')
    if board:
        short += ' · ' + board
    elif root:
        short += ' · ' + root
    return {'origin': 'embedded', 'source': source, 'short': short,
            'ios': source_ios, 'build': source_build}


def dedupe_source_warning(warning, source_ios, source_build, translator=None):
    """Keep the warning but do not repeat the source iOS/build already in the note."""
    text = str(warning).strip()
    phrase = translator.t('backend.source_this') if translator is not None else 'из этого источника'
    language = translator.language if translator is not None else 'ru'
    if source_ios:
        if language == 'en':
            text = re.sub(r'\bfrom iOS\s+' + re.escape(source_ios) + r'(?:\s*\([^)]*\))?', phrase, text)
        elif language == 'zh-Hans':
            text = re.sub(r'来自 iOS\s+' + re.escape(source_ios) + r'(?:（[^）]*）)?', phrase, text)
        else:
            text = re.sub(r'\bиз iOS\s+' + re.escape(source_ios) + r'(?:\s*\([^)]*\))?', phrase, text)
    if source_build:
        if language == 'en':
            text = re.sub(r'\bfrom build\s+' + re.escape(source_build), phrase, text)
        elif language == 'zh-Hans':
            text = re.sub(r'来自构建\s+' + re.escape(source_build), phrase, text)
        else:
            text = re.sub(r'\bиз сборки\s+' + re.escape(source_build), phrase, text)
    return text


def _localize_line_status(value, translator):
    text = str(value or '')
    if translator is None or translator.language == 'ru' or not text:
        return text
    if text == 'готова':
        return translator.t('backend.line_ready')
    if text == 'недоступно: iPhone сообщил одинаковые данные для двух SIM':
        return translator.t('backend.line_duplicate')
    if text == 'недоступно: iPhone сообщил противоречивые данные SIM':
        return translator.t('backend.line_conflict')
    if text == 'недоступно: iPhone сообщил неполные данные SIM':
        return translator.t('backend.line_incomplete')
    prefix = 'недоступно: iPhone не сообщил '
    if text.startswith(prefix):
        fields = text[len(prefix):]
        if fields == 'IMSI и ICCID':
            fields = translator.t('backend.fields_imsi_iccid')
        return translator.t('backend.line_missing', fields=fields)
    return text


def line_status_key(value):
    """Language-independent key for a SIM status, for UI summary retranslation."""
    text = str(value or '')
    exact = {
        'готова': 'backend.line_ready',
        'недоступно: iPhone сообщил одинаковые данные для двух SIM': 'backend.line_duplicate',
        'недоступно: iPhone сообщил противоречивые данные SIM': 'backend.line_conflict',
        'недоступно: iPhone сообщил неполные данные SIM': 'backend.line_incomplete',
    }
    if text in exact:
        return exact[text], {}
    prefix = 'недоступно: iPhone не сообщил '
    if text.startswith(prefix):
        return 'backend.line_missing', {'fields': text[len(prefix):]}
    return '', {}


def _localize_compatibility(value, translator):
    text = str(value or '')
    if translator is None or translator.language == 'ru' or not text:
        return text
    if text == 'плата iPhone не определена':
        return translator.t('backend.compat_no_board')
    if text == 'общие настройки; отдельного override платы нет':
        return translator.t('backend.compat_other_override')
    if text == 'общие настройки; override только для других плат':
        return translator.t('backend.compat_other_boards')
    if text == 'общий профиль; плата не перечислена в справочном списке Apple':
        return translator.t('backend.compat_advisory')
    if text == 'общий профиль; плата не перечислена в справочном списке':
        return translator.t('backend.compat_advisory_short')
    if text == 'универсальные общие настройки':
        return translator.t('backend.compat_universal')
    match = re.fullmatch(r'точные настройки (.+)', text)
    if match:
        return translator.t('backend.compat_exact', board=match.group(1))
    return text


def _localize_source_warning(value, translator):
    text = str(value or '').strip()
    if translator is None or translator.language == 'ru' or not text:
        return text
    match = re.fullmatch(
        r'Пакет из iOS (.+?); текущая iOS (.+?)( \([^)]*\))? — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_source_ios', source_ios=match.group(1),
                            current_ios=match.group(2), build=match.group(3) or '')
    match = re.fullmatch(
        r'Пакет из сборки (.+?); текущая сборка (.+?) — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_source_build', source_build=match.group(1),
                            current_build=match.group(2))
    return text


def _localize_cache_warning(value, translator):
    text = str(value or '').strip()
    if translator is None or translator.language == 'ru' or not text:
        return text
    match = re.fullmatch(
        r'Кеш: пакет из iOS (.+?) \((.+?)\), текущая iOS (.+?) \((.+?)\) — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_cache_ios', source_ios=match.group(1),
                            build=match.group(2), current_ios=match.group(3),
                            current_build=match.group(4))
    match = re.fullmatch(
        r'Кеш: пакет из сборки (.+?), текущая сборка (.+?) — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_cache_build', build=match.group(1),
                            current_build=match.group(2))
    match = re.fullmatch(
        r'Кеш: пакет скачан для (.+?), текущий iPhone (.+?) — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_cache_device', device=match.group(1),
                            product=match.group(2))
    match = re.fullmatch(
        r'Кеш: пакет для платы (.+?), текущая плата (.+?) — возможна несовместимость\.', text)
    if match:
        return translator.t('backend.warn_cache_board', board=match.group(1),
                            current_board=match.group(2))
    match = re.fullmatch(r'Несовместимость с платой: (.+?)\.', text)
    if match:
        reason = _localize_compatibility(match.group(1), translator)
        return translator.t('backend.warn_unsuitable', reason=reason)
    match = re.fullmatch(r'Совместимость: (.+?)\.', text)
    if match:
        reason = _localize_compatibility(match.group(1), translator)
        return translator.t('backend.warn_advisory', reason=reason)
    return text


def _localize_cache_note(value, translator):
    text = str(value or '')
    if translator is None or translator.language == 'ru' or not text:
        return text
    parts = text.split('; ')
    out = []
    for part in parts:
        if part == 'Индекс отсутствует':
            out.append(translator.t('cache.note_index_missing'))
        elif part == 'Все записи на диске':
            out.append(translator.t('cache.note_all_on_disk'))
        elif part == 'Не все записи на диске':
            out.append(translator.t('cache.note_not_all_on_disk'))
        elif part == 'Ошибка локального индекса':
            out.append(translator.t('cache.note_local_index_error'))
        else:
            match = re.fullmatch(r'вне индекса: (\d+)', part)
            if match:
                out.append(translator.t('cache.note_extra_off_index', count=match.group(1)))
                continue
            match = re.fullmatch(r'неполных: (\d+)', part)
            if match:
                out.append(translator.t('cache.note_incomplete', count=match.group(1)))
                continue
            out.append(part)
    return '; '.join(out)


class BatchBundleFetcher:
    """One exact firmware, one reader at a time; original validation is unchanged.

    Scoped to a bulk download under the existing operation lock. Each cache put
    still verifies the Apple signature and hashes independently. No cross-board
    reader reuse, background network task or increase of the transfer budget.
    """
    def __init__(self, target):
        from carrier_cdn.util import board_component
        self.key = (target['product'], target['build'], target['version'], board_component(target['hardware']))
        self.urls = None
        self.ota_urls = ()
        self.image = None
        self.remote = None
        self.url = None

    def close(self):
        if self.image is not None:
            self.image._segment.cache_clear()
        self.image = None
        if self.remote is not None:
            self.remote.close()
        self.remote = None
        self.url = None
        from carrier_cdn import ota
        ota.clear_archive_cache()

    def __call__(self, *, device, build, version, bundle, identifier, hardware, offline=False):
        from carrier_cdn import ipsw
        from carrier_cdn.util import board_component, require
        require(not offline, 'Bundle is not cached and network is disabled')
        require((device, build, version, board_component(hardware)) == self.key,
                'Batch firmware identity mismatch')
        if self.urls is None:
            firmware = ipsw.Discovery().find(device, build, version, offline=False)
            urls, ota_urls = ipsw.firmware_sources(
                firmware, device=device, version=version, build=build)
            self.urls = tuple(urls)
            self.ota_urls = tuple(ota_urls)
        errors = []
        urls = list(self.urls)
        if self.url in urls:
            urls.remove(self.url)
            urls.insert(0, self.url)
        for url in urls:
            reused = self.image is not None and self.url == url
            for attempt in range(2 if reused else 1):
                directory = None
                try:
                    if self.image is None or self.url != url:
                        self.close()
                        self.remote, manifest, info = ipsw._remote_and_manifest(url, device, hardware, build, version)
                        self.image = ipsw.AEAImage(self.remote, info, manifest)
                        self.url = url
                    directory = Path(tempfile.mkdtemp(prefix='cs-cdn-'))
                    # extract_bundle retains the original path, file-size and
                    # authenticated AEA/APFS checks.
                    return self.image.extract_bundle(bundle, directory / bundle)
                except Exception as exc:
                    if directory is not None:
                        shutil.rmtree(directory, ignore_errors=True)
                    self.close()
                    errors.append(str(exc))
                    # A batch may use its per-reader transfer budget. Reopen a
                    # fresh verified image, without increasing the budget.
                    if not (reused and attempt == 0 and str(exc) == 'IPSW transfer budget exceeded'):
                        break
        if self.ota_urls:
            from carrier_cdn import ota
            for url in self.ota_urls:
                try:
                    return ota.fetch_bundle_ota(
                        url, device=device, hardware=hardware, build=build,
                        version=version, bundle=bundle, identifier=identifier,
                        offline=offline,
                    )
                except Exception as exc:
                    errors.append(str(exc))
        raise ipsw.DynamicError('All firmware URLs failed: ' + ' | '.join(errors))


@contextlib.contextmanager
def batch_bundle_fetcher(provider, target):
    from carrier_cdn.provider import DynamicProvider
    from carrier_cdn.ipsw import fetch_bundle
    if not isinstance(provider, DynamicProvider) or provider.offline or (provider.fetcher is not None and provider.fetcher is not fetch_bundle):
        yield
        return
    original = provider.fetcher
    batch = BatchBundleFetcher(target)
    provider.fetcher = batch
    try:
        yield
    finally:
        provider.fetcher = original
        batch.close()


class Engine:
    def __init__(self, core=None, language='ru', translator=None):
        if core is None:
            import carrier_app as core
        self.core = core
        self.catalog = core.load_catalog()
        self.snapshot = None
        self.last_read_usb_id = None
        self.rows = []
        self.dynamic_rows = []
        self._catalog_dirty = False
        self._expert_cache_key = None
        self._expert_cache_rows = None
        self._expert_cached_rows = None
        self.expert_mode = False
        self.translator = translator or ui_i18n.Translator(language)
        self.language = self.translator.language
        self.preset_mode = 'auto'
        self.emit = lambda text: None
        self.ask = lambda prompt, transcript: False
        self.transcript = []

    def set_language(self, language):
        code = ui_i18n.canonical_language(language) or ui_i18n.map_language_tag(language)
        self.language = code
        self.translator.set_language(code)
        return code

    def set_preset_mode(self, mode):
        if mode not in ('auto', 'universal', 'ru'):
            raise self.core.BuildError('Недопустимый режим пресета')
        self.preset_mode = mode
        return mode

    def _preset_data(self, name='ru'):
        loader = getattr(self.core, 'load_preset', None)
        if callable(loader):
            try:
                value = loader(name)
                if isinstance(value, dict):
                    return value
            except Exception:
                pass
        value = getattr(self.core, 'RU_PRESET', None)
        return value if isinstance(value, dict) else None

    def _build_plan_locale_kwargs(self, fn=None):
        fn = fn or getattr(self.core, 'build_plan', None)
        if not callable(fn):
            return {}
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            return {}
        if 'language' in params or any(p.kind == inspect.Parameter.VAR_KEYWORD
                                       for p in params.values()):
            return {'language': self.language, 'preset': self._preset_data('ru'),
                    'preset_mode': self.preset_mode}
        return {}

    def _preset_matches_line(self, line, preset):
        fn = getattr(self.core, 'preset_matches_line', None)
        if callable(fn):
            try:
                return bool(fn(line, preset))
            except Exception:
                pass
        mcc = str(line.get('mcc', '')).strip()
        return bool(mcc) and mcc in {str(item) for item in (preset.get('mcc') or [])}

    def active_preset_id(self, lines=None, overview=None):
        if self.preset_mode == 'universal':
            return ''
        preset = self._preset_data('ru')
        if not isinstance(preset, dict) or int(preset.get('schema', 0) or 0) < 1:
            return ''
        if self.preset_mode == 'ru':
            return str(preset.get('id') or 'ru')
        pairs = []
        if isinstance(overview, dict):
            pairs = list(overview.get('lines') or [])
        elif lines is not None:
            pairs = list(lines)
        elif self.snapshot is not None:
            try:
                pairs = list(slot_map(self.core, self.snapshot).values())
            except Exception:
                pairs = []
        for line in pairs:
            if isinstance(line, dict) and self._preset_matches_line(line, preset):
                return str(preset.get('id') or 'ru')
        return ''

    def preset_payload(self, lines=None, overview=None):
        active = self.active_preset_id(lines=lines, overview=overview)
        preset = self._preset_data('ru') if active else None
        return (active,
                ui_i18n.apn_help_text(preset, self.language, bool(active), self.translator),
                ui_i18n.apn_state(preset, self.language, bool(active), self.translator))

    def decorate_preset_fields(self, data):
        lines_obj = data.get('lines') if isinstance(data, dict) else None
        if isinstance(lines_obj, dict):
            lines = [value for value in lines_obj.values() if isinstance(value, dict)]
        elif isinstance(lines_obj, list):
            lines = [value for value in lines_obj if isinstance(value, dict)]
        else:
            lines = None
        active, help_text, apn = self.preset_payload(lines=lines)
        data['preset_mode'] = self.preset_mode
        data['preset_active'] = active
        data['apn_help'] = help_text
        data['apn'] = apn
        return data

    def _operator_name(self, line, preset=None):
        fn = getattr(self.core, 'operator_name', None)
        if not callable(fn):
            return None
        if preset is None and self.language == 'ru':
            try:
                return fn(line)
            except Exception:
                return None
        try:
            if preset is not None:
                return fn(line, language=self.language, preset=preset)
            return fn(line, language=self.language)
        except TypeError:
            try:
                return fn(line)
            except Exception:
                return None

    def _cache_label(self, kind):
        keys = {
            'checked': 'backend.cache_checked', 'bundled': 'backend.cache_bundled',
            'not_loaded': 'backend.cache_not_loaded', 'error': 'backend.cache_check_error',
            'in_cache': 'backend.cache_verified_in_cache',
        }
        return self.translator.t(keys[kind])

    def set_expert_mode(self, enabled):
        self.expert_mode = bool(enabled)
        self._catalog_dirty = True
        self._expert_cache_key = None
        self._expert_cache_rows = None
        self._expert_cached_rows = None

    @contextlib.contextmanager
    def callbacks(self, emit, ask):
        c = self.core
        self.emit, self.ask, self.transcript = emit, ask, []
        absent = object()
        original = {key: getattr(c, key, absent) for key in ('print', 'input')}
        def output(*args, sep=' ', end='\n', **kwargs):
            value = gui_message(c.scrub(sep.join(map(str, args)) + end))
            self.transcript.append(value)
            emit(value)
        def confirm(prompt=''):
            # Never invent a reply or grant RETRY / legacy recovery automatically.
            word = next((w for w in ('FOREIGN','INSTALL','RESTORE','RESET','RETRY','YES','CLEAR','DOWNLOAD')
                         if re.search(r'(?<![A-Z])'+w+r'(?![A-Z])', prompt)), None)
            if word is None:
                raise c.BuildError('Неизвестный запрос подтверждения ядра; действие остановлено')
            approved = ask(gui_message(c.scrub(prompt)), ''.join(self.transcript)[-12000:])
            return word if approved else ''
        c.print, c.input = output, confirm
        try:
            yield
        finally:
            for k, old in original.items():
                if old is absent:
                    delattr(c, k)
                else:
                    setattr(c, k, old)

    def read(self):
        overview = asyncio.run(self.core.read_states())
        self.core.require_model(overview)
        if not overview.get('udid') or not overview.get('build') or not overview.get('version'):
            raise self.core.BuildError('Не получена точная идентичность устройства/прошивки')
        slot_map(self.core, overview)
        return overview

    def _checked_snapshot(self):
        if self.snapshot is None:
            raise self.core.BuildError('Сначала прочитайте подключённый iPhone')
        now = self.read()
        if firmware_identity(now) != firmware_identity(self.snapshot):
            raise self.core.BuildError('Устройство или прошивка изменились. Обновите список')
        old, fresh = slot_map(self.core, self.snapshot), slot_map(self.core, now)
        for slot in old.keys() | fresh.keys():
            if slot not in old or slot not in fresh:
                raise self.core.BuildError('Состав SIM изменился. Обновите список')
            if self.core.valid_line(old[slot]) != self.core.valid_line(fresh[slot]):
                raise self.core.BuildError('Доступность SIM изменилась. Обновите список')
            if self.core.valid_line(old[slot]) and self.core.selector_digest(old[slot]) != self.core.selector_digest(fresh[slot]):
                raise self.core.BuildError('SIM изменилась. Обновите список')
            if any(old[slot].get(k) != fresh[slot].get(k) for k in ('bundle_identifier','bundle_version','mcc','mnc')):
                raise self.core.BuildError('Текущий профиль или оператор изменился. Обновите список')
        return now

    def _profiles(self, overview):
        c = self.core
        family = c.matching_family(self.catalog, overview)
        return c.profiles_for(self.catalog, family, overview)

    def _expert_profile_rows(self, overview):
        c = self.core
        try:
            family = c.matching_family(self.catalog, overview)
            rows = c.profiles_for(self.catalog, family, overview, all_variants=True)
            return [row for row in (rows or []) if isinstance(row, dict)]
        except TypeError:
            return self._profiles(overview)
        except Exception as exc:
            explain = getattr(c, "explain_error", lambda value: str(value))
            self.emit("Каталог вариантов недоступен: " + c.scrub(explain(exc)) + "\n")
            return self._profiles(overview)

    def _cached_profiles(self, overview, *, all_variants=False):
        helper = getattr(self.core, "cached_profiles", None)
        if not callable(helper):
            return []
        try:
            family = self.core.matching_family(self.catalog, overview)
        except Exception:
            family = None
        try:
            rows = helper(overview, family, catalog=self.catalog,
                          all_variants=all_variants)
        except Exception as exc:
            explain = getattr(self.core, "explain_error", lambda value: str(value))
            self.emit("Кеш профилей недоступен: " + self.core.scrub(explain(exc)) + "\n")
            return []
        return [row for row in (rows or []) if isinstance(row, dict)]

    def _find_expert_update_source_bundle(self, provider, identifier, version, overview, *,
                                           progress=None):
        """Resolve a verified rollback donor from embedded/cached variants in expert mode.

        The stock scoped cache lookup is tied to this exact device and board and
        the fallback only checks the immediately preceding stable release.  Expert
        UPDATE can start from a package installed from the embedded catalog or
        from another board's cache; choose the best verified compatible variant
        for this iPhone, and refuse only if two different best variants tie.
        """
        from carrier_cdn.cache import validate_bundle
        from carrier_semantics import bundle_digest
        c = self.core
        by_digest = {}
        sources = []
        try:
            sources.extend(self._expert_profile_rows(overview))
        except Exception:
            pass
        try:
            sources.extend(self._cached_profiles(overview, all_variants=True))
        except Exception:
            pass
        for row in sources:
            if not isinstance(row, dict):
                continue
            if (str(row.get("identifier")) != identifier
                    or str(row.get("version")) != version):
                continue
            path_text = str(row.get("path") or "")
            if not path_text:
                continue
            try:
                path = c.bundle_path(path_text)
                validate_bundle(path, identifier, version)
                digest = bundle_digest(path)
                score, _reason = c.profile_compatibility(path, overview)
                previous = by_digest.get(digest)
                if previous is None or score > previous[0]:
                    by_digest[digest] = (score, path)
            except Exception:
                continue
        if by_digest:
            best_score = max(entry[0] for entry in by_digest.values())
            best = [entry for entry in by_digest.values() if entry[0] == best_score]
            if len(best) != 1:
                raise c.BuildError(
                    f"Несколько разных подписанных копий {identifier} {version} "
                    "с одинаковой совместимостью; пакет отката неоднозначен")
            path = best[0][1]
            if progress:
                progress(f"Пакет отката {identifier} {version} найден среди проверенных "
                         "встроенных/кешированных вариантов")
            return path
        return provider.find_update_source_bundle(identifier, version, overview,
                                                 progress=progress, expert=True)

    def _row_available(self, row):
        if self.expert_mode and (row.get("cached") or row.get("cache_override")):
            return True
        if not isinstance(row.get("cdn"), dict):
            return True
        try:
            return self.cache_status(row) in (self._cache_label('checked'), self._cache_label('in_cache'))
        except Exception:
            return False

    def _rows_with_cache(self, overview, profiles):
        if not self.expert_mode:
            return list(self.core.offered_profiles(profiles)), []
        key = firmware_identity(overview)
        if (self._expert_cache_key == key and self._expert_cache_rows is not None
                and self._expert_cached_rows is not None):
            return list(self._expert_cache_rows), list(self._expert_cached_rows)
        merged = list(self._expert_profile_rows(overview))
        merged.extend(self._cached_profiles(overview, all_variants=True))
        cached = [row for row in merged if row.get("cached")]
        self._expert_cache_key = key
        self._expert_cache_rows = merged
        self._expert_cached_rows = cached
        return list(merged), list(cached)

    def _lookup_profiles(self, profiles, cached_rows):
        """One available, best-compatible candidate per carrier identity.

        A cached package must beat an uncached dynamic catalog row for offline
        rollback, but an available compatible built-in row must not be replaced
        by a cached package with an incompatible board score.
        """
        best = {}
        order = []
        for row in list(profiles) + list(cached_rows):
            if not isinstance(row, dict):
                continue
            key = (str(row.get("identifier")), str(row.get("version")))
            try:
                score = int(row.get("compatibility_score", 0) or 0)
            except (TypeError, ValueError):
                score = 0
            rank = (self._row_available(row), score)
            if key not in best:
                best[key] = (rank, row)
                order.append(key)
            elif rank > best[key][0]:
                best[key] = (rank, row)
        return [best[key][1] for key in order]

    def refresh(self):
        self.last_read_usb_id = None
        self.snapshot = None
        self.rows = []
        self.dynamic_rows = []
        self._catalog_dirty = False
        self._expert_cache_key = None
        self._expert_cache_rows = None
        self._expert_cached_rows = None
        with self.core.device_operation_lock():
            self.emit('Чтение данных iPhone и SIM…\n')
            overview = self.read()
            self.last_read_usb_id = str(overview['udid'])
            self.core.log_overview(overview)
            try:
                return self._refresh_catalog(overview)
            except Exception as exc:
                self.snapshot = None; self.rows = []; self.dynamic_rows = []
                self.emit('Каталог недоступен: '+self.core.scrub(exc)+'\n')
                return self.device_view(overview, self.core.scrub(exc))

    def _load_catalog_rows(self, overview):
        profiles = self._profiles(overview)
        if self.expert_mode:
            rows, _cached_rows = self._rows_with_cache(overview, profiles)
        else:
            rows = self.core.offered_profiles(profiles)
        # profiles_for deduplicates by identifier/version. Use the full
        # dynamic index, including hidden/incompatible rows, for cache totals.
        dynamic_rows = []
        cdn = self.core._cdn_integration()
        if cdn is not None and cdn.enabled() and cdn.last_error() is None:
            provider = cdn.provider()
            if provider.index_for(str(overview['product']), str(overview['build']), str(overview['hardware'])) is not None:
                dynamic_rows = provider.profiles(overview)
        self.rows = rows
        self.dynamic_rows = dynamic_rows
        self._catalog_dirty = False

    def _refresh_catalog(self, overview):
        self.emit(f"Получение каталога для iOS {overview['version']} ({overview['build']})…\n")
        self._load_catalog_rows(overview)
        self.snapshot = overview
        try:
            self.emit('Проверка кеша и рекомендаций для обнаруженных SIM…\n')
            return self.view()
        except Exception:
            self.snapshot = None; self.rows = []; self.dynamic_rows = []
            raise

    def cache_status(self, row):
        if self.expert_mode and (row.get("cached") or row.get("cache_override")):
            return self._cache_label('checked')
        if not isinstance(row.get('cdn'), dict):
            return self._cache_label('bundled')
        provider = self.core._cdn_integration().provider()
        try:
            return (self._cache_label('checked')
                    if provider.cached_bundle(str(row['path'])) is not None
                    else self._cache_label('not_loaded'))
        except Exception as exc:
            self.emit('Кеш: '+self.core.scrub(exc)+'\n')
            return self._cache_label('error')

    def device_view(self, overview, warning=''):
        c = self.core
        lines = {}
        slots = slot_map(c, overview)
        active = self.active_preset_id(overview=overview)
        preset = self._preset_data('ru') if active else None
        for slot, line in slots.items():
            operator = self._operator_name(line, preset) or str(line.get('mcc',''))+'-'+str(line.get('mnc',''))
            status = c.line_status(line)
            status_key, status_fields = line_status_key(status)
            lines[slot] = {
                'operator': operator,
                'profile': c.carrier_name(line), 'version': str(line.get('bundle_version','')),
                'mcc': str(line.get('mcc','')), 'mnc': str(line.get('mnc','')),
                'usable': c.valid_line(line),
                'status': _localize_line_status(status, self.translator),
                'status_key': status_key,
                'status_fields': status_fields,
            }
        data = {'device':{k:str(overview.get(k,'')) for k in ('product','hardware','version','build')},
                'lines':lines, 'rows':[], 'cache_summary':None, 'warning':warning,
                'catalog_ready':False}
        return self.decorate_preset_fields(data)

    def view(self):
        if self.snapshot is None:
            raise self.core.BuildError('Нет актуальных данных iPhone')
        if self._catalog_dirty:
            self._load_catalog_rows(self.snapshot)
        c = self.core
        overview = self.snapshot
        base = self.device_view(overview)
        slots = slot_map(c, overview)
        lines = base['lines']
        active = self.active_preset_id(overview=overview)
        preset = self._preset_data('ru') if active else None
        for slot, line in slots.items():
            if not lines[slot]['usable']:
                continue
            lines[slot]['native_profile'] = self.translator.t('backend.native_unknown_catalog')
            # A saved original is evidence about the previous state, not the
            # native profile of the currently installed firmware.
            try:
                load = getattr(c, 'load_baseline', None)
                original = load(line) if load else None
                if original:
                    lines[slot]['baseline_profile'] = (str(original['bundle_identifier']).removeprefix('com.apple.')+' '+str(original['bundle_version']))
            except Exception as exc:
                self.emit('Исходный профиль: '+c.scrub(exc)+'\n')
            try:
                native = c.native_profile(self.catalog, line)
                if native is not None:
                    identifier = str(native['identifier'])
                    version = c.native_firmware_version(line, identifier)
                    suffix = (' ' + self.translator.t('backend.native_or_newer', version=str(version))
                              if version else ' ' + self.translator.t('backend.native_version_unknown'))
                    lines[slot]['native_profile'] = identifier.removeprefix('com.apple.') + suffix
            except Exception as exc:
                self.emit('Штатный профиль: '+c.scrub(exc)+'\n')
        rec = {}
        for slot, line in slots.items():
            if not lines[slot]['usable']:
                rec[slot] = {}
                continue
            fn = getattr(c, 'recommended_rows', None)
            if not callable(fn):
                rec[slot] = {}
                continue
            if self.language != 'ru':
                pairs = []
            elif not hasattr(c, 'RU_PRESET'):
                pairs = fn(self.rows, line)
            elif self.preset_mode == 'universal' or preset is None:
                pairs = []
            else:
                pairs = fn(self.rows, line, language=self.language,
                           preset=preset, preset_mode=self.preset_mode)
            rec[slot] = {identity(row): note for row, note in pairs}
        display = []
        statuses = {identity(r): self.cache_status(r) for r in self.dynamic_rows}
        cache_summary = self.count_cache(statuses.values()) if self.dynamic_rows else None
        for row in self.rows:
            key = identity(row)
            notes = {}
            cache = statuses[key] if key in statuses else self.cache_status(row)
            source_info = row_source_metadata(row, overview, self.catalog, translator=self.translator)
            source = source_info['source']
            source_short = source_info['short']
            source_ios = source_info['ios']
            source_build = source_info['build']
            compatibility = _localize_compatibility(str(row.get('compatibility') or ''), self.translator)
            localized_cache_warnings = [
                _localize_cache_warning(w, self.translator)
                for w in (row.get('cache_warnings') or []) if str(w).strip()]
            for slot, line in slots.items():
                text = []
                if source:
                    text.append(self.translator.t('backend.source_colon_prefix') + source)
                if key in rec[slot]:
                    text.append('★ ' + str(rec[slot][key]))
                if c.is_active_row(row, line):
                    text.append(self.translator.t('backend.active'))
                note = older_note(row, self.rows, self.translator)
                if note:
                    text.append(note)
                if compatibility:
                    text.append(compatibility)
                if cache in (self._cache_label('checked'), self._cache_label('bundled')) and c.valid_line(line):
                    try:
                        is_mts = False
                        if preset is not None:
                            oid_fn = getattr(c, 'operator_id', None)
                            if callable(oid_fn):
                                is_mts = oid_fn(line, preset) == 'mts'
                            else:
                                is_mts = bool(c.is_mts_russia(line))
                        if is_mts and c.mts_wifi_calling(row, line):
                            text.append(self.translator.t('backend.wifi_calling_mts'))
                        warn_fn = getattr(c, 'profile_warnings', None)
                        if callable(warn_fn):
                            if hasattr(c, 'RU_PRESET'):
                                warnings = warn_fn(row, line, language=self.language,
                                                   preset=preset, preset_mode=self.preset_mode)
                            else:
                                warnings = warn_fn(row, line)
                            text.extend(warnings)
                    except Exception as exc:
                        text.append(self.translator.t('backend.warnings_unchecked'))
                        self.emit(c.scrub(exc)+'\n')
                for warning in localized_cache_warnings:
                    warning_text = dedupe_source_warning(warning, source_ios, source_build, self.translator)
                    if warning_text:
                        text.append('⚠ ' + warning_text)
                if self.expert_mode and not row.get("cached"):
                    source_warnings = getattr(c, "source_compatibility_warnings", None)
                    if callable(source_warnings):
                        for warning in source_warnings(row, line):
                            warning = _localize_source_warning(warning, self.translator)
                            warning_text = dedupe_source_warning(warning, source_ios, source_build, self.translator)
                            if warning_text:
                                text.append('⚠ ' + warning_text)
                notes[slot] = ' · '.join(dict.fromkeys(text))
            identifier = str(row['identifier']).removeprefix('com.apple.')
            region = identifier.rsplit('_', 1)[-1].upper() if '_' in identifier else '—'
            label = str(row['label'])
            if self.expert_mode and row.get("cached") and source:
                label = f"{label} · {source}"
            display.append({'choice':key,'label':label,'identifier':identifier,'country':region,'version':key.version,
                            'cache':cache,'notes':notes,'recommended':tuple(s for s in rec if key in rec[s]),
                            'compatibility':compatibility,
                            'cached':bool(row.get('cached') or row.get('cache_override')),
                            'cache_warning':' '.join(localized_cache_warnings),
                            'source':source,
                            'source_short':source_short,
                            'source_ios':source_ios,
                            'source_build':source_build})
        cdn = c._cdn_integration()
        err = cdn.last_error() if cdn is not None else None
        result = dict(base, rows=display, cache_summary=cache_summary,
                      warning=c.scrub(err) if err else '', catalog_ready=True)
        result.update(preset_mode=self.preset_mode, preset_active=active)
        active_preset, help_text, apn = self.preset_payload(overview=overview)
        result['apn_help'] = help_text
        result['apn'] = apn
        return result

    def _selected(self, now, slots):
        mapped = slot_map(self.core, now)
        selected = []
        for slot in slots:
            line = mapped.get(slot)
            if line is None or not self.core.valid_line(line):
                raise self.core.BuildError('Выбранная SIM недоступна')
            selected.append(line)
        if not selected:
            raise self.core.BuildError('Не выбрана ни одна SIM')
        return selected

    def update_binding_plan(self):
        """Propose signed profiles, with a verified rollback donor.

        Stock mode proposes only newer versions and keeps the historical
        Telia_dk UPDATE exclusion. Expert mode also permits updates to an
        older or same version and historical Telia_dk with explicit warnings.
        Semantic differences are informational; technical verification and
        recovery availability remain mandatory. The phone does not expose a
        digest of its installed bundle, so never claim a byte-for-byte match
        against the phone itself.
        """
        from carrier_cdn import integration
        from carrier_cdn.cache import validate_bundle
        from carrier_cdn.util import board_component
        from carrier_semantics import bundle_digest, compare_bundles
        c = self.core
        with c.device_operation_lock():
            overview = self.read()
            if (self.snapshot is not None
                    and firmware_identity(overview) != firmware_identity(self.snapshot)):
                raise c.BuildError('Устройство или прошивка изменились после чтения. Обновите список')
            updates, blockers, no_update, warnings = [], [], [], []
            def report(line, result, reason):
                text = f"{c.slot_label(line.get('slot'))}: {reason}"
                if result == 'blocked': blockers.append(text)
                elif result == 'unchanged': no_update.append(text)
                self.emit(text + '\n')
                # Preserve the reason in the ordinary disk journal as well.
                logger = getattr(c, 'log', None)
                if logger:
                    logger('update_check', slot=str(line.get('slot', '')), result=result,
                           identifier=str(line.get('bundle_identifier', '')),
                           version=str(line.get('bundle_version', '')), reason=text)
            try:
                if self.expert_mode:
                    c.require_supported_ios(overview, expert=True)
                else:
                    c.require_supported_ios(overview)
                provider = integration.provider()
                # Raw exact-build rows retain variants which profiles_for()
                # may deduplicate. Do not silently use a stale/static index.
                all_rows = provider.profiles(overview)
                if not all_rows:
                    raise c.BuildError('нет проверенного индекса пакетов текущей сборки iOS')
                board = board_component(overview['hardware'])
            except Exception as exc:
                for line in slot_map(c, overview).values():
                    report(line, 'blocked', c.explain_error(exc))
                if not blockers: blockers.append(c.explain_error(exc))
                return {'updates': [], 'blockers': blockers, 'no_update': []}
            lines = slot_map(c, overview)
            if not lines:
                blockers.append('Не обнаружено SIM для проверки обновлений')
            for line in lines.values():
                identifier = str(line.get('bundle_identifier', ''))
                version = str(line.get('bundle_version', ''))
                name = identifier.removeprefix('com.apple.')
                if not c.valid_line(line):
                    report(line, 'blocked', 'SIM недоступна'); continue
                if not identifier or not version:
                    report(line, 'blocked', 'текущая привязка не определена'); continue
                # An unfinished previous send/RESET must never be reported as
                # "no update needed", even when the phone shows the native
                # profile right now.
                try:
                    c.refuse_unresolved_attempt(line, 'обновление')
                except Exception as exc:
                    report(line, 'blocked', c.explain_error(exc)); continue
                # A pending recovery point is reused by UPDATE on this phone;
                # it must belong to this iPhone and be readable.
                try:
                    pending_state, pending_record, pending_reason = c.pending_recovery_bundle_state(line)
                except Exception as exc:
                    report(line, 'blocked', 'данные восстановления не читаются: ' + c.explain_error(exc)); continue
                if pending_state == 'damaged':
                    report(line, 'blocked', f'незавершённая точка восстановления повреждена ({pending_reason})'); continue
                if pending_record is not None:
                    owner_state, owner, owner_reason = c.recovery_owner(pending_record)
                    if owner_state == 'damaged':
                        report(line, 'blocked', f'метаданные устройства незавершённой точки восстановления повреждены ({owner_reason})'); continue
                    if owner_state == 'valid' and not self._device_owner_matches(c, owner, overview):
                        report(line, 'blocked', 'незавершённая точка восстановления сохранена на другом iPhone'); continue
                try:
                    native = c.native_profile(self.catalog, line)
                    if (native is not None and str(native.get('identifier')) == identifier
                            and str(native.get('version')) == version):
                        report(line, 'unchanged', 'активен встроенный профиль, UPDATE не применяется'); continue
                    expert_notes = []
                    if update_disabled(identifier, version):
                        if not self.expert_mode:
                            report(line, 'blocked', 'Telia_dk — UPDATE отключён; исторический донорский пакет сохраняется намеренно'); continue
                        expert_notes.append(
                            'Предупреждение: UPDATE для исторического пакета Telia_dk ранее был '
                            'отключён; продолжено в экспертном режиме.')
                    candidates = [row for row in all_rows
                                  if str(row.get('identifier')) == identifier
                                  and isinstance(row.get('cdn'), dict)
                                  and (self.expert_mode or (
                                      int(row.get('compatibility_score', 0)) >= 400
                                      and str(row['cdn'].get('device')) == str(overview['product'])
                                      and board_component(row['cdn'].get('hardware', '')) == board
                                      and str(row['cdn'].get('build')) == str(overview['build'])))]
                    if not candidates:
                        report(line, 'blocked', f'для {name} нет пакета точной модели/платы/сборки'); continue
                    candidates.sort(key=lambda row: c.version_tuple(row.get('version')), reverse=True)
                    cversion = str(candidates[0].get('version', ''))
                    current_key = c.version_tuple(version)
                    candidate_key = c.version_tuple(cversion)
                    if candidate_key < current_key:
                        if not self.expert_mode:
                            report(line, 'blocked', f'найден только старый пакет {cversion}'); continue
                        expert_notes.append(
                            f'Предупреждение: понижение версии {name} {version} → {cversion} '
                            'в экспертном режиме.')
                    elif candidate_key == current_key:
                        if not self.expert_mode:
                            report(line, 'unchanged', f'{name} {version}: номер версии актуален'); continue
                        expert_notes.append(
                            f'Предупреждение: повторная установка или замена варианта '
                            f'{name} {version} в экспертном режиме.')
                    # A fresh state has no saved original baseline yet; the
                    # update records the active profile before it builds the
                    # forward/recovery plan (update_binding_apply).
                    line_with_device = dict(line, product=overview['product'], hardware=overview['hardware'],
                                            version=overview['version'], build=overview['build'])
                    verified = []
                    for row in candidates:
                        if str(row.get('version')) != cversion: continue
                        self.emit(f"Скачивание и проверка варианта {row.get('label', cversion)}\n")
                        path = provider.materialize(row)
                        validate_bundle(path, identifier, cversion)
                        if self.expert_mode:
                            c.install_compatibility(row, line_with_device, expert=True)
                        else:
                            c.require_suitable(row, line_with_device)
                        verified.append((bundle_digest(path), row, path))
                    candidate_digests = {digest: (row, path) for digest, row, path in verified}
                    if len(candidate_digests) != 1:
                        report(line, 'blocked', f'несколько разных вариантов {name} {cversion}; новый пакет неоднозначен'); continue
                    candidate_digest, (candidate, cdir) = next(iter(candidate_digests.items()))
                    c.refuse_unresolved_attempt(line_with_device, candidate.get('label'))
                    progress = lambda text: self.emit(text+'\n')
                    if self.expert_mode:
                        current = self._find_expert_update_source_bundle(
                            provider, identifier, version, overview, progress=progress)
                    else:
                        current = provider.find_update_source_bundle(
                            identifier, version, overview, progress=progress, expert=False)
                    validate_bundle(current, identifier, version)
                    current_score, current_reason = c.profile_compatibility(current, line_with_device)
                    compatibility_notes = []
                    if current_score == c.UNSUITABLE_SCORE:
                        if not self.expert_mode:
                            raise c.BuildError('пакет отката не подходит для платы iPhone')
                        compatibility_notes.append(
                            f"Предупреждение: пакет отката {name} {version} не содержит настроек "
                            f"для платы {board or '?'} ({current_reason}); "
                            "откат продолжится в экспертном режиме как несовместимый профиль.")
                    current_digest = bundle_digest(current)
                    # No semantic gate: the user decides whether the changes
                    # in APN/IMS/etc. are acceptable. A comparison failure
                    # also cannot prove functional incompatibility.
                    try:
                        comparison = compare_bundles(current, cdir, board)
                        changes = list(comparison.get('changes', []))
                        changes += ['Предупреждение: ' + text for text in comparison.get('blockers', [])]
                    except Exception as exc:
                        changes = ['Не удалось сравнить функциональные настройки: ' + c.explain_error(exc)]
                    changes += expert_notes + compatibility_notes
                    if self.expert_mode:
                        warnings.extend(
                            f"{name} {version} → {cversion}: {text.removeprefix('Предупреждение: ')}"
                            for text in expert_notes)
                        new_score, new_reason = c.profile_compatibility(cdir, line_with_device)
                        if new_score == c.UNSUITABLE_SCORE:
                            warnings.append(
                                f"{name} {cversion}: пакет не содержит настроек для платы "
                                f"{board or '?'} ({new_reason}); "
                                "обновление продолжится в экспертном режиме как несовместимый профиль.")
                        elif new_score == 150:
                            warnings.append(
                                f"{name} {cversion}: {new_reason}; возможна несовместимость.")
                        source_warnings = getattr(c, "source_compatibility_warnings", None)
                        if callable(source_warnings):
                            warnings.extend(f"{name} {cversion}: {text}"
                                            for text in source_warnings(candidate, line_with_device))
                    candidate = dict(candidate, package_digest=candidate_digest, source_digest=current_digest)
                    updates.append({'slot': line.get('slot'), 'line': line, 'profile': candidate,
                                    'current': current, 'candidate': cdir, 'current_digest': current_digest,
                                    'candidate_digest': candidate_digest, 'version': cversion, 'changes': changes,
                                    'same_version_content_change': False})
                    report(line, 'available', f'{name} {version} → {cversion}; подписанный пакет отката найден; функциональность не гарантируется')
                except Exception as exc:
                    report(line, 'blocked', f'{name} {version}: {c.explain_error(exc)}')
            if updates:
                warnings.append('Обновление на ваш страх и риск. Возможны изменения интернета, звонков, VoLTE, VoWiFi, SMS и USSD. iOS может отказать в установке или откате. iPhone сообщает название и версию, но не хеш установленного пакета.')
            if any('beta' in str(item.get('profile', {}).get('channel', '')).casefold() for item in updates):
                warnings.append('Beta-пакет: технические проверки пройдены, но канал экспериментальный')
            return {'updates': updates, 'blockers': blockers, 'no_update': no_update, 'warnings': warnings,
                    'overview': {key: overview.get(key) for key in ('udid','product','hardware','version','build')}}

    def update_binding_apply(self, plan):
        """Prepare forward and rollback packages before any device write."""
        from carrier_cdn.cache import validate_bundle
        from carrier_semantics import bundle_digest
        c = self.core
        if not plan.get('updates'):
            raise c.BuildError('План обновления не подтверждён: нет доступных обновлений')
        expected = plan.get('overview') or {}
        with c.device_operation_lock():
            now = self.read()
            if firmware_identity(now) != tuple(str(expected.get(k, '')) for k in ('udid','product','hardware','version','build')):
                raise c.BuildError('Устройство или прошивка изменились после проверки; обновление не начато')
            current_slots = slot_map(c, now)
            chosen, selected, before_bindings = [], {}, {}
            for item in plan['updates']:
                old = item.get('line') or {}
                slot = item.get('slot')
                current_line = current_slots.get(slot)
                if (slot in selected or current_line is None or not c.valid_line(current_line)
                        or any(str(current_line.get(k)) != str(old.get(k)) for k in ('bundle_identifier','bundle_version','mcc','mnc'))
                        or c.selector_digest(current_line) != c.selector_digest(old)):
                    raise c.BuildError('Текущая привязка/профиль SIM изменились после проверки; обновление не начато')
                profile = item['profile']
                identifier, version = str(old['bundle_identifier']), str(old['bundle_version'])
                if (str(profile.get('identifier')) != identifier
                        or (not self.expert_mode and (
                            update_disabled(identifier, version)
                            or c.version_tuple(profile.get('version')) <= c.version_tuple(version)))):
                    raise c.BuildError('План не содержит более новой версии этой привязки')
                if (not item.get('current_digest') or not item.get('candidate_digest')
                        or item['current_digest'] != bundle_digest(item['current'])
                        or item['candidate_digest'] != bundle_digest(item['candidate'])
                        or profile.get('package_digest') != item['candidate_digest']):
                    raise c.BuildError('Пакет изменился после утверждения плана; обновление не начато')
                validate_bundle(item['current'], identifier, version)
                validate_bundle(item['candidate'], identifier, str(profile['version']))
                c.refuse_unresolved_attempt(current_line, profile.get('label'))
                before_bindings[slot] = c.load_binding(current_line)
                # Never remove a previous unresolved recovery point to make a
                # new update possible. A same-source pending point may be reused.
                pending_state, pending, pending_reason = c.pending_recovery_bundle_state(current_line)
                if pending_state == 'damaged':
                    raise c.BuildError(f"{c.slot_label(slot)}: незавершённая точка восстановления повреждена ({pending_reason}); обновление не начато")
                if pending:
                    owner_state, owner, owner_reason = c.recovery_owner(pending)
                    if owner_state == 'damaged':
                        raise c.BuildError(f"{c.slot_label(slot)}: метаданные устройства незавершённой точки восстановления повреждены ({owner_reason}); обновление не начато")
                    if owner_state == 'valid' and not self._device_owner_matches(c, owner, now):
                        raise c.BuildError(f"{c.slot_label(slot)}: незавершённая точка восстановления сохранена на другом iPhone; обновление не начато")
                if pending and (pending.get('digest') != item['current_digest']
                                or pending.get('identifier') != identifier or pending.get('version') != version):
                    raise c.BuildError('Существует незавершённая точка восстановления; обновление не начато')
                chosen.append(current_line)
                selected[slot] = profile
            # A fresh state may have no saved original profile for this SIM.
            # The current bundle is preserved as pending recovery below, so
            # record the active profile as the original baseline now; an
            # existing baseline is never replaced.
            for line in chosen:
                try:
                    existing_baseline = c.load_baseline(line)
                except Exception as exc:
                    raise c.BuildError(
                        f"{c.slot_label(line.get('slot'))}: исходный профиль SIM не читается: "
                        f"{c.explain_error(exc)}; обновление не начато")
                if existing_baseline is not None:
                    continue
                record = dict(line, product=now['product'], hardware=now['hardware'],
                              version=now['version'], build=now['build'])
                if now.get('udid'):
                    record['udid'] = now['udid']
                try:
                    saved = c.remember_baseline(record, allow_current=True,
                                                allow_legacy_prompt=False)
                except Exception as exc:
                    raise c.BuildError(
                        f"{c.slot_label(line.get('slot'))}: не удалось сохранить исходный профиль: "
                        f"{c.explain_error(exc)}; обновление не начато")
                if saved is None:
                    raise c.BuildError(
                        f"{c.slot_label(line.get('slot'))}: не удалось сохранить исходный профиль; "
                        "обновление не начато")
            # Every selected donor is explicit and already verified. Do not
            # re-resolve the historical native baseline from today's catalog.
            built = c.build_plan([], chosen, selected, allow_legacy_prompt=False,
                                 preserve_baseline=True, exact_active=True,
                                 expert=self.expert_mode,
                                 **self._build_plan_locale_kwargs(c.build_plan))
            if not built or len(built) != len(chosen):
                raise c.BuildError('Не удалось подготовить все выбранные обновления; телефон не изменён')
            # Preparation of the forward plan succeeded; baseline is unchanged.
            # Preserve the old active recovery; publish a separate pending
            # donor and build a signed SIM-specific rollback IPCC before send.
            created = []
            try:
                for item, line in zip(plan['updates'], chosen):
                    slot = item['slot']
                    profile = selected[slot]
                    identifier, version = str(line['bundle_identifier']), str(line['bundle_version'])
                    if not c.load_pending_recovery_bundle(line):
                        created.append(line)
                    relative = c.save_recovery_bundle(
                        line, item['current'], identifier, version, pending=True,
                        metadata={'device':dict(expected), 'selector':c.selector_digest(line),
                                  'source':{'identifier':identifier,'version':version},
                                  'target':{'identifier':str(profile['identifier']),'version':str(profile['version'])},
                                  'origin':str(profile.get('path','')),
                                  'compatibility':str(profile.get('compatibility',''))})
                    saved = c.load_pending_recovery_bundle(line)
                    if not saved or saved.get('digest') != item['current_digest'] or saved.get('path') != relative:
                        raise c.BuildError('Подготовленный пакет отката не соответствует утверждённому')
                    rollback = {'key':'recovery-'+c.selector_digest(line)[:12], 'path':relative,
                                'identifier':identifier, 'version':version, 'label':f'{identifier} {version}',
                                'legacy':False, 'channel':'stable', 'package_digest':item['current_digest']}
                    if self.expert_mode:
                        c.install_compatibility(rollback, line, expert=True)
                    else:
                        c.require_suitable(rollback, line)
                    validate_bundle(c.bundle_path(relative), identifier, version)
                    prepared = c.prepare_package(rollback, line)
                    manifest = c.load_manifest(prepared)
                    c.check_state(line, manifest, 'forward')
                    if self.expert_mode:
                        c._require_manifest_target(manifest, line, required=True, expert=True)
                    else:
                        c._require_manifest_target(manifest, line, required=True)
                    entry = c.package_entry_for(manifest, 'forward')
                    if (str(entry.get('bundle_identifier')) != identifier
                            or str(entry.get('bundle_version')) != version):
                        raise c.BuildError(f"{c.slot_label(slot)}: подготовленный пакет восстановления не совпадает с recovery; обновление не начато")
                    c.inspect_package(prepared, 'forward', manifest)
                    self.emit(f"{c.slot_label(slot)}: пакет для отката {identifier.removeprefix('com.apple.')} {version} подготовлен и проверен.\n")
            except BaseException:
                # Only discard pending points created by this invocation, and
                # only while no device write has started. Keep older points.
                for line in created:
                    c.discard_recovery_pending(line)
                raise
            if self.expert_mode:
                code = asyncio.run(c.execute_plan(
                    built, remember_original=True, operation='update-bindings',
                    preserve_baseline=True, expert=True))
            else:
                code = asyncio.run(c.execute_plan(
                    built, remember_original=True, operation='update-bindings',
                    preserve_baseline=True))
            if code == 0:
                # The core also returns zero on cancellation. Promote only
                # after it saved a new verified binding for the target.
                confirmed = []
                for item, line in zip(plan['updates'], chosen):
                    slot = item['slot']; binding = c.load_binding(line) or {}
                    profile = selected[slot]; identity = binding.get('identity') or {}
                    if (binding.get('status') == c.BINDING_BOUND and binding.get('reason') == 'install-verified'
                            and binding.get('attempt') != (before_bindings[slot] or {}).get('attempt')
                            and str(identity.get('bundle_identifier')) == str(profile['identifier'])
                            and str(identity.get('bundle_version')) == str(profile['version'])
                            and str(binding.get('package_digest') or '') == str(profile.get('package_digest') or '')):
                        confirmed.append(line)
                if len(confirmed) == len(chosen):
                    for line in confirmed: c.commit_recovery_bundle(line)
                elif not confirmed and all(c.load_binding(line) == before_bindings[line['slot']] for line in chosen):
                    for line in created: c.discard_recovery_pending(line)
                else:
                    getattr(c, 'print', print)('Результат UPDATE не подтверждён полностью; pending recovery сохранён.')
                    return 3
            # Partial/unconfirmed writes retain pending points for recovery.
            return code

    def _confirmed_reset_for_recovery(self, line, recovery, overview):
        """Resume only an evidenced RESET on the same recovery target.

        A native-looking profile alone is not proof of deletion. The core's
        durable unbound record must still be current and must belong to this
        physical iPhone, and the live profile must match native.
        """
        c = self.core
        device = recovery.get('device')
        stable = ('udid', 'product', 'hardware')
        if not isinstance(device, dict) or not all(device.get(k) and overview.get(k)
                for k in stable):
            return None
        # Compare the physical phone, not the iOS release: a RESET confirmed
        # before an iOS upgrade is still valid on the same device. The durable
        # binding record carries the same UDID/model/board proof.
        if any(str(device.get(k)) != str(overview.get(k)) for k in stable):
            return None
        proof = c.device_proof(overview)
        binding = c.load_binding(line) or {}
        # restore_binding changes the reason to send-not-started after a
        # proven pre-transfer failure, but preserves the unbound status
        # and attempt of the confirmed RESET. Older RC5 records use it too.
        if (binding.get('status') != c.BINDING_UNBOUND
                or binding.get('reason') not in ('reset-confirmed', 'send-not-started')
                or not binding.get('attempt')
                or not proof or str(binding.get('device_proof') or '') != proof):
            return None
        native = c.native_profile(self.catalog, line)
        if native is not None:
            # When iOS has a built-in profile for this SIM, the live profile
            # must be exactly that profile.
            if (not native.get('identifier') or not native.get('version')
                    or str(native['identifier']) != str(line.get('bundle_identifier'))
                    or str(native['version']) != str(line.get('bundle_version'))):
                return None
        # No built-in profile in iOS for this SIM (the core judges such a RESET
        # by the iPhone log alone): the durable confirmed-unbound record is the
        # evidence, so an evidenced RESET is not repeated.
        return str(binding['attempt'])

    def rollback_binding_plan(self):
        """Return exact recovery packages without touching a phone."""
        c = self.core
        with c.device_operation_lock():
            overview = self.read()
            if (self.snapshot is not None
                    and firmware_identity(overview) != firmware_identity(self.snapshot)):
                raise c.BuildError('Устройство или прошивка изменились после чтения. Обновите список')
            updates, blockers, no_rollback = [], [], []
            for line in slot_map(c, overview).values():
                slot = c.slot_label(line.get('slot'))
                if not c.valid_line(line):
                    blockers.append(f"{slot}: SIM недоступна")
                    continue
                try:
                    pending_state, pending, pending_reason = c.pending_recovery_bundle_state(line)
                    active_state, active, active_reason = c.recovery_bundle_state(line)
                except Exception as exc:
                    blockers.append(f"{slot}: данные восстановления не читаются: {c.explain_error(exc)}")
                    continue
                # A damaged generation is NOT an absent one: silently falling
                # back would offer the wrong package after an interrupted UPDATE.
                if pending_state == 'damaged':
                    blockers.append(f"{slot}: незавершённая точка восстановления повреждена ({pending_reason}); откат запрещён")
                    continue
                if pending is None and active_state == 'damaged':
                    blockers.append(f"{slot}: сохранённый пакет восстановления повреждён ({active_reason}); откат запрещён")
                    continue
                # Pending is the exact pre-update package for an operation that
                # has not been confirmed; otherwise active is the last confirmed
                # pre-update package. Their version normally differs from the
                # version currently installed, so do not require equality.
                recovery = pending or active
                if recovery is None:
                    # A SIM without a recovery point must not block another SIM's
                    # rollback.
                    continue
                if not self._recovery_belongs_to_device(c, recovery, overview):
                    blockers.append(f"{slot}: пакет восстановления сохранён на другом iPhone; откат на этом устройстве запрещён")
                    continue
                try:
                    baseline = c.load_baseline(line)
                except Exception as exc:
                    blockers.append(f"{slot}: исходный профиль SIM не читается: {c.explain_error(exc)}")
                    continue
                if baseline is None:
                    blockers.append(f"{slot}: нет исходного baseline; откат запрещён")
                    continue
                try:
                    from carrier_cdn.cache import validate_bundle
                    validate_bundle(c.bundle_path(str(recovery['path'])), str(recovery['identifier']),
                                    str(recovery['version']))
                except Exception as exc:
                    blockers.append(f"{slot}: пакет восстановления не прошёл проверку до RESET: {c.explain_error(exc)}")
                    continue
                try:
                    if self._recovery_already_active(c, line, recovery):
                        no_rollback.append(f"{slot}: профиль восстановления уже активен")
                        continue
                    resume_reset = self._confirmed_reset_for_recovery(line, recovery, overview)
                except Exception as exc:
                    blockers.append(f"{slot}: состояние привязки не читается: {c.explain_error(exc)}")
                    continue
                updates.append({'slot': line.get('slot'), 'line': line,
                                'recovery': recovery,
                                'resume_reset': resume_reset,
                                'profile': {
                                    'key': 'recovery-' + c.selector_digest(line)[:12],
                                    'path': recovery['path'],
                                    'identifier': recovery['identifier'],
                                    'version': recovery['version'],
                                    'label': f"восстановление {recovery['identifier'].removeprefix('com.apple.')} {recovery['version']}",
                                    'legacy': False,
                                    'channel': 'stable',
                                }})
            return {'updates': updates, 'blockers': blockers, 'no_rollback': no_rollback,
                    'overview': {key: overview.get(key) for key in ('udid','product','hardware','version','build')}}

    @staticmethod
    def _device_owner_matches(c, owner, overview):
        stable = ('udid', 'product', 'hardware')
        if not all(owner.get(k) and overview.get(k) for k in stable):
            return False
        return all(str(owner.get(k)) == str(overview.get(k)) for k in stable)

    @staticmethod
    def _recovery_belongs_to_device(c, recovery, overview):
        """Only this physical iPhone's recovery may be used for RESET/restore.

        The iOS version/build is deliberately not compared, so a recovery saved
        before an iOS upgrade stays valid on the same phone. A legacy record
        (no device field) keeps the previous behaviour; a malformed device
        field is not treated as legacy and never authorizes the recovery.
        """
        state, owner, _reason = c.recovery_owner(recovery)
        if state == 'legacy':
            return True
        if state == 'damaged':
            return False
        return Engine._device_owner_matches(c, owner, overview)

    @staticmethod
    def _recovery_already_active(c, line, recovery):
        """True when our confirmed install of the recovery package is live.

        Only the durable bound record written from the observed post-reboot
        profile counts; a matching identifier/version alone (for example the
        built-in profile) is not proof that this recovery is installed.
        """
        binding = c.load_binding(line) or {}
        identity = binding.get('identity') or {}
        if binding.get('status') != c.BINDING_BOUND or binding.get('reason') != 'install-verified':
            return False
        target_identifier = str(recovery.get('identifier'))
        target_version = str(recovery.get('version'))
        target_digest = str(recovery.get('digest') or '')
        if not target_digest or str(binding.get('package_digest') or '') != target_digest:
            # Identifier/version are not enough: another signed variant of the
            # same version is not the saved recovery package.
            return False
        if (str(identity.get('bundle_identifier')) != target_identifier
                or str(identity.get('bundle_version')) != target_version
                or str(line.get('bundle_identifier')) != target_identifier):
            return False
        try:
            return c.version_tuple(line.get('bundle_version')) == c.version_tuple(target_version)
        except Exception:
            return False

    def rollback_binding_apply(self, plan):
        """Confirmed RESET, then reinstall the exact saved recovery package."""
        c = self.core
        if not plan.get('updates'):
            raise c.BuildError('План отката не подтверждён: нет выбранных SIM')
        # Per-SIM blockers belong to their own SIM and must not block another
        # selected SIM. A blocker without a SIM prefix is global and remains
        # fatal.
        global_blockers = [b for b in plan.get('blockers') or [] if not str(b).startswith('SIM ')]
        if global_blockers:
            raise c.BuildError('План отката содержит блокирующие причины: ' + '; '.join(global_blockers))
        expected = plan.get('overview') or {}
        with c.device_operation_lock():
            now = self.read()
            if firmware_identity(now) != tuple(str(expected.get(k, '')) for k in ('udid','product','hardware','version','build')):
                raise c.BuildError('Устройство или прошивка изменились после проверки отката')
            # Re-validate the selected SIM, live profile and exact recovery
            # generation before the first destructive action. A valid signature
            # alone does not establish that the confirmed package is unchanged.
            from carrier_cdn.cache import validate_bundle
            from carrier_semantics import bundle_digest
            current_slots = slot_map(c, now)
            chosen = []
            reset_chosen = []
            seen = set()
            for item in plan['updates']:
                slot = item.get('slot')
                old = item.get('line') or {}
                line = current_slots.get(slot)
                if (slot in seen or line is None or not c.valid_line(line)
                        or c.selector_digest(line) != c.selector_digest(old)
                        or any(line.get(k) != old.get(k) for k in
                               ('bundle_identifier', 'bundle_version', 'mcc', 'mnc'))):
                    raise c.BuildError(f"{c.slot_label(slot)}: SIM или профиль изменились; RESET не начат")
                seen.add(slot)
                recovery = item.get('recovery') or {}
                profile = item.get('profile') or {}
                pending_state, pending, pending_reason = c.pending_recovery_bundle_state(line)
                if pending_state == 'damaged':
                    raise c.BuildError(f"{c.slot_label(slot)}: незавершённая точка восстановления повреждена ({pending_reason}); RESET не начат")
                active_state, active, active_reason = c.recovery_bundle_state(line)
                if pending is None and active_state == 'damaged':
                    raise c.BuildError(f"{c.slot_label(slot)}: сохранённый пакет восстановления повреждён ({active_reason}); RESET не начат")
                if not self._recovery_belongs_to_device(c, recovery, now):
                    raise c.BuildError(f"{c.slot_label(slot)}: пакет восстановления сохранён на другом iPhone; RESET не начат")
                fresh = pending or active
                if (not fresh or not recovery.get('digest') or fresh != recovery
                        or any(str(recovery.get(k)) != str(profile.get(k))
                               for k in ('path', 'identifier', 'version'))):
                    raise c.BuildError(f"{c.slot_label(slot)}: recovery изменился после проверки; RESET не начат")
                path = c.bundle_path(str(recovery['path']))
                validate_bundle(path, str(recovery['identifier']), str(recovery['version']))
                if bundle_digest(path) != recovery['digest']:
                    raise c.BuildError(f"{c.slot_label(slot)}: содержимое recovery изменилось; RESET не начат")
                if self.expert_mode:
                    c.install_compatibility(profile, line, expert=True)
                else:
                    c.require_suitable(profile, line)
                baseline = c.load_baseline(line)
                if baseline is None:
                    raise c.BuildError(f"{c.slot_label(slot)}: нет исходного baseline; RESET не начат")
                # Preflight the exact recovery IPCC before RESET, not a
                # historical native baseline. A firmware upgrade may have
                # removed the old native bundle from the current catalog.
                prepared = c.prepare_package(dict(profile, package_digest=recovery['digest']), line)
                manifest = c.load_manifest(prepared)
                c.check_state(line, manifest, 'forward')
                if self.expert_mode:
                    c._require_manifest_target(manifest, line, required=True, expert=True)
                else:
                    c._require_manifest_target(manifest, line, required=True)
                entry = c.package_entry_for(manifest, 'forward')
                if (str(entry.get('bundle_identifier')) != str(recovery['identifier'])
                        or str(entry.get('bundle_version')) != str(recovery['version'])):
                    raise c.BuildError(f"{c.slot_label(slot)}: подготовленный пакет восстановления не совпадает с recovery; RESET не начат")
                c.inspect_package(prepared, 'forward', manifest)
                if item.get('resume_reset'):
                    if self._confirmed_reset_for_recovery(line, recovery, now) != item['resume_reset']:
                        raise c.BuildError(f"{c.slot_label(slot)}: подтверждение предыдущего RESET изменилось; восстановление не начато")
                else:
                    reset_chosen.append(line)
                chosen.append(line)
            # The normal RESET builder resolves and verifies a signed donor
            # for the current firmware; it does not install the old baseline.
            if reset_chosen:
                reset_items = c.build_reset_items(self.catalog, reset_chosen)
                if self.expert_mode:
                    reset_code = asyncio.run(c.execute_reset(reset_items, expert=True))
                else:
                    reset_code = asyncio.run(c.execute_reset(reset_items))
                if reset_code != 0:
                    return reset_code
            else:
                getattr(c, 'print', print)('Сброс уже подтверждён. Продолжаю восстановление без повторного сброса.')
            # After the confirmed RESET, install the exact previous bundle with
            # the existing downgrade/recovery/baseline guards.  This is a
            # second explicit reboot and transfer, never a downgrade bypass.
            now = self.read()
            # RESET can take long enough for the SIM to move to another phone.
            # The second stage installs onto the exact device that was confirmed.
            if firmware_identity(now) != tuple(str(expected.get(k, '')) for k in
                                                ('udid', 'product', 'hardware', 'version', 'build')):
                raise c.BuildError('устройство или прошивка изменились после RESET; повторная установка не начата')
            chosen = []
            selected = {}
            seen = set()
            for item in plan['updates']:
                slot = item['slot']; old_line=item['line']
                target_digest=c.selector_digest(old_line)
                matches=[line for line in now.get('lines',[])
                         if c.valid_line(line) and c.selector_digest(line)==target_digest]
                if len(matches)!=1:
                    raise c.BuildError(f"{c.slot_label(slot)} не найдена по точному селектору после RESET")
                line=matches[0]
                # RESET can swap kOne/kTwo on the same phone.  The recovery
                # belongs to the matched line, so the plan key must follow the
                # line's current slot, not the slot confirmed before RESET.
                current_slot = str(line.get('slot') or slot)
                if current_slot in seen:
                    raise c.BuildError('после RESET две линии совпали по слоту; повторная установка не начата')
                seen.add(current_slot)
                recovery = item['recovery']
                if item.get('resume_reset') and self._confirmed_reset_for_recovery(line, recovery, now) != item['resume_reset']:
                    raise c.BuildError(f"{c.slot_label(slot)}: состояние подтверждённого RESET изменилось; восстановление не начато")
                pending_state, pending, pending_reason = c.pending_recovery_bundle_state(line)
                if pending_state == 'damaged':
                    raise c.BuildError(f"{c.slot_label(slot)}: незавершённая точка восстановления повреждена ({pending_reason}); повторная установка не начата")
                active_state, active, active_reason = c.recovery_bundle_state(line)
                if pending is None and active_state == 'damaged':
                    raise c.BuildError(f"{c.slot_label(slot)}: сохранённый пакет восстановления повреждён ({active_reason}); повторная установка не начата")
                if not self._recovery_belongs_to_device(c, recovery, now):
                    raise c.BuildError(f"{c.slot_label(slot)}: пакет восстановления сохранён на другом iPhone; повторная установка не начата")
                path = c.bundle_path(str(recovery['path']))
                validate_bundle(path, str(recovery['identifier']), str(recovery['version']))
                if bundle_digest(path) != recovery['digest']:
                    raise c.BuildError(f"{c.slot_label(slot)}: recovery изменился после RESET; повторная установка не начата")
                chosen.append(line)
                selected[current_slot]=dict(item['profile'], package_digest=recovery['digest'])
            # Every selected donor is explicit and already verified. Do not
            # re-resolve the historical native baseline from today's catalog.
            built = c.build_plan([], chosen, selected, allow_legacy_prompt=False,
                                 preserve_baseline=True, exact_active=True,
                                 expert=self.expert_mode,
                                 **self._build_plan_locale_kwargs(c.build_plan))
            if not built:
                return 0
            if self.expert_mode:
                return asyncio.run(c.execute_plan(
                    built, remember_original=True, operation='rollback-bindings',
                    preserve_baseline=True, expert=True))
            return asyncio.run(c.execute_plan(built, remember_original=True, operation='rollback-bindings', preserve_baseline=True))

    def bind(self, choices):
        c = self.core
        self.emit('Проверка подключённого iPhone и подготовка плана…\n')
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
                if self.expert_mode:
                    version_gate(now, expert=True)
                else:
                    version_gate(now)
            chosen = self._selected(now, choices)
            profiles = self._profiles(now)
            if self.expert_mode:
                offered_rows, cached_rows = self._rows_with_cache(now, profiles)
                lookup_profiles = self._lookup_profiles(self._expert_profile_rows(now), cached_rows)
            else:
                offered_rows = list(c.offered_profiles(profiles))
                lookup_profiles = profiles
            offered = {identity(row): row for row in offered_rows}
            selected = {}
            for slot, key in choices.items():
                if key not in offered:
                    raise c.BuildError('Пакет больше не предлагается для этой модели. Обновите список')
                selected[slot] = offered[key]
            has_unresolved = getattr(c, 'has_unresolved_attempt', None)
            retryable_check = getattr(c, 'unresolved_install_retryable', None)
            if callable(has_unresolved) and callable(retryable_check):
                retry_unresolved = any(
                    has_unresolved(line) and retryable_check(line) for line in chosen)
            elif callable(has_unresolved):
                retry_unresolved = any(has_unresolved(line) for line in chosen)
            else:
                retry_unresolved = False
            # Stock mode keeps the 7.0.1 policy; expert mode only turns the
            # compatibility/version gates into warnings.  An interrupted
            # attempt still requires an explicit RETRY confirmation instead of
            # the ordinary INSTALL word.
            plan_options = {'allow_legacy_prompt': False}
            if self.expert_mode:
                plan_options['expert'] = True
            if retry_unresolved:
                plan_options['allow_unresolved'] = True
            plan = c.build_plan(lookup_profiles if self.expert_mode else profiles,
                                chosen, selected,
                                **self._build_plan_locale_kwargs(c.build_plan),
                                **plan_options)
            if not plan:
                c.print('Отменено; телефон не изменён.' if plan is None else 'Все выбранные профили уже активны; установка не требуется.')
                return 0
            operation = 'dual-line-carrier-install' if len(plan)==2 else 'carrier-install'
            word = 'RETRY' if retry_unresolved else 'INSTALL'
            confirm_options = {'remember_original': True, 'operation': operation}
            if self.expert_mode:
                confirm_options['expert'] = True
            if retry_unresolved:
                confirm_options['allow_unresolved'] = True
            return c.confirm_plan(plan, word, **confirm_options)

    def restore(self, slots):
        c = self.core
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
                if self.expert_mode:
                    version_gate(now, expert=True)
                else:
                    version_gate(now)
            chosen = self._selected(now, slots)
            profiles = self._expert_profile_rows(now) if self.expert_mode else self._profiles(now)
            if self.expert_mode:
                plan, notes = c.build_restore_plan(
                    profiles, chosen, allow_legacy_prompt=False, expert=True)
            else:
                plan, notes = c.build_restore_plan(profiles, chosen, allow_legacy_prompt=False)
            for note in notes: c.print(note)
            if not plan:
                self.emit('Возврат не требуется; телефон не изменён.\n')
                return 0
            c.print('Возвращается сохранённый подписанный пакет; системная запись может остаться.')
            if self.expert_mode:
                return c.confirm_plan(plan, 'RESTORE', remember_original=False,
                                      operation='carrier-baseline-restore', expert=True)
            return c.confirm_plan(plan, 'RESTORE', remember_original=False, operation='carrier-baseline-restore')

    def reset(self, slots):
        c = self.core
        self.emit('Проверка подключённого iPhone и подготовка сброса…\n')
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
                if self.expert_mode:
                    version_gate(now, expert=True)
                else:
                    version_gate(now)
            selected = self._selected(now, slots)
            items = c.build_reset_items(self.catalog, selected)
            c.print('RESET: удаление привязки выбранной SIM, а не сброс iPhone.')
            for item in items:
                c.print(c.line_label(item['state'])+' → '+item['expected_label'])
            c.print('Подтверждение — только запись журнала CommCenter с новым временем. '
                    'Проверка имени и версии после перезагрузки не доказывает встроенное происхождение профиля. '
                    'Сохраняется риск задержанной записи журнала. Не отключайте кабель.')
            if c.input('Подтвердите выбранные линии: RESET') != 'RESET':
                c.print('Отменено; телефон не изменён.')
                return 0
            if self.expert_mode:
                return asyncio.run(c.execute_reset(items, expert=True))
            return asyncio.run(c.execute_reset(items))

    def device_models(self):
        # Explicit model/board combinations from source catalog, not user-entered paths.
        result=[]
        for family in self.catalog['families']:
            products, boards=family.get('products',[]),family.get('hardwares',[])
            if len(products)==len(boards):
                result.extend((str(p),str(b)) for p,b in zip(products,boards))
        return result

    @staticmethod
    def count_cache(statuses):
        values = list(statuses)
        checked = {'Проверен', 'Verified', '已验证', 'В кеше', 'In cache', '缓存中'}
        missing = {'Не загружен', 'Not downloaded', '未下载'}
        errors = {'Ошибка проверки', 'Check error', '检查错误'}
        return {'total': len(values), 'cached': sum(1 for v in values if v in checked),
                'missing': sum(1 for v in values if v in missing),
                'errors': sum(1 for v in values if v in errors)}

    def validate_target(self, target):
        from carrier_cdn.discovery import valid_ios_version_label
        expected = dict(self.device_models()).get(target.get('product'))
        if (not expected or str(target.get('hardware', '')).casefold() != expected.casefold()
                or not re.fullmatch(r'\d+[A-Z]\d+[a-z]?', str(target.get('build', '')))
                or not valid_ios_version_label(target.get('version'))):
            raise self.core.BuildError('Недопустимая идентичность модели, платы или прошивки')

    def _numeric_target(self, target):
        from carrier_cdn.discovery import canonical_ios_version
        return dict(target, version=canonical_ios_version(target.get('version')))

    def cached_target_summary(self, target):
        from carrier_cdn import integration
        self.validate_target(target)
        target = self._numeric_target(target)
        with self.core.device_operation_lock():
            provider = integration.provider()
            data = provider.index_for(target['product'], target['build'], target['hardware'])
            if data is None:
                return None
            provider._check_index(data, target['product'], target['build'], target['hardware'], target['version'])
            rows = provider.profiles(target)
            return self.count_cache(self.cache_status(row) for row in rows)

    def firmware_list(self, device):
        if device not in dict(self.device_models()):
            raise self.core.BuildError('Неизвестная модель iPhone')
        from carrier_cdn.discovery import Discovery
        d=Discovery()
        try: index=d.load()
        except Exception: index=d.load(offline=True)
        return d.records(index,device)

    def download(self, target, canceled, progress):
        from carrier_cdn import integration
        c=self.core
        # All dynamic rows, including ones hidden in the offer list. No USB writes.
        self.validate_target(target)
        display_target = dict(target)
        target = self._numeric_target(target)
        with c.device_operation_lock():
            provider=integration.provider()
            self.emit('Получение каталога выбранной прошивки…\n')
            rows=provider.profiles(target)
            if not rows: raise c.BuildError('Нет динамических пакетов для точной модели и сборки')
            total=len(rows); ok=failed=done=0
            progress(done,total,ok,failed)
            with batch_bundle_fetcher(provider, target):
                for row in rows:
                    if canceled(): break
                    try:
                        self.emit(f"Получение и проверка пакета {row['label']}…\n")
                        provider.materialize(row)
                        ok+=1
                    except Exception as exc:
                        failed+=1
                        self.emit(f"Ошибка {row['label']}: {c.scrub(exc)}\n")
                    done+=1
                    progress(done,total,ok,failed)
            summary = self.count_cache(self.cache_status(row) for row in rows)
            c.bundle_settings.cache_clear()
            self._expert_cache_key = None
            self._expert_cache_rows = None
            self._expert_cached_rows = None
            self._catalog_dirty = True
            self.emit(f'Загрузки: проверено {ok}, ошибок {failed}, обработано {done}/{total}.\n')
            return {'done':done,'total':total,'ok':ok,'failed':failed,'canceled':done<total, 'cache_summary':summary, 'target':display_target}

    def cache_inventory(self):
        from carrier_cdn.paths import cdn_cache_root, cdn_data_root
        from gui_polish import cache_inventory
        cache=Path(os.environ.get('CARRIER_CDN_CACHE_ROOT') or cdn_cache_root())
        index=Path(os.environ.get('CARRIER_CDN_INDEX_ROOT') or (cdn_data_root()/'indexes'))
        rows = cache_inventory(cache,index,self.device_models())
        for row in rows:
            if isinstance(row, dict):
                row['note'] = _localize_cache_note(row.get('note'), self.translator)
        return rows

    def delete_cache_set(self, target):
        from carrier_cdn import integration
        from carrier_cdn.paths import cdn_cache_root
        from gui_polish import cache_set_path
        c=self.core
        product,hardware,build=(target[k] for k in ('product','hardware','build'))
        with c.device_operation_lock():
            if any(os.environ.get(k) for k in ('CARRIER_CDN_CACHE_ROOT','CARRIER_CDN_METADATA_ROOT','CARRIER_CDN_INDEX_ROOT')):
                raise c.BuildError('Нестандартные пути кеша: удаление запрещено')
            root=cdn_cache_root()
            path=cache_set_path(root,product,hardware,build,self.device_models())
            if not path.is_dir():return OperationOutcome('unchanged', self.translator.t('cache.delete_unchanged'), 'cache.delete_unchanged')
            if not self.ask('DELETE_CACHE',f'Модель: {product} · {hardware}\nСборка iOS: {build}\nУдаляются только скачанные полные пакеты этого комплекта. Индекс сохраняется.'):
                return OperationOutcome('cancelled', self.translator.t('cache.delete_cancelled'), 'cache.delete_cancelled')
            path=cache_set_path(root,product,hardware,build,self.device_models())
            if not path.is_dir():return OperationOutcome('unchanged', self.translator.t('cache.delete_unchanged'), 'cache.delete_unchanged')
            # Invalidate references even if filesystem removal is interrupted.
            try:
                shutil.rmtree(path)
            finally:
                c.bundle_settings.cache_clear()
                integration.reset_provider()
                self._expert_cache_key = None
                self._expert_cache_rows = None
                self._expert_cached_rows = None
                self._catalog_dirty = False
                self.snapshot=None;self.rows=[];self.dynamic_rows=[]
            return OperationOutcome('verified', self.translator.t('cache.delete_verified', product=product, hardware=hardware, build=build),
                                    'cache.delete_verified',
                                    (('product', product), ('hardware', hardware), ('build', build)))

    def clear_cache(self):
        from carrier_cdn import integration
        from carrier_cdn.paths import cdn_cache_root
        c=self.core
        with c.device_operation_lock():
            root=cdn_cache_root()
            provider=integration.provider()
            # Reject overridden locations and symlink ancestors; never touch baseline/state.
            if os.environ.get('CARRIER_CDN_CACHE_ROOT') or os.environ.get('CARRIER_CDN_METADATA_ROOT'):
                raise c.BuildError('Нестандартные пути кеша: автоматическая очистка запрещена')
            if any(p.is_symlink() for p in (root,*root.parents)) or provider.cache.root.resolve()!=root.resolve():
                raise c.BuildError('Небезопасный путь кеша; очистка запрещена')
            if c.input('Очистить только кеш полных пакетов? Данные восстановления сохраняются. CLEAR')!='CLEAR':
                return OperationOutcome('cancelled', self.translator.t('cache.clear_cancelled'), 'cache.clear_cancelled')
            if root.is_dir():
                for child in root.iterdir():
                    if child.is_symlink() or child.is_file(): child.unlink()
                    elif child.is_dir(): shutil.rmtree(child)
            c.bundle_settings.cache_clear()
            integration.reset_provider()
            self._expert_cache_key = None
            self._expert_cache_rows = None
            self._expert_cached_rows = None
            self._catalog_dirty = False
            self.snapshot=None; self.rows=[]; self.dynamic_rows=[]
            return OperationOutcome('verified', self.translator.t('cache.clear_verified'), 'cache.clear_verified')
