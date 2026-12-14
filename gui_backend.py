"""Structured GUI adapter for the CarrierSelector 7.0.0 engine.
Only one worker may use an Engine. No CLI output parsing for profile selection.
"""
from __future__ import annotations
import asyncio
import contextlib
from dataclasses import dataclass
import os
import re
from pathlib import Path
import shutil
import tempfile


@dataclass(frozen=True)
class Choice:
    identifier: str
    version: str
    path: str


@dataclass(frozen=True)
class OperationOutcome:
    status: str
    message: str


def operation_outcome(operation, code, transcript):
    """Interpret the exact 7.0 core completion contract, never code 0 alone.

    This is presentation only. Unknown or changed output fails closed.
    """
    lines = [line.strip() for line in ''.join(transcript).splitlines() if line.strip()]
    if code == 0:
        if lines and lines[-1] == 'Отменено; телефон не изменён.':
            return OperationOutcome('cancelled', 'Операция отменена. iPhone не изменён.')
        if lines and lines[-1] in ('Все выбранные профили уже активны; телефон не изменён.',
                                  'Все выбранные профили уже активны; установка не требуется.'):
            return OperationOutcome('unchanged', 'Выбранные профили уже активны. Изменений нет.')
        if lines and lines[-1] == 'Готово.':
            if operation == 'RESET' and any('журнал iPhone сообщил об удалении привязки;' in x for x in lines):
                return OperationOutcome('verified', 'Сброс подтверждён: iOS удалила выбранные привязки.')
            if operation in ('INSTALL', 'UPDATE', 'ROLLBACK') and 'После перезагрузки подтверждены:' in lines:
                text = {'INSTALL': 'Привязка выполнена. Профили подтверждены после перезагрузки.',
                        'UPDATE': 'Обновление выполнено. Целевые профили подтверждены после перезагрузки.',
                        'ROLLBACK': 'Откат выполнен. Восстановленные профили подтверждены после перезагрузки.'}[operation]
                return OperationOutcome('verified', text)
    if code == 2:
        reason=next((line for line in reversed(lines) if line and line not in ('Готово.', 'Отменено; телефон не изменён.')), '')
        return OperationOutcome('failed', ('Операция не завершена: '+reason) if reason else 'Операция не завершена. Подробности в журнале.')
    return OperationOutcome('unconfirmed', 'Результат не подтверждён полностью. Проверьте журнал и текущие профили; не повторяйте отправку автоматически.')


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


def older_note(row, rows):
    version = lambda r: tuple(int(x) for x in re.findall(r'(?<=\.)\d+|^\d+', str(r['version'])))
    try:
        older = any(str(other['identifier']) == str(row['identifier']) and
                    version(other) > version(row) for other in rows)
    except (ValueError, KeyError):
        older = False
    if not (older or row.get('legacy')):
        return ''
    # The original curated catalog treats donors without tested=false as tested.
    curated = not row.get('cdn') and bool(row.get('key')) and not str(row['key']).startswith('catalog-')
    return 'Проверенная старая версия' if row.get('tested') is True or (curated and 'tested' not in row) else 'Старая версия'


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

    def __call__(self, *, device, build, version, bundle, identifier, hardware, offline=False):
        from carrier_cdn import ipsw
        from carrier_cdn.util import board_component, require
        require(not offline, 'Bundle is not cached and network is disabled')
        require((device, build, version, board_component(hardware)) == self.key,
                'Batch firmware identity mismatch')
        if self.urls is None:
            self.urls = tuple(ipsw.Discovery().find(device, build, version, offline=False)['urls'])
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
    def __init__(self, core=None):
        if core is None:
            import carrier_app as core
        self.core = core
        self.catalog = core.load_catalog()
        self.snapshot = None
        self.last_read_usb_id = None
        self.rows = []
        self.dynamic_rows = []
        self.emit = lambda text: None
        self.ask = lambda prompt, transcript: False
        self.transcript = []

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

    def refresh(self):
        self.last_read_usb_id = None
        self.snapshot = None
        self.rows = []
        self.dynamic_rows = []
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

    def _refresh_catalog(self, overview):
        self.emit(f"Получение каталога для iOS {overview['version']} ({overview['build']})…\n")
        profiles = self._profiles(overview)
        self.rows = self.core.offered_profiles(profiles)
        # profiles_for deduplicates by identifier/version. Use the full
        # dynamic index, including hidden/incompatible rows, for cache totals.
        cdn = self.core._cdn_integration()
        if cdn is not None and cdn.enabled() and cdn.last_error() is None:
            provider = cdn.provider()
            if provider.index_for(str(overview['product']), str(overview['build']), str(overview['hardware'])) is not None:
                self.dynamic_rows = provider.profiles(overview)
        self.snapshot = overview
        try:
            self.emit('Проверка кеша и рекомендаций для обнаруженных SIM…\n')
            return self.view()
        except Exception:
            self.snapshot = None; self.rows = []; self.dynamic_rows = []
            raise

    def cache_status(self, row):
        if not isinstance(row.get('cdn'), dict):
            return 'В комплекте'
        provider = self.core._cdn_integration().provider()
        try:
            return 'Проверен' if provider.cached_bundle(str(row['path'])) is not None else 'Не загружен'
        except Exception as exc:
            self.emit('Кеш: '+self.core.scrub(exc)+'\n')
            return 'Ошибка проверки'

    def device_view(self, overview, warning=''):
        c = self.core
        lines = {}
        slots = slot_map(c, overview)
        for slot, line in slots.items():
            lines[slot] = {
                'operator': c.operator_name(line) or str(line.get('mcc',''))+'-'+str(line.get('mnc','')),
                'profile': c.carrier_name(line), 'version': str(line.get('bundle_version','')),
                'mcc': str(line.get('mcc','')), 'mnc': str(line.get('mnc','')),
                'usable': c.valid_line(line), 'status': c.line_status(line),
            }
        return {'device':{k:str(overview.get(k,'')) for k in ('product','hardware','version','build')},
                'lines':lines, 'rows':[], 'cache_summary':None, 'warning':warning,
                'catalog_ready':False}

    def view(self):
        if self.snapshot is None:
            raise self.core.BuildError('Нет актуальных данных iPhone')
        c = self.core
        overview = self.snapshot
        base = self.device_view(overview)
        slots = slot_map(c, overview)
        lines = base['lines']
        for slot, line in slots.items():
            if not lines[slot]['usable']:
                continue
            lines[slot]['native_profile'] = 'Не определён (нет данных каталога iOS)'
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
                    lines[slot]['native_profile'] = identifier.removeprefix('com.apple.') + (' ' + str(version) + ' или новее' if version else ' (версия не определена)')
            except Exception as exc:
                self.emit('Штатный профиль: '+c.scrub(exc)+'\n')
        rec = {slot: {identity(row): note for row,note in c.recommended_rows(self.rows, line)} if lines[slot]['usable'] else {} for slot,line in slots.items()}
        display = []
        statuses = {identity(r): self.cache_status(r) for r in self.dynamic_rows}
        cache_summary = self.count_cache(statuses.values()) if self.dynamic_rows else None
        for row in self.rows:
            key = identity(row)
            notes = {}
            cache = statuses[key] if key in statuses else self.cache_status(row)
            for slot,line in slots.items():
                text = []
                if key in rec[slot]: text.append('★ '+str(rec[slot][key]))
                if c.is_active_row(row,line): text.append('Активен')
                note = older_note(row, self.rows)
                if note: text.append(note)
                if row.get('compatibility'): text.append(str(row['compatibility']))
                if cache in ('Проверен', 'В комплекте') and c.valid_line(line):
                    try:
                        if c.is_mts_russia(line) and c.mts_wifi_calling(row,line): text.append('Wi-Fi-звонки на МТС')
                        text.extend(c.profile_warnings(row,line))
                    except Exception as exc:
                        text.append('Предупреждения: не проверены')
                        self.emit(c.scrub(exc)+'\n')
                notes[slot] = ' · '.join(text)
            identifier = str(row['identifier']).removeprefix('com.apple.')
            region = identifier.rsplit('_', 1)[-1].upper() if '_' in identifier else '—'
            display.append({'choice':key,'label':str(row['label']),'identifier':identifier,'country':region,'version':key.version,
                            'cache':cache,'notes':notes,'recommended':tuple(s for s in rec if key in rec[s])})
        cdn = c._cdn_integration()
        err = cdn.last_error() if cdn is not None else None
        return dict(base, rows=display, cache_summary=cache_summary,
                    warning=c.scrub(err) if err else '', catalog_ready=True)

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
        """Propose newer signed profiles, with a verified rollback donor.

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
            updates, blockers, no_update = [], [], []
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
                    if update_disabled(identifier, version):
                        report(line, 'blocked', 'Telia_dk — UPDATE отключён; исторический донорский пакет сохраняется намеренно'); continue
                    candidates = [row for row in all_rows
                                  if str(row.get('identifier')) == identifier
                                  and int(row.get('compatibility_score', 0)) >= 400
                                  and isinstance(row.get('cdn'), dict)
                                  and str(row['cdn'].get('device')) == str(overview['product'])
                                  and board_component(row['cdn'].get('hardware', '')) == board
                                  and str(row['cdn'].get('build')) == str(overview['build'])]
                    if not candidates:
                        report(line, 'blocked', f'для {name} нет пакета точной модели/платы/сборки'); continue
                    candidates.sort(key=lambda row: c.version_tuple(row.get('version')), reverse=True)
                    cversion = str(candidates[0].get('version', ''))
                    if c.version_tuple(cversion) < c.version_tuple(version):
                        report(line, 'blocked', f'найден только старый пакет {cversion}'); continue
                    if c.version_tuple(cversion) == c.version_tuple(version):
                        report(line, 'unchanged', f'{name} {version}: номер версии актуален'); continue
                    if c.load_baseline(line) is None:
                        report(line, 'blocked', 'нет исходного baseline; откат невозможен'); continue
                    line_with_device = dict(line, product=overview['product'], hardware=overview['hardware'],
                                            version=overview['version'], build=overview['build'])
                    verified = []
                    for row in candidates:
                        if str(row.get('version')) != cversion: continue
                        self.emit(f"Скачивание и проверка варианта {row.get('label', cversion)}\n")
                        path = provider.materialize(row)
                        validate_bundle(path, identifier, cversion)
                        c.require_suitable(row, line_with_device)
                        verified.append((bundle_digest(path), row, path))
                    candidate_digests = {digest: (row, path) for digest, row, path in verified}
                    if len(candidate_digests) != 1:
                        report(line, 'blocked', f'несколько разных вариантов {name} {cversion}; новый пакет неоднозначен'); continue
                    candidate_digest, (candidate, cdir) = next(iter(candidate_digests.items()))
                    c.refuse_unresolved_attempt(line_with_device, candidate.get('label'))
                    current = provider.find_update_source_bundle(identifier, version, overview,
                                                              progress=lambda text: self.emit(text+'\n'))
                    validate_bundle(current, identifier, version)
                    if c.profile_compatibility(current, line_with_device)[0] == c.UNSUITABLE_SCORE:
                        raise c.BuildError('пакет отката не подходит для платы iPhone')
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
                    candidate = dict(candidate, package_digest=candidate_digest, source_digest=current_digest)
                    updates.append({'slot': line.get('slot'), 'line': line, 'profile': candidate,
                                    'current': current, 'candidate': cdir, 'current_digest': current_digest,
                                    'candidate_digest': candidate_digest, 'version': cversion, 'changes': changes,
                                    'same_version_content_change': False})
                    report(line, 'available', f'{name} {version} → {cversion}; подписанный пакет отката найден; функциональность не гарантируется')
                except Exception as exc:
                    report(line, 'blocked', f'{name} {version}: {c.explain_error(exc)}')
            warnings = []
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
                if (str(profile.get('identifier')) != identifier or update_disabled(identifier, version)
                        or c.version_tuple(profile.get('version')) <= c.version_tuple(version)):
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
            # Every selected donor is explicit and already verified. Do not
            # re-resolve the historical native baseline from today's catalog.
            built = c.build_plan([], chosen, selected, allow_legacy_prompt=False,
                                 preserve_baseline=True, exact_active=True)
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
                    c.require_suitable(rollback, line)
                    validate_bundle(c.bundle_path(relative), identifier, version)
                    prepared = c.prepare_package(rollback, line)
                    manifest = c.load_manifest(prepared)
                    c.check_state(line, manifest, 'forward')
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
            code = asyncio.run(c.execute_plan(built, remember_original=True, operation='update-bindings', preserve_baseline=True))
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
                            and str(identity.get('bundle_version')) == str(profile['version'])):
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
                baseline = c.load_baseline(line)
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
                                 preserve_baseline=True, exact_active=True)
            if not built:
                return 0
            return asyncio.run(c.execute_plan(built, remember_original=True, operation='rollback-bindings', preserve_baseline=True))

    def bind(self, choices):
        c = self.core
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
                version_gate(now)
            chosen = self._selected(now, choices)
            profiles = self._profiles(now)
            offered = {identity(row):row for row in c.offered_profiles(profiles)}
            selected = {}
            for slot, key in choices.items():
                if key not in offered:
                    raise c.BuildError('Пакет больше не предлагается для этой модели. Обновите список')
                selected[slot] = offered[key]
            # Use original forward+rollback preparation, downgrade gate and receipt handling.
            plan = c.build_plan(profiles, chosen, selected, allow_legacy_prompt=False)
            if not plan:
                c.print('Отменено; телефон не изменён.' if plan is None else 'Все выбранные профили уже активны; установка не требуется.')
                return 0
            return c.confirm_plan(plan, 'INSTALL', remember_original=True,
                                  operation='dual-line-carrier-install' if len(plan)==2 else 'carrier-install')

    def restore(self, slots):
        c = self.core
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
                version_gate(now)
            chosen = self._selected(now, slots)
            plan, notes = c.build_restore_plan(self._profiles(now), chosen, allow_legacy_prompt=False)
            for note in notes: c.print(note)
            if not plan:
                self.emit('Возврат не требуется; телефон не изменён.\n')
                return 0
            c.print('Возвращается сохранённый подписанный пакет; системная запись может остаться.')
            return c.confirm_plan(plan, 'RESTORE', remember_original=False, operation='carrier-baseline-restore')

    def reset(self, slots):
        c = self.core
        with c.device_operation_lock():
            now = self._checked_snapshot()
            version_gate = getattr(c, 'require_supported_ios', None)
            if version_gate:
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
        return {'total': len(values), 'cached': values.count('Проверен'),
                'missing': values.count('Не загружен'), 'errors': values.count('Ошибка проверки')}

    def validate_target(self, target):
        expected = dict(self.device_models()).get(target.get('product'))
        if (not expected or str(target.get('hardware', '')).casefold() != expected.casefold()
                or not re.fullmatch(r'\d+[A-Z]\d+[a-z]?', str(target.get('build', '')))
                or not re.fullmatch(r'\d+(?:\.\d+)*', str(target.get('version', '')))):
            raise self.core.BuildError('Недопустимая идентичность модели, платы или прошивки')

    def cached_target_summary(self, target):
        from carrier_cdn import integration
        self.validate_target(target)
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
            self.emit(f'Загрузки: проверено {ok}, ошибок {failed}, обработано {done}/{total}.\n')
            return {'done':done,'total':total,'ok':ok,'failed':failed,'canceled':done<total, 'cache_summary':summary, 'target':dict(target)}

    def cache_inventory(self):
        from carrier_cdn.paths import cdn_cache_root, cdn_data_root
        from gui_polish import cache_inventory
        cache=Path(os.environ.get('CARRIER_CDN_CACHE_ROOT') or cdn_cache_root())
        index=Path(os.environ.get('CARRIER_CDN_INDEX_ROOT') or (cdn_data_root()/'indexes'))
        return cache_inventory(cache,index,self.device_models())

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
            if not path.is_dir():return OperationOutcome('unchanged','Комплект уже отсутствует в кеше.')
            if not self.ask('DELETE_CACHE',f'Модель: {product} · {hardware}\nСборка iOS: {build}\nУдаляются только скачанные полные пакеты этого комплекта. Индекс сохраняется.'):
                return OperationOutcome('cancelled','Удаление отменено. Кеш не изменён.')
            path=cache_set_path(root,product,hardware,build,self.device_models())
            if not path.is_dir():return OperationOutcome('unchanged','Комплект уже отсутствует в кеше.')
            # Invalidate references even if filesystem removal is interrupted.
            try:
                shutil.rmtree(path)
            finally:
                c.bundle_settings.cache_clear()
                integration.reset_provider()
                self.snapshot=None;self.rows=[];self.dynamic_rows=[]
            return OperationOutcome('verified',f'Комплект {product} · {hardware} · {build} удалён из кеша.')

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
                return OperationOutcome('cancelled','Очистка отменена. Кеш не изменён.')
            if root.is_dir():
                for child in root.iterdir():
                    if child.is_symlink() or child.is_file(): child.unlink()
                    elif child.is_dir(): shutil.rmtree(child)
            c.bundle_settings.cache_clear()
            integration.reset_provider()
            self.snapshot=None; self.rows=[]; self.dynamic_rows=[]
            return OperationOutcome('verified','Кеш очищен. Данные восстановления не затронуты.')
