#!/usr/bin/env python3
"""Line-framed IPC adapter around the local CarrierSelector 7.0.2 engine.

The adapter is a new GUI-side bridge. It imports gui_backend.Engine and
carrier_app without editing core files on disk. Logs, cache, indexes and bundle
directories stay isolated below the adapter data root. In real mode the core's
shared device-state directory is intentionally kept so the cross-process device
lock, bindings, baselines, receipts and unfinished attempts share one journal
with released CarrierSelector 7.0.x releases. Requests are serialized over stdin/stdout JSON lines.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import json
import os
import platform
import re
import select
import socket
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path

_BRIDGE_DIR = Path(__file__).resolve().parent
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))
import i18n as ui_i18n
import ru_recommendations

APP_VERSION = "7.1.1"

MAX_REQUEST_LINE = 1024 * 1024
MAX_RESPONSE_LINE = 32 * 1024 * 1024
MAX_EVENT_QUEUE = 4096
CONFIRM_TIMEOUT = 300.0
WRITER_WRITE_TIMEOUT = 5.0
FINAL_FLUSH_TIMEOUT = 2.0
ALLOWED_METHODS = (
    "hello", "usb", "device", "refresh", "view", "bind", "reset",
    "update_plan", "update_apply", "rollback_plan", "rollback_apply",
    "firmware_list", "target_cache", "download",
    "cache_inventory", "cache_delete", "cache_clear", "saved_log",
    "expert_mode", "set_language", "translate_logs",
)
WRITE_METHODS = ("bind", "reset", "update_apply", "rollback_apply", "cache_delete", "cache_clear")
DEVICE_WRITE_METHODS = ("bind", "reset", "update_apply", "rollback_apply")
CONFIRM_WORDS = ("DELETE_CACHE", "FOREIGN", "INSTALL", "RESTORE", "RESET", "RETRY", "YES", "CLEAR", "DOWNLOAD")


class AdapterError(Exception):
    def __init__(self, code: str, message: str, error_code: str = ""):
        super().__init__(message)
        self.code = code
        self.error_code = error_code


class ProtocolWriter:
    """Dedicated non-blocking protocol writer; never raises into the core."""

    def __init__(self, fd: int, on_lost=None, translator=None):
        self.fd = fd
        self.on_lost = on_lost
        self.translator = translator
        try:
            os.set_blocking(fd, False)
        except OSError:
            pass
        self.cond = threading.Condition()
        self.queue: deque[tuple[dict, threading.Event | None]] = deque()
        self.closed = False
        self.transport_lost = False
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, name="CarrierAdapterWriter", daemon=False)
        self.thread.start()

    @property
    def lost(self) -> bool:
        return self.transport_lost

    def _enqueue_impl(self, obj: dict, required: bool, event: threading.Event | None) -> bool:
        overflow = False
        with self.cond:
            if self.transport_lost or self.closed:
                if event is not None:
                    event.set()
                return False
            if len(self.queue) >= MAX_EVENT_QUEUE:
                removed = False
                for index, (item, item_event) in enumerate(self.queue):
                    if item_event is None and item.get("type") != "final":
                        del self.queue[index]
                        self.dropped += 1
                        removed = True
                        break
                if not removed:
                    if required:
                        overflow = True
                    else:
                        self.dropped += 1
                        return False
            if not overflow and len(self.queue) < MAX_EVENT_QUEUE:
                self.queue.append((obj, event))
                self.cond.notify()
                return True
            if not overflow:
                # A log arrived when the queue is full of required responses.
                self.dropped += 1
                return False
        if overflow:
            self.mark_lost()
        if event is not None:
            event.set()
        return False

    def enqueue(self, obj: dict) -> bool:
        return self._enqueue_impl(obj, False, None)

    def enqueue_required(self, obj: dict) -> bool:
        return self._enqueue_impl(obj, True, None)

    def enqueue_final(self, obj: dict) -> None:
        event = threading.Event()
        if not self._enqueue_impl(obj, True, event):
            return
        event.wait(FINAL_FLUSH_TIMEOUT)

    def close(self, flush_timeout: float = FINAL_FLUSH_TIMEOUT) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        self.thread.join(timeout=flush_timeout + 1.0)
        with self.cond:
            self._set_lost_locked(notify=False)

    def mark_lost(self) -> None:
        with self.cond:
            self._set_lost_locked(notify=True)

    def _set_lost_locked(self, *, notify: bool) -> None:
        was_lost = self.transport_lost
        self.transport_lost = True
        while self.queue:
            _, event = self.queue.popleft()
            if event is not None:
                event.set()
        if not was_lost:
            try:
                os.close(self.fd)
            except OSError:
                pass
            if notify and self.on_lost is not None:
                try:
                    self.on_lost()
                except Exception:
                    pass
        self.cond.notify_all()

    def _write_all(self, data: bytes) -> bool:
        view = memoryview(data)
        deadline = time.monotonic() + WRITER_WRITE_TIMEOUT
        windows = os.name == "nt"
        while view:
            if self.transport_lost:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if not windows:
                try:
                    _, writable, _ = select.select([], [self.fd], [], min(0.1, remaining))
                except (OSError, ValueError):
                    return False
                if not writable:
                    continue
            try:
                written = os.write(self.fd, view)
            except BlockingIOError:
                if windows:
                    time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
                continue
            except OSError:
                return False
            if written <= 0:
                return False
            view = view[written:]
        return True

    def _run(self) -> None:
        while True:
            with self.cond:
                while not self.queue and not self.closed and not self.transport_lost:
                    self.cond.wait(0.2)
                if self.transport_lost:
                    return
                if not self.queue and self.closed:
                    return
                obj, event = self.queue.popleft()
            if self.dropped:
                dropped, self.dropped = self.dropped, 0
                if self.translator is not None:
                    text = self.translator.t("journal.protocol_omitted", count=dropped)
                else:
                    text = f"… {dropped} log lines skipped (protocol buffer overflow)…"
                marker = {"id": obj.get("id", 0), "type": "log", "text": text}
                try:
                    marker_data = json.dumps(marker, ensure_ascii=False, separators=(",", ":"),
                                             allow_nan=False).encode("utf-8")
                    if not self._write_all(marker_data + b"\n"):
                        self.mark_lost()
                        if event is not None:
                            event.set()
                        return
                except Exception:
                    pass
            try:
                payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":"),
                                     allow_nan=False).encode("utf-8")
            except Exception:
                if obj.get("type") == "final":
                    message = (self.translator.t("adapter.error.format") if self.translator is not None
                               else "Could not parse the adapter result.")
                    payload = json.dumps(
                        {"id": obj.get("id", 0), "type": "final", "success": False,
                         "code": "format", "message": message,
                         "data": None}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                else:
                    if event is not None:
                        event.set()
                    continue
            if len(payload) + 1 > MAX_RESPONSE_LINE:
                if obj.get("type") == "final":
                    message = (self.translator.t("adapter.error.too_large") if self.translator is not None
                               else "Response exceeds the allowed size.")
                    payload = json.dumps(
                        {"id": obj.get("id", 0), "type": "final", "success": False,
                         "code": "too_large", "message": message,
                         "data": None}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                else:
                    if event is not None:
                        event.set()
                    continue
            if not self._write_all(payload + b"\n"):
                self.mark_lost()
                if event is not None:
                    event.set()
                return
            if event is not None:
                event.set()


def jsonable(value):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: jsonable(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def first_confirm_word(prompt: str) -> str:
    found = [word for word in CONFIRM_WORDS
             if re.search(r"(?<![A-Z])" + word + r"(?![A-Z])", str(prompt))]
    return found[0] if len(found) == 1 else (found[0] if found else "CONFIRM")


def install_transport_guard(core, factory, pairing_cache: Path):
    """Wrap pymobiledevice3.lockdown.create_using_usbmux with a hard no-pair guard."""
    import inspect

    async def guarded(*args, **kwargs):
        kwargs = dict(kwargs)
        kwargs["autopair"] = False
        kwargs["pairing_records_cache_folder"] = pairing_cache
        try:
            client = await factory(*args, **kwargs)
        except Exception as exc:
            if "pair" in type(exc).__name__.casefold():
                error = core.BuildError(
                    "iPhone не сопряжён с этим компьютером. CarrierSelector не создаёт сопряжение автоматически.")
                try:
                    error.error_code = "trust_pending"
                except Exception:
                    pass
                raise error from None
            raise
        if not getattr(client, "paired", False):
            try:
                close = getattr(client, "close", None)
                if close is not None:
                    result = close()
                    if inspect.isawaitable(result):
                        await result
            except Exception:
                pass
            error = core.BuildError(
                "iPhone не сопряжён с этим компьютером. CarrierSelector не создаёт сопряжение автоматически; "
                "сопрягите устройство штатной версией после отдельного разрешения.")
            try:
                error.error_code = "trust_pending"
            except Exception:
                pass
            raise error
        return client

    return guarded


_SHORT_IOS_WARN_RE = re.compile(
    r"^ВНИМАНИЕ: Пакет из iOS (?P<ios>\S+); текущая iOS (?P<cur>\S+)"
    r"(?: \((?P<build>[^)]+)\))? — возможна несовместимость\.$"
)
_CACHE_IOS_WARN_RE = re.compile(
    r"^ВНИМАНИЕ: Кеш: пакет из iOS (?P<ios>\S+) \((?P<src_build>[^)]+)\), "
    r"текущая iOS (?P<cur>\S+) \((?P<build>[^)]+)\) — возможна несовместимость\.$"
)


class Request:
    def __init__(self, request_id, method, args, adapter):
        self.id = request_id
        self.method = method
        self.args = args
        self.adapter = adapter
        self.stop_event = threading.Event()
        self.answer_event = threading.Event()
        self.lock = threading.Lock()
        self.pending_nonce = None
        self.answered = False
        self.allowed = False
        self.awaiting_confirm = False
        self._emit_lock = threading.Lock()
        self._pending_short_ios_warning: tuple[tuple[str, str, str], str] | None = None
        self._warning_section = 0
        self._seen_section_warnings: set[str] = set()
        self._current_section_warnings: set[str] = set()

    def _enqueue_raw_log(self, raw: str) -> None:
        translator = getattr(self.adapter, "translator", None)
        if translator is None:
            language = getattr(self.adapter, "language", "") or "en"
            translator = ui_i18n.Translator(language)
        value = ui_i18n.translate_log(raw, translator)
        self.adapter.writer.enqueue({"id": self.id, "type": "log", "text": value, "raw": raw})

    def flush_buffered_warnings(self) -> None:
        with self._emit_lock:
            pending = self._pending_short_ios_warning
            self._pending_short_ios_warning = None
        if pending is None:
            return
        _key, raw = pending
        stripped = raw.strip()
        if self._warning_section >= 1 and stripped in self._seen_section_warnings:
            return
        self._current_section_warnings.add(stripped)
        self._enqueue_raw_log(raw)

    def emit(self, text) -> None:
        try:
            if not text:
                return
            raw = str(text)
            stripped = raw.strip()
            # Track plan/install phase boundaries so duplicate WARNING blocks emitted
            # by execute_plan after build_plan are suppressed inside the same request,
            # while distinct SIM warnings inside the same phase are preserved.
            if stripped in ("План:", "Установка:") or stripped.startswith("Установка: "):
                self.flush_buffered_warnings()
                with self._emit_lock:
                    if self._current_section_warnings:
                        self._seen_section_warnings.update(self._current_section_warnings)
                        self._current_section_warnings.clear()
                    self._warning_section += 1
                self._enqueue_raw_log(raw)
                return
            short_match = _SHORT_IOS_WARN_RE.fullmatch(stripped)
            if short_match is not None:
                self.flush_buffered_warnings()
                key = (
                    short_match.group("ios") or "",
                    short_match.group("cur") or "",
                    short_match.group("build") or "",
                )
                with self._emit_lock:
                    self._pending_short_ios_warning = (key, raw)
                return
            cache_match = _CACHE_IOS_WARN_RE.fullmatch(stripped)
            if cache_match is not None:
                key = (
                    cache_match.group("ios") or "",
                    cache_match.group("cur") or "",
                    cache_match.group("build") or "",
                )
                suppressed_short = False
                with self._emit_lock:
                    if (self._pending_short_ios_warning is not None
                            and self._pending_short_ios_warning[0] == key):
                        self._pending_short_ios_warning = None
                        suppressed_short = True
                if not suppressed_short:
                    self.flush_buffered_warnings()
                if self._warning_section >= 1 and stripped in self._seen_section_warnings:
                    return
                self._current_section_warnings.add(stripped)
                self._enqueue_raw_log(raw)
                return
            self.flush_buffered_warnings()
            if (stripped.startswith("ВНИМАНИЕ:") or stripped.startswith("Источник пакета:")) \
                    and self._warning_section >= 1 and stripped in self._seen_section_warnings:
                return
            if stripped.startswith("ВНИМАНИЕ:") or stripped.startswith("Источник пакета:"):
                self._current_section_warnings.add(stripped)
            self._enqueue_raw_log(raw)
        except Exception:
            pass

    def progress(self, done, total, ok, failed) -> None:
        try:
            self.adapter.writer.enqueue({
                "id": self.id, "type": "progress",
                "done": int(done), "total": int(total),
                "ok": int(ok), "failed": int(failed),
            })
        except Exception:
            pass

    def _device_still_same(self, expected: str) -> bool:
        try:
            ids = self.adapter.gui_polish.read_usb_ids()
            return len(ids) == 1 and ids[0] == expected and ids == self.adapter.last_usb_ids
        except Exception:
            return False

    def ask(self, prompt, transcript) -> bool:
        core = self.adapter.core
        writer = self.adapter.writer
        if self.method not in WRITE_METHODS:
            return False
        requires_device = self.method in DEVICE_WRITE_METHODS
        action, instruction = self.adapter.gui_polish.confirmation_text(prompt)
        kind = first_confirm_word(prompt)
        title_key = f"confirm.action.{kind}.title"
        instruction_key = f"confirm.action.{kind}.instruction"
        translator = getattr(self.adapter, "translator", None)
        if translator is not None and translator.has(title_key):
            action = translator.t(title_key)
        if translator is not None and translator.has(instruction_key):
            instruction = translator.t(instruction_key)
        nonce = uuid.uuid4().hex
        engine = getattr(self.adapter, "engine", None)
        expected = str(getattr(engine, "last_read_usb_id", "") or
                       ((getattr(engine, "snapshot", None) or {}).get("udid")) or "") if requires_device else ""
        with self.lock:
            self.pending_nonce = nonce
            self.answered = False
            self.allowed = False
            self.answer_event.clear()
        summary = self.adapter.gui_polish.confirmation_summary(transcript)
        raw_summary = core.scrub(summary or transcript)[:8000]
        raw_transcript = core.scrub(transcript or "")[-12000:]
        raw_action, raw_instruction = self.adapter.gui_polish.confirmation_text(prompt)
        getter = getattr(self.adapter, "_translator_for", None)
        def lang_translator(language):
            if callable(getter):
                return getter(language)
            if translator is not None and getattr(translator, "language", None) == language:
                return translator
            return ui_i18n.Translator(language)
        def lang_text(language, text):
            return ui_i18n.translate_log(text, lang_translator(language))
        title_i18n = {}
        instruction_i18n = {}
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            lang_tr = lang_translator(language)
            title_i18n[language] = (lang_tr.t(title_key)
                                    if lang_tr.has(title_key) else str(raw_action))
            instruction_i18n[language] = (lang_tr.t(instruction_key)
                                          if lang_tr.has(instruction_key) else str(raw_instruction))
        try:
            self.flush_buffered_warnings()
            raw_prompt = core.scrub(prompt)
            event = {
                "id": self.id, "type": "confirm", "nonce": nonce,
                "kind": kind,
                "title": str(action), "instruction": str(instruction),
                "prompt": ui_i18n.translate_log(raw_prompt, translator),
                "raw_prompt": raw_prompt,
                "summary": ui_i18n.translate_log(raw_summary, translator),
                "transcript": ui_i18n.translate_log(raw_transcript, translator),
                "raw_summary": raw_summary,
                "raw_transcript": raw_transcript,
                "title_i18n": title_i18n,
                "instruction_i18n": instruction_i18n,
                "summary_i18n": {language: lang_text(language, raw_summary)
                                 for language in ui_i18n.SUPPORTED_LANGUAGES},
                "transcript_i18n": {language: lang_text(language, raw_transcript)
                                    for language in ui_i18n.SUPPORTED_LANGUAGES},
                "cards_i18n": getattr(self.adapter, "_confirm_cards_i18n", None) or {},
            }
            if not writer.enqueue(event):
                return False
            self.awaiting_confirm = True
            deadline = time.monotonic() + CONFIRM_TIMEOUT
            cancel_ms = getattr(self.adapter.args, "test_cancel_confirm_ms", 0) or 0
            if isinstance(cancel_ms, int) and cancel_ms > 0:
                deadline = min(deadline, time.monotonic() + cancel_ms / 1000.0)
            while True:
                if writer.lost or self.stop_event.is_set():
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                if self.answer_event.wait(min(0.75, remaining)):
                    with self.lock:
                        allowed = self.allowed and self.answered and self.pending_nonce == nonce
                    if not allowed or writer.lost or self.stop_event.is_set():
                        return False
                    return self._device_still_same(expected) if requires_device else True
                if requires_device and not self._device_still_same(expected):
                    return False
        finally:
            self.awaiting_confirm = False
            with self.lock:
                self.pending_nonce = None
                self.answered = False
                self.allowed = False

    def answer(self, nonce, approved) -> bool:
        if not isinstance(approved, bool):
            return False
        with self.lock:
            if self.pending_nonce is None or self.answered or nonce != self.pending_nonce:
                return False
            self.answered = True
            self.allowed = approved
            self.answer_event.set()
            return True

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            self.answer_event.set()
        if self.method == "download":
            self.emit("Отмена запрошена; завершается текущий пакет…\n")
        else:
            # The 7.0.2 Engine has no cooperative cancel for refresh/bind/reset/
            # update/rollback; a pending confirmation is rejected by stop_event,
            # an executing operation finishes.
            self.emit("Отмена выполняющейся операции недоступна; дождитесь её завершения.\n")

    def reject_pending(self) -> None:
        self.stop_event.set()
        with self.lock:
            self.answer_event.set()


class Adapter:
    def __init__(self, args):
        self.args = args
        self.language = ui_i18n.resolve_language(
            None, getattr(args, "lang", ""),
            os.environ.get("CARRIERSELECTOR_LANG"), ui_i18n.detect_os_languages())
        self.translator = ui_i18n.Translator(self.language)
        self.data_dir = Path(args.data_dir).resolve()
        if not self.data_dir.is_absolute():
            raise SystemExit(64)
        self.bench = bool(args.virtual_bench)
        self.write_started = False
        self.core = None
        self.gui_backend = None
        self.gui_polish = None
        self.engine = None
        self.writer = None
        self._stack = contextlib.ExitStack()
        self._active_lock = threading.Lock()
        self._language_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._engine_busy = False
        self._pending_engine_language: str | None = None
        self._language_version = 0
        self._active = None
        self._active_thread = None
        self.last_usb_ids = ()
        self.usb_seen_ids: tuple[str, ...] | None = None
        self._plan_lock = threading.Lock()
        self._plans: dict[str, tuple[str, dict]] = {}
        self._confirm_cards_i18n: dict = {}
        self._prepare_dirs()

    def _prepare_dirs(self) -> None:
        for name in ("state", "logs", "pairing-cache", "home", "indexes", "bundles",
                     "cdn-cache", "metadata"):
            (self.data_dir / name).mkdir(parents=True, exist_ok=True)

    def _translate_logs_payload(self, args) -> dict[str, list[str]]:
        if not isinstance(args, dict) or "texts" not in args or not (set(args.keys()) <= {"texts", "language"}):
            raise AdapterError("bad_request", "Некорректные аргументы перевода журнала.")
        texts = args.get("texts")
        if (not isinstance(texts, list) or len(texts) > 10000
                or any(not isinstance(item, str) for item in texts)
                or sum(len(item) for item in texts) > 4_000_000):
            raise AdapterError("bad_request", "Некорректные аргументы перевода журнала.")
        translator = self.translator
        if "language" in args:
            raw_lang = args.get("language")
            if not isinstance(raw_lang, str):
                raise AdapterError("bad_request", "Некорректные аргументы языка.")
            canonical = ui_i18n.canonical_language(raw_lang)
            if not canonical:
                raise AdapterError("bad_request", "Некорректные аргументы языка.")
            translator = self._translator_for(canonical)
        return {"texts": [ui_i18n.translate_log_json(item, translator) for item in texts]}

    def _translator_for_locked(self, language: str):
        current = getattr(self.translator, "language", self.language)
        if language == current:
            return self.translator
        cache = getattr(self, "_other_translators", None)
        if cache is None:
            cache = {}
            self._other_translators = cache
        translator = cache.get(language)
        if translator is None:
            translator = ui_i18n.Translator(language)
            cache[language] = translator
        return translator

    def _translator_for(self, language: str):
        lock = getattr(self, "_state_lock", None) or getattr(self, "_language_lock", None)
        if lock is None:
            return self._translator_for_locked(language)
        with lock:
            return self._translator_for_locked(language)

    def translations(self, text: str) -> dict[str, str]:
        return {language: ui_i18n.translate_log(text, self._translator_for(language))
                for language in ui_i18n.SUPPORTED_LANGUAGES}

    def translations_list(self, raw_values) -> dict[str, list[str]]:
        return {language: [ui_i18n.translate_log(value, self._translator_for(language))
                           for value in raw_values]
                for language in ui_i18n.SUPPORTED_LANGUAGES}

    def _strip_operator_flag_note(self, text: str, language: str) -> str:
        """Russian-operator capability notes are not shown in non-Russian catalogs."""
        if language == "ru" or not text:
            return text
        flag = self._translator_for(language).t("backend.wifi_calling_mts")
        if not flag or flag not in text:
            return text
        parts = [part for part in text.split(" · ") if part.strip() != flag]
        return " · ".join(parts)

    def _build_confirm_cards_i18n(self, choices) -> dict:
        with self._language_lock:
            return self._build_confirm_cards_i18n_inner(choices)

    def _build_confirm_cards_i18n_inner(self, choices) -> dict:
        """Localized bind-card facts for every language, without touching live engine state."""
        engine = getattr(self, "engine", None)
        if engine is None or getattr(engine, "snapshot", None) is None:
            return {}
        original_language = getattr(engine, "language", self.language)
        original_translator = getattr(engine, "translator", None)
        had_emit = hasattr(engine, "emit")
        original_emit = getattr(engine, "emit", None)
        result = {}
        try:
            try:
                engine.emit = lambda *_args, **_kwargs: None
            except Exception:
                pass
            for language in ui_i18n.SUPPORTED_LANGUAGES:
                engine.language = language
                engine.translator = self._translator_for(language)
                try:
                    view = engine.view()
                except Exception:
                    continue
                if not isinstance(view, dict):
                    continue
                lines = {}
                rows = {}
                view_lines = view.get("lines") or {}
                view_rows = view.get("rows") or []
                for slot, choice in choices.items():
                    line = view_lines.get(slot) if isinstance(view_lines, dict) else None
                    if isinstance(line, dict):
                        lines[slot] = str(line.get("operator") or "")
                    identifier = getattr(choice, "identifier", "")
                    version = getattr(choice, "version", "")
                    path = getattr(choice, "path", "")
                    matched = None
                    for row in view_rows:
                        if not isinstance(row, dict):
                            continue
                        row_choice = row.get("choice")
                        if isinstance(row_choice, dict):
                            row_identifier = row_choice.get("identifier")
                            row_version = row_choice.get("version")
                            row_path = row_choice.get("path")
                        else:
                            row_identifier = getattr(row_choice, "identifier", None)
                            row_version = getattr(row_choice, "version", None)
                            row_path = getattr(row_choice, "path", None)
                        if (row_identifier == identifier
                                and str(row_version) == str(version)
                                and str(row_path) == str(path)):
                            matched = row
                            break
                    if matched is not None:
                        note_text = str((matched.get("notes") or {}).get(slot) or "")
                        rows[slot] = {
                            "note": self._strip_operator_flag_note(note_text, language),
                            "compatibility": str(matched.get("compatibility") or ""),
                            "cache_warning": str(matched.get("cache_warning") or ""),
                        }
                result[language] = {"lines": lines, "rows": rows}
        finally:
            engine.language = original_language
            if original_translator is not None:
                engine.translator = original_translator
            if had_emit and original_emit is not None:
                try:
                    engine.emit = original_emit
                except Exception:
                    pass
        return result

    def _row_localized_payload(self, row: dict, language: str) -> dict:
        choice = jsonable(row.get("choice") or {})
        notes = row.get("notes") if isinstance(row.get("notes"), dict) else {}
        return {
            "choice": choice if isinstance(choice, dict) else {},
            "label": str(row.get("label") or ""),
            "notes": {
                str(slot): self._strip_operator_flag_note(str(value or ""), language)
                for slot, value in notes.items()
            },
            "recommended": [str(item) for item in (row.get("recommended") or [])],
            "cache": str(row.get("cache") or ""),
            "compatibility": str(row.get("compatibility") or ""),
            "cache_warning": str(row.get("cache_warning") or ""),
            "source": str(row.get("source") or ""),
            "source_short": str(row.get("source_short") or ""),
        }

    def _cache_view_locales(self, data: dict) -> None:
        """Cache localized rows/APN/lines per language for busy-time set_language."""
        if "rows" not in data:
            return
        engine = getattr(self, "engine", None)
        if engine is None:
            return
        lines_obj = data.get("lines")
        if isinstance(lines_obj, dict):
            line_list = [value for value in lines_obj.values() if isinstance(value, dict)]
        elif isinstance(lines_obj, list):
            line_list = [value for value in lines_obj if isinstance(value, dict)]
        else:
            line_list = None
        rows_source_primary = [row for row in (data.get("rows") or []) if isinstance(row, dict)]
        lines_cache: dict[str, dict[str, str]] = {}
        with self._language_lock:
            with self._state_lock:
                primary_language = self.language
                cache = dict(getattr(self, "_localized_views", None) or {})
            source_data_language = str(getattr(engine, "language", primary_language) or primary_language)
            original_language = getattr(engine, "language", primary_language)
            original_translator = getattr(engine, "translator", None)
            had_emit = hasattr(engine, "emit")
            original_emit = getattr(engine, "emit", None)
            try:
                try:
                    engine.emit = lambda *_args, **_kwargs: None
                except Exception:
                    pass
                for language in ui_i18n.SUPPORTED_LANGUAGES:
                    engine.language = language
                    engine.translator = self._translator_for(language)
                    try:
                        alt_view = engine.view()
                    except Exception:
                        alt_view = None
                    if isinstance(alt_view, dict):
                        lines_source = alt_view.get("lines")
                        rows_source = [row for row in (alt_view.get("rows") or [])
                                       if isinstance(row, dict)]
                    elif language == source_data_language:
                        lines_source = data.get("lines")
                        rows_source = rows_source_primary
                    else:
                        cache.pop(language, None)
                        continue
                    if rows_source is None:
                        cache.pop(language, None)
                        continue
                    try:
                        _active, help_text, apn = engine.preset_payload(lines=line_list)
                    except Exception:
                        help_text, apn = "", None
                    cache[language] = {
                        "rows": [self._row_localized_payload(row, language) for row in rows_source],
                        "apn_help": str(help_text or ""),
                        "apn": apn if isinstance(apn, dict) else {},
                    }
                    if isinstance(lines_source, dict):
                        lines_cache[language] = {
                            str(slot): str((line or {}).get("native_profile") or "")
                            for slot, line in lines_source.items()
                            if isinstance(line, dict)
                        }
                with self._state_lock:
                    self._localized_views = cache
            finally:
                engine.language = original_language
                if original_translator is not None:
                    engine.translator = original_translator
                if had_emit and original_emit is not None:
                    try:
                        engine.emit = original_emit
                    except Exception:
                        pass
        if lines_cache and isinstance(data.get("lines"), dict):
            for slot, line in data["lines"].items():
                if not isinstance(line, dict):
                    continue
                native_map = {
                    language: lines_cache[language][str(slot)]
                    for language in ui_i18n.SUPPORTED_LANGUAGES
                    if str(slot) in lines_cache.get(language, {})
                }
                if native_map:
                    line["native_profile_i18n"] = native_map

    def _redirect_protocol_stdout(self) -> int:
        protocol_fd = os.dup(1)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        if os.name == "nt":
            try:
                import msvcrt
                msvcrt.setmode(0, os.O_BINARY)
                msvcrt.setmode(protocol_fd, os.O_BINARY)
            except (ImportError, OSError):
                pass
        return protocol_fd

    def setup(self) -> None:
        data = self.data_dir
        core_dir = Path(__file__).resolve().parent.parent / "core"
        if not (core_dir / "carrier_app.py").is_file():
            raise SystemExit(66)
        sys.path.insert(0, str(core_dir))
        os.environ["CARRIER_CDN_BUNDLE_ROOT"] = str(data / "bundles")
        for key in ("CARRIER_CDN_INDEX_ROOT", "CARRIER_CDN_CACHE_ROOT", "CARRIER_CDN_METADATA_ROOT"):
            os.environ.pop(key, None)
        if self.bench:
            os.environ["CARRIER_CDN_DISABLE"] = "1"
            os.environ["CARRIER_CDN_OFFLINE"] = "1"
            os.environ["HOME"] = str(data / "home")
            os.environ["USERPROFILE"] = str(data / "home")

        import carrier_app as core
        import gui_backend
        import gui_polish
        import device_art
        import carrier_cdn.paths as cdn_paths
        import pymobiledevice3.lockdown as pmd_lockdown

        self.core = core
        self.gui_backend = gui_backend
        self.gui_polish = gui_polish
        self.device_art = device_art
        ru_recommendations.install_core_data(core)
        original_profile_warnings = core.profile_warnings

        def profile_warnings_for_ui(row, line, language="ru", preset=None, preset_mode="auto"):
            # Russian operator warnings belong to the Russian localization only.
            if language != "ru":
                return []
            return original_profile_warnings(
                row, line, language=language, preset=preset, preset_mode=preset_mode)

        core.profile_warnings = profile_warnings_for_ui

        if self.bench:
            state_dir = data / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            core.state_root = lambda: state_dir
        # Real mode keeps the core's shared device state directory on purpose:
        # the cross-process device.lock, bindings, baselines, receipts and
        # unfinished attempts must be the same journal as stable 7.0.1, so the
        # two UIs cannot mutate one iPhone concurrently or ignore each other's
        # unresolved attempts. Logs/cache/indexes/bundles stay isolated below.
        core.log_dir = lambda: (data / "logs")
        core.log_path = lambda: (data / "logs" / core._log_name())
        core._LOG_DIRS.clear()
        core._LOG_UNUSABLE.clear()
        cdn_paths._home = lambda: data / "home"

        # Core delete/clear_cache deliberately refuse CARRIER_CDN_* path
        # overrides. Redirect the path functions instead, keeping the exact
        # isolated layout (indexes, metadata, cdn-cache, bundles) without env
        # overrides; this preserves the core safety checks unchanged.
        def isolated_cache_root():
            return data / "cdn-cache"

        def isolated_data_root():
            return data

        cdn_paths.cdn_cache_root = isolated_cache_root
        cdn_paths.cdn_data_root = isolated_data_root
        cdn_paths.cache_root = isolated_cache_root
        cdn_paths.data_root = isolated_data_root
        import carrier_cdn.provider as cdn_provider
        cdn_provider.cdn_cache_root = isolated_cache_root
        cdn_provider.cdn_data_root = isolated_data_root
        import carrier_cdn.discovery as cdn_discovery
        cdn_discovery.cdn_data_root = isolated_data_root

        real_factory = pmd_lockdown.create_using_usbmux
        pmd_lockdown.create_using_usbmux = install_transport_guard(
            core, real_factory, data / "pairing-cache")

        if self.bench:
            import carrier_cdn.integration as cdn_integration
            from carrier_cdn.provider import DynamicProvider
            scenario = str(getattr(self.args, "test_scenario", "") or "")
            source_root = data / "bench-source"

            def local_fetcher(device, build, version, bundle, identifier, hardware, offline=False):
                from carrier_cdn.util import board_component
                from carrier_cdn.errors import DynamicError
                path = (source_root / str(device) / str(build) /
                        board_component(str(hardware)) / str(version) / str(bundle))
                if path.is_dir() and not path.is_symlink():
                    return path
                raise DynamicError("Локальный источник пакета недоступен")

            provider_holder = {"provider": None}
            def make_provider():
                if provider_holder["provider"] is None:
                    if scenario == "update":
                        provider_holder["provider"] = DynamicProvider(
                            index_root=data / "indexes", bundle_root=data / "bundles",
                            cache_root=data / "cdn-cache", offline=True)
                    else:
                        provider_holder["provider"] = DynamicProvider(
                            index_root=data / "indexes", bundle_root=None,
                            cache_root=data / "cdn-cache", offline=False,
                            fetcher=local_fetcher)
                return provider_holder["provider"]
            def reset_provider():
                provider_holder["provider"] = None
            cdn_integration.provider = make_provider
            cdn_integration.reset_provider = reset_provider
            self._setup_bench()

        self.engine = gui_backend.Engine(core=core, language=self.language)

    def _setup_bench(self) -> None:
        from unittest import mock
        import webbrowser
        try:
            from legacy_fixtures.fake_phone import FakePhone, Sim
        except ModuleNotFoundError:
            import importlib.util
            bench_path = Path(__file__).resolve().parent / "virtual_bench.py"
            if not bench_path.is_file():
                raise AdapterError("bench_unavailable", "Виртуальный стенд недоступен в этой сборке.")
            bench_spec = importlib.util.spec_from_file_location("cs_virtual_bench", bench_path)
            bench_module = importlib.util.module_from_spec(bench_spec)
            sys.modules[bench_spec.name] = bench_module
            bench_spec.loader.exec_module(bench_module)
            FakePhone, Sim = bench_module.FakePhone, bench_module.Sim

        data = self.data_dir
        home = data / "home"
        home.mkdir(parents=True, exist_ok=True)
        sims = [
            Sim("kOne", "250010000000001", "8970100000000000011", "250", "01",
                "com.apple.MTS_ru", "73.0"),
            Sim("kTwo", "250010000000002", "8970100000000000022", "250", "01",
                "com.apple.MTS_ru", "73.0"),
        ]
        scenario = str(getattr(self.args, "test_scenario", "") or "")
        if scenario == "update":
            os.environ["CARRIER_CDN_DISABLE"] = "0"
            sims = [Sim("kOne", "262010000000001", "8949010000000000011",
                        "262", "01", "com.apple.1and1_de", "72.0", user_active=True)]
            phone = FakePhone(product="iPhone19,2", hardware="V63AP",
                              ios="27.2.1", build="24B156", sims=sims)
        elif scenario == "ota22h352":
            os.environ["CARRIER_CDN_DISABLE"] = "1"
            os.environ["CARRIER_CDN_OFFLINE"] = "1"
            sims = [Sim("kOne", "250010000000001", "8970100000000000011",
                        "250", "01", "com.apple.MTS_ru", "64.0")]
            phone = FakePhone(product="iPhone14,3", hardware="D64AP",
                              ios="18.7.8", build="22H352", sims=sims)
        else:
            phone = FakePhone(product="iPhone16,1", hardware="D83AP",
                              ios="27.2.1", build="24B156", sims=sims)
        self.phone = phone
        restart_delay = getattr(self.args, "test_restart_delay", 0) or 0
        if isinstance(restart_delay, int) and restart_delay > 0:
            phone.restart_delay = restart_delay
        behaviours = str(getattr(self.args, "test_behaviours", "") or "")
        if behaviours:
            phone.behaviours = [item for item in behaviours.split(",") if item]
        restart_mode = str(getattr(self.args, "test_restart_mode", "") or "")
        if restart_mode:
            phone.restart_mode = restart_mode
        reset_answer = str(getattr(self.args, "test_reset_answer", "") or "")
        if reset_answer:
            phone.reset_answer = reset_answer
        log_mode = str(getattr(self.args, "test_log_mode", "") or "")
        if log_mode:
            phone.log_mode = log_mode
        absent_now = getattr(self.args, "test_absent_now", 0) or 0
        if isinstance(absent_now, int) and absent_now > 0:
            phone.absent_now = absent_now

        original_getaddrinfo = socket.getaddrinfo
        original_connect = socket.socket.connect
        original_connect_ex = socket.socket.connect_ex

        import ipaddress

        def is_loopback(host):
            text = str(host or "")
            if text.lower() in ("localhost", "localhost.localdomain"):
                return True
            try:
                return ipaddress.ip_address(text).is_loopback
            except ValueError:
                return False

        def deny(*args, **kwargs):
            raise OSError("Virtual bench: external socket connections are disabled")

        def guard_getaddrinfo(host, port, *args, **kwargs):
            if is_loopback(host):
                return original_getaddrinfo(host, port, *args, **kwargs)
            raise OSError("Virtual bench: external socket connections are disabled")

        def guard_connect(sock, address, *args, **kwargs):
            host = address[0] if isinstance(address, tuple) else address
            af_unix = getattr(socket, "AF_UNIX", None)
            if (af_unix is not None and sock.family == af_unix) or is_loopback(host):
                return original_connect(sock, address, *args, **kwargs)
            raise OSError("Virtual bench: external socket connections are disabled")

        def guard_connect_ex(sock, address, *args, **kwargs):
            host = address[0] if isinstance(address, tuple) else address
            af_unix = getattr(socket, "AF_UNIX", None)
            if (af_unix is not None and sock.family == af_unix) or is_loopback(host):
                return original_connect_ex(sock, address, *args, **kwargs)
            raise OSError("Virtual bench: external socket connections are disabled")

        self._stack.enter_context(mock.patch.object(Path, "home", return_value=home))
        self._stack.enter_context(mock.patch.object(socket, "getaddrinfo", guard_getaddrinfo))
        self._stack.enter_context(mock.patch.object(socket.socket, "connect", guard_connect))
        self._stack.enter_context(mock.patch.object(socket.socket, "connect_ex", guard_connect_ex))
        for method in ("open", "open_new", "open_new_tab"):
            self._stack.enter_context(mock.patch.object(webbrowser, method, return_value=False))
        self._stack.enter_context(phone.attached())
        core = self.core
        self._stack.enter_context(mock.patch.multiple(
            core, POLL_INTERVAL=0.01, VERIFY_TIMEOUT=1.0, RECONNECT_TIMEOUT=1.0,
            AFTER_SEND_TIMEOUT=1.0, REBOOT_DOWN_TIMEOUT=0.3, RESET_LOG_WAIT=0.5,
            RESET_LOG_SETTLE=0))
        if scenario == "update":
            self._seed_update_fixtures()
        elif scenario == "ota22h352":
            self._seed_ota_fixture()
        else:
            self._seed_bench_fixtures()

    def _seed_ota_fixture(self) -> None:
        """Reproduce iPhone14,3 iOS 18.7.8 (22H352): an AppleDB OTA-only build.

        The phone is on an OTA-only security build; a signed package downloaded
        for the preceding build is present in the cache.  It must still be
        selectable with an explicit compatibility warning.
        """
        import json as _json
        from carrier_cdn.cache import BundleCache
        data = self.data_dir
        metadata = data / "metadata"
        indexes = data / "indexes"
        metadata.mkdir(parents=True, exist_ok=True)
        indexes.mkdir(parents=True, exist_ok=True)
        ota_url = ("https://updates.cdn-apple.com/2026WinterFCS/patches/122-58429/"
                   "A3DA749C-65C5-435D-9B16-409F3AE4F800/"
                   "com_apple_MobileAsset_SoftwareUpdate/"
                   "c3de5ef289ba2b2b4cb072a3269e6789043c8ce7.zip")
        records = [{
            "osStr": "iOS", "version": "18.7.8", "build": "22H352",
            "released": "2026-04-22", "beta": False, "rc": False,
            "deviceMap": ["iPhone14,3"],
            "devices": {"iPhone14,3": {"ota": ota_url}},
            "sources": [],
        }]
        records_path = metadata / "ios-index.json"
        if not records_path.is_file():
            records_path.write_text(_json.dumps(records), encoding="utf-8")
        index_path = indexes / "iPhone16,1_22H351_d83.json"
        if not index_path.is_file():
            index_path.write_text(_json.dumps({
                "format": 1, "device": "iPhone16,1", "build": "22H351",
                "ios": "18.7.7", "hardware": "d83", "channel": "stable",
                "profiles": {"Vodafone_ro.bundle": {
                    "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                    "override_groups": [["d83"]],
                }},
            }), encoding="utf-8")
        current_index = indexes / "iPhone14,3_22H352_d64.json"
        if not current_index.is_file():
            current_index.write_text(_json.dumps({
                "format": 1, "device": "iPhone14,3", "build": "22H352",
                "ios": "18.7.8", "hardware": "d64", "channel": "stable",
                "profiles": {
                    "MTS_ru.bundle": {
                        "identifier": "com.apple.MTS_ru", "version": "73.0",
                        "override_groups": [["d64"]],
                    },
                    "Vodafone_ro.bundle": {
                        "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                        "override_groups": [["d64"]],
                    },
                },
            }), encoding="utf-8")
        core_catalog = Path(self.core.__file__).resolve().parent / "embedded_catalog"
        cache = BundleCache(data / "cdn-cache")
        for source, device, build, version, bundle, identifier, hardware in (
            (core_catalog / "vodafone-d83" / "Vodafone_ro.bundle",
             "iPhone16,1", "22H351", "73.0", "Vodafone_ro.bundle",
             "com.apple.Vodafone_ro", "D83AP"),
            (core_catalog / "vodafone-d83" / "Vodafone_ro.bundle",
             "iPhone14,3", "22H352", "73.0", "Vodafone_ro.bundle",
             "com.apple.Vodafone_ro", "D64AP"),
            (core_catalog / "mts-modern" / "MTS_ru.bundle",
             "iPhone14,3", "22H352", "73.0", "MTS_ru.bundle",
             "com.apple.MTS_ru", "D64AP"),
        ):
            try:
                cache.get(device, build, version, bundle, identifier, hardware=hardware)
            except Exception:
                cache.put(source, device, build, version, bundle, identifier,
                          "https://updates.cdn-apple.com/test-ota-cache.zip",
                          hardware=hardware)

    def _seed_update_fixtures(self) -> None:
        """Signed Apple bundles for the 1&1 DE 72.0 -> 73.0 update scenario."""
        import json as _json
        import shutil as _shutil
        data = self.data_dir
        core_root = Path(self.core.__file__).resolve().parent
        old_src = core_root / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new_src = core_root / "tests" / "fixtures" / "update_pair" / "new.bundle"
        if not old_src.is_dir() or not new_src.is_dir():
            raise AdapterError("bench_unavailable", "Сценарий обновления доступен только в сборке с тестовыми фикстурами.")
        device, hardware, board = "iPhone19,2", "V63AP", "v63"
        metadata = data / "metadata"
        indexes = data / "indexes"
        metadata.mkdir(parents=True, exist_ok=True)
        indexes.mkdir(parents=True, exist_ok=True)
        records_path = metadata / "ios-index.json"
        if not records_path.is_file():
            records = []
            for ios, build in (("27.2", "24B100"), ("27.2.1", "24B156")):
                url = f"https://updates.cdn-apple.com/{device}_{ios}_{build}_Restore.ipsw"
                records.append({
                    "osStr": "iOS", "version": ios, "build": build,
                    "released": "2020-01-01",
                    "sources": [{"type": "ipsw", "deviceMap": [device],
                                 "links": [{"url": url}]}],
                })
            records_path.write_text(_json.dumps(records), encoding="utf-8")
        for ios, build, version, source in (("27.2", "24B100", "72.0", old_src),
                                            ("27.2.1", "24B156", "73.0", new_src)):
            index_path = indexes / f"{device}_{build}_{board}.json"
            if not index_path.is_file():
                index_path.write_text(_json.dumps({
                    "format": 1, "device": device, "build": build, "ios": ios,
                    "hardware": board, "channel": "stable",
                    "profiles": {"1and1_de.bundle": {
                        "identifier": "com.apple.1and1_de", "version": version,
                        "override_groups": [[board]],
                    }},
                }), encoding="utf-8")
            destination = data / "bundles" / device / build / board / "1and1_de.bundle"
            if source.is_dir() and not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                _shutil.copytree(source, destination)

    def _seed_bench_fixtures(self) -> None:
        """Deterministic offline fixtures for local download/cache page tests."""
        import json as _json
        import shutil as _shutil
        data = self.data_dir
        metadata = data / "metadata"
        indexes = data / "indexes"
        sources = data / "bench-source"
        metadata.mkdir(parents=True, exist_ok=True)
        indexes.mkdir(parents=True, exist_ok=True)
        records_path = metadata / "ios-index.json"
        if not records_path.is_file():
            records = []
            for ios, build in (("27.2.1", "24B156"), ("27.2", "24B100")):
                url = f"https://updates.cdn-apple.com/iPhone16,1_{ios}_{build}_Restore.ipsw"
                records.append({
                    "osStr": "iOS", "version": ios, "build": build,
                    "released": "2020-01-01",
                    "sources": [{"type": "ipsw", "deviceMap": ["iPhone16,1"],
                                 "links": [{"url": url}]}],
                })
            records_path.write_text(_json.dumps(records), encoding="utf-8")
        index_path = indexes / "iPhone16,1_24B156_d83.json"
        if not index_path.is_file():
            index_path.write_text(_json.dumps({
                "format": 1, "device": "iPhone16,1", "build": "24B156",
                "ios": "27.2.1", "hardware": "d83", "channel": "stable",
                "profiles": {"Vodafone_ro.bundle": {
                    "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                    "override_groups": [["d83"]],
                }},
            }), encoding="utf-8")
        source = (Path(self.core.__file__).resolve().parent / "embedded_catalog" /
                  "vodafone-d83" / "Vodafone_ro.bundle")
        destination = sources / "iPhone16,1" / "24B156" / "d83" / "27.2.1" / "Vodafone_ro.bundle"
        if source.is_dir() and not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            _shutil.copytree(source, destination)

    def _replace_translator_locked(self, code: str) -> None:
        translator = getattr(self, "translator", None)
        if translator is not None and getattr(translator, "language", None) == code:
            return
        translator = ui_i18n.Translator(code)
        self.translator = translator
        writer = getattr(self, "writer", None)
        if writer is not None and hasattr(writer, "translator"):
            try:
                writer.translator = translator
            except Exception:
                pass

    def _replace_translator(self, code: str) -> None:
        with self._state_lock:
            self._replace_translator_locked(code)

    def _build_language_state_locked(self, include_rows: bool, allow_engine: bool) -> dict:
        engine = self.engine
        cached = (getattr(self, "_localized_views", None) or {}).get(self.language)
        if isinstance(cached, dict) and ("apn" in cached or "apn_help" in cached):
            help_text = str(cached.get("apn_help", "") or "")
            apn = cached.get("apn", {})
        elif allow_engine and getattr(engine, "language", self.language) == self.language:
            _active, help_text, apn = engine.preset_payload()
        else:
            lang_translator = self._translator_for_locked(self.language)
            help_text = ui_i18n.apn_help_text(None, self.language, False, lang_translator)
            apn = ui_i18n.apn_state(None, self.language, False, lang_translator)
        state = {
            "language": self.language,
            "apn_help": help_text,
            "apn": apn if isinstance(apn, dict) else {},
        }
        if isinstance(cached, dict) and include_rows:
            state["rows"] = cached.get("rows", [])
        return state

    def _apply_language_change(self, language: str, include_rows: bool = False,
                               background: bool = False) -> dict:
        code = ui_i18n.map_language_tag(language)
        if background:
            # Never wait for a worker's slow Engine view/refresh while answering
            # a background language switch. Publish adapter state immediately;
            # the worker applies the Engine language when it finishes.
            with self._state_lock:
                if getattr(self, "_engine_busy", False):
                    self._language_version = getattr(self, "_language_version", 0) + 1
                    self.language = code
                    self._replace_translator_locked(code)
                    self._pending_engine_language = code
                    return self._build_language_state_locked(
                        include_rows=include_rows, allow_engine=False)
        with self._state_lock:
            self._language_version = getattr(self, "_language_version", 0) + 1
            request_version = self._language_version
        with self._language_lock:
            with self._state_lock:
                if request_version != getattr(self, "_language_version", 0):
                    return self._build_language_state_locked(
                        include_rows=include_rows, allow_engine=False)
            applied = self.engine.set_language(code)
            with self._state_lock:
                if request_version != getattr(self, "_language_version", 0):
                    return self._build_language_state_locked(
                        include_rows=include_rows, allow_engine=False)
                self.language = applied
                self._replace_translator_locked(applied)
                self._pending_engine_language = None
            return self._build_language_state_locked(
                include_rows=include_rows, allow_engine=True)

    def _finish_engine_language(self) -> None:
        with self._language_lock:
            with self._state_lock:
                self._engine_busy = False
                pending = getattr(self, "_pending_engine_language", None)
                self._pending_engine_language = None
                language = self.language
            if pending is not None or getattr(self.engine, "language", language) != language:
                try:
                    self.engine.set_language(language)
                except Exception:
                    pass

    def _language_state(self, include_rows: bool = False) -> dict:
        with self._language_lock:
            with self._state_lock:
                return self._build_language_state_locked(
                    include_rows=include_rows, allow_engine=True)

    def hello_data(self) -> dict:
        engine = self.engine
        state = self._language_state()
        return {
            "app_version": APP_VERSION,
            "window_title": f"CarrierSelector {APP_VERSION}",
            "engine": f"CarrierSelector {APP_VERSION}",
            "python": platform.python_version(),
            "mode": "virtual-bench" if self.bench else "real",
            "writes_enabled": True,
            "data_dir": str(self.data_dir),
            "cache_dir": str(self.data_dir / "cdn-cache"),
            "logs_dir": str(self.data_dir / "logs"),
            "methods": list(ALLOWED_METHODS),
            "expert_mode": bool(engine.expert_mode),
            "model_names": dict(self.device_art.MODELS),
            "device_models": [{"product": p, "hardware": h, "name": self.device_art.model_name(p)}
                              for p, h in engine.device_models()],
            "apn_help": state["apn_help"],
            "apn": state["apn"],
            "language": state["language"],
        }

    def _decorate_view(self, view: dict) -> dict:
        data = jsonable(view)
        device = data.get("device")
        if isinstance(device, dict):
            device["name"] = self.device_art.model_name(device.get("product", ""))
        lines = data.get("lines")
        if isinstance(lines, dict):
            for line in lines.values():
                if not isinstance(line, dict):
                    continue
                operator = str(line.get("operator") or "")
                profile = str(line.get("profile") or "")
                status = str(line.get("status") or "")
                mcc = str(line.get("mcc") or "")
                mnc = str(line.get("mnc") or "")
                operator_map = {}
                for language in ui_i18n.SUPPORTED_LANGUAGES:
                    name = None
                    if mcc and mnc:
                        try:
                            name = self.core.operator_name({"mcc": mcc, "mnc": mnc}, language=language)
                        except Exception:
                            name = None
                    operator_map[language] = str(name or operator)
                line["operator_i18n"] = operator_map
                line["profile_i18n"] = self.translations(profile) if profile else {}
                line["status_i18n"] = self.translations(status) if status else {}
                fields_map = line.get("status_fields")
                if isinstance(fields_map, dict) and fields_map:
                    fields_i18n = {}
                    for language in ui_i18n.SUPPORTED_LANGUAGES:
                        lang_translator = self._translator_for(language)
                        fields_i18n[language] = {
                            str(key): ui_i18n.translate_log(str(value), lang_translator)
                            for key, value in fields_map.items()
                        }
                    line["status_fields_i18n"] = fields_i18n
        warning = str(data.get("warning") or "")
        data["warning_i18n"] = self.translations(warning) if warning else {}
        rows = data.get("rows") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            notes = row.get("notes")
            if isinstance(notes, dict):
                for slot, note_text in list(notes.items()):
                    if isinstance(note_text, str):
                        notes[slot] = self._strip_operator_flag_note(note_text, self.language)
            haystack = " ".join(str(row.get(key, "")) for key in
                                ("label", "identifier", "country", "version"))
            row["search"] = self.core.normalized_search(haystack)
        if isinstance(self.args.test_large_rows, int) and self.args.test_large_rows > len(rows):
            data["test_synthetic_rows"] = self.args.test_large_rows
        data["rows"] = rows
        data = self.engine.decorate_preset_fields(data)
        data.pop("preset_mode", None)
        data.pop("preset_active", None)
        self._cache_view_locales(data)
        return data

    def _validate_bind(self, args: dict):
        if not isinstance(args, dict) or set(args.keys()) not in ({"choices"}, {"choices", "expert"}):
            raise AdapterError("bad_request", "Некорректные аргументы bind.")
        if "expert" in args:
            if not isinstance(args["expert"], bool):
                raise AdapterError("bad_request", "Некорректный режим экспертной установки.")
            self.engine.set_expert_mode(args["expert"])
        choices = args.get("choices")
        if not isinstance(choices, dict) or not choices or len(choices) > 2:
            raise AdapterError("bad_request", "Список выбранных пакетов пуст или некорректен.")
        result = {}
        for slot, choice in choices.items():
            if slot not in ("kOne", "kTwo") or not isinstance(choice, dict):
                raise AdapterError("bad_request", "Недопустимый слот SIM.")
            if set(choice.keys()) != {"identifier", "version", "path"}:
                raise AdapterError("bad_request", "Некорректное описание пакета.")
            for key in ("identifier", "version", "path"):
                value = choice.get(key)
                if not isinstance(value, str) or not value or len(value) > 2000:
                    raise AdapterError("bad_request", "Некорректное поле пакета.")
            if len(choice["identifier"]) > 200 or len(choice["version"]) > 50:
                raise AdapterError("bad_request", "Слишком длинное имя пакета.")
            result[slot] = self.gui_backend.Choice(
                choice["identifier"], choice["version"], choice["path"])
        return result

    def _validate_slots(self, args: dict, key: str = "slots"):
        if set(args.keys()) != {key}:
            raise AdapterError("bad_request", "Некорректные аргументы операции.")
        slots = args.get(key)
        if not isinstance(slots, list) or not slots or len(slots) > 2:
            raise AdapterError("bad_request", "Не выбран ни один допустимый слот SIM.")
        if any(slot not in ("kOne", "kTwo") for slot in slots) or len(set(slots)) != len(slots):
            raise AdapterError("bad_request", "Недопустимый слот SIM.")
        return list(slots)

    def _validate_target(self, args: dict):
        if set(args.keys()) != {"target"}:
            raise AdapterError("bad_request", "Некорректные аргументы прошивки.")
        target = args.get("target")
        if not isinstance(target, dict) or set(target.keys()) != {"product", "hardware", "version", "build"}:
            raise AdapterError("bad_request", "Некорректное описание прошивки.")
        result = {}
        limits = {"product": 40, "hardware": 40, "version": 40, "build": 40}
        for key, limit in limits.items():
            value = target.get(key)
            if not isinstance(value, str) or not value or len(value) > limit:
                raise AdapterError("bad_request", "Некорректное поле прошивки.")
            result[key] = value
        return result

    def _validate_plan_apply(self, args: dict):
        if set(args.keys()) != {"plan_id", "slots"}:
            raise AdapterError("bad_request", "Некорректные аргументы применения плана.")
        plan_id = args.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id or len(plan_id) > 80:
            raise AdapterError("bad_request", "Некорректный идентификатор плана.")
        slots = args.get("slots")
        if not isinstance(slots, list) or not slots or len(slots) > 2:
            raise AdapterError("bad_request", "Не выбран ни один допустимый слот SIM.")
        if any(slot not in ("kOne", "kTwo") for slot in slots) or len(set(slots)) != len(slots):
            raise AdapterError("bad_request", "Недопустимый слот SIM.")
        return plan_id, list(slots)

    def _validate_cache_target(self, args: dict):
        if set(args.keys()) != {"target"}:
            raise AdapterError("bad_request", "Некорректные аргументы кеша.")
        target = args.get("target")
        if not isinstance(target, dict):
            raise AdapterError("bad_request", "Некорректное описание комплекта кеша.")
        allowed = {"product", "hardware", "version", "build"}
        if not set(target.keys()).issubset(allowed):
            raise AdapterError("bad_request", "Некорректное описание комплекта кеша.")
        result = {}
        for key in ("product", "hardware", "build"):
            value = target.get(key)
            if not isinstance(value, str) or not value or len(value) > 40:
                raise AdapterError("bad_request", "Некорректное поле комплекта кеша.")
            result[key] = value
        version = target.get("version", "")
        if not isinstance(version, str) or len(version) > 40:
            raise AdapterError("bad_request", "Некорректная версия комплекта кеша.")
        if version:
            result["version"] = version
        return result

    def _validate_model_args(self, args: dict):
        if set(args.keys()) != {"model"}:
            raise AdapterError("bad_request", "Некорректные аргументы модели.")
        model = args.get("model")
        if not isinstance(model, str) or not model or len(model) > 40:
            raise AdapterError("bad_request", "Некорректная модель iPhone.")
        return model

    def _safe_line(self, line):
        c = self.core
        line = line if isinstance(line, dict) else {}
        slot = str(line.get("slot", ""))
        operator = ""
        try:
            language = getattr(getattr(self, "translator", None), "language", "") or getattr(self, "language", "ru")
            operator = c.operator_name(line, language=language) or ""
        except TypeError:
            try:
                operator = c.operator_name(line) or ""
            except Exception:
                operator = ""
        except Exception:
            operator = ""
        if not operator:
            operator = str(line.get("operator") or line.get("carrier") or "")
        profile = str(line.get("profile") or "")
        if not profile:
            try:
                profile = c.carrier_name(line) or ""
            except Exception:
                profile = ""
        identifier = str(line.get("bundle_identifier") or "")
        if not profile:
            profile = identifier.removeprefix("com.apple.")
        version = str(line.get("bundle_version") or line.get("version") or "")
        try:
            usable = bool(c.valid_line(line))
        except Exception:
            usable = bool(line.get("usable", False))
        try:
            raw_status = c.line_status(line)
        except Exception:
            raw_status = str(line.get("status") or "")
        status = ui_i18n.translate_log(raw_status, self.translator)
        operator_map = {}
        for lang in ui_i18n.SUPPORTED_LANGUAGES:
            name = ""
            try:
                name = c.operator_name(line, language=lang) or ""
            except TypeError:
                try:
                    name = c.operator_name(line) or ""
                except Exception:
                    name = ""
            except Exception:
                name = ""
            operator_map[lang] = str(name or operator)
        return {
            "slot": slot, "operator": operator, "operator_i18n": operator_map,
            "profile": profile, "profile_i18n": self.translations(profile) if profile else {},
            "version": version,
            "mcc": str(line.get("mcc", "")), "mnc": str(line.get("mnc", "")),
            "usable": usable, "status": status,
            "status_i18n": self.translations(raw_status) if raw_status else {},
        }

    def _localized_payload_list(self, values) -> tuple[list[str], list[str]]:
        raw = [self.core.scrub(str(value)) for value in (values or [])]
        localized = [ui_i18n.translate_log(value, self.translator) for value in raw]
        return localized, raw

    def _safe_profile(self, profile):
        profile = profile if isinstance(profile, dict) else {}
        raw_label = self.core.scrub(str(profile.get("label") or profile.get("version") or ""))
        raw_compatibility = self.core.scrub(str(profile.get("compatibility") or ""))
        compatibility = ui_i18n.translate_log(raw_compatibility, self.translator)
        return {
            "label": ui_i18n.translate_log(raw_label, self.translator),
            "label_i18n": self.translations(raw_label),
            "identifier": str(profile.get("identifier") or ""),
            "version": str(profile.get("version") or ""),
            "compatibility": compatibility,
            "compatibility_i18n": self.translations(raw_compatibility),
            "channel": str(profile.get("channel") or ""),
            "legacy": bool(profile.get("legacy")),
        }

    def _store_plan(self, kind: str, plan: dict) -> str:
        plan_id = uuid.uuid4().hex
        with self._plan_lock:
            self._plans = {key: value for key, value in self._plans.items() if value[0] != kind}
            self._plans[plan_id] = (kind, plan)
            while len(self._plans) > 4:
                self._plans.pop(next(iter(self._plans)))
        return plan_id

    def _take_plan(self, plan_id: str, kind: str) -> dict:
        with self._plan_lock:
            item = self._plans.get(plan_id)
            if item is None or item[0] != kind:
                raise AdapterError("stale_plan", "План устарел; выполните проверку заново.")
            del self._plans[plan_id]
            return item[1]

    def _serialize_update_plan(self, plan: dict, plan_id: str) -> dict:
        updates = []
        for item in plan.get("updates") or []:
            changes, raw_changes = self._localized_payload_list(item.get("changes") or [])
            updates.append({
                "slot": str(item.get("slot") or ""),
                "line": self._safe_line(item.get("line") or {}),
                "profile": self._safe_profile(item.get("profile") or {}),
                "changes": changes,
                "changes_i18n": self.translations_list(raw_changes),
                "raw_changes": raw_changes,
            })
        blockers, raw_blockers = self._localized_payload_list(plan.get("blockers") or [])
        no_update, raw_no_update = self._localized_payload_list(plan.get("no_update") or [])
        warnings, raw_warnings = self._localized_payload_list(plan.get("warnings") or [])
        return {
            "plan_id": plan_id,
            "updates": updates,
            "blockers": blockers,
            "blockers_i18n": self.translations_list(raw_blockers),
            "raw_blockers": raw_blockers,
            "no_update": no_update,
            "no_update_i18n": self.translations_list(raw_no_update),
            "raw_no_update": raw_no_update,
            "warnings": warnings,
            "warnings_i18n": self.translations_list(raw_warnings),
            "raw_warnings": raw_warnings,
        }

    def _serialize_rollback_plan(self, plan: dict, plan_id: str) -> dict:
        updates = []
        for item in plan.get("updates") or []:
            updates.append({
                "slot": str(item.get("slot") or ""),
                "line": self._safe_line(item.get("line") or {}),
                "profile": self._safe_profile(item.get("profile") or {}),
                "resume_reset": bool(item.get("resume_reset")),
            })
        blockers, raw_blockers = self._localized_payload_list(plan.get("blockers") or [])
        no_rollback, raw_no_rollback = self._localized_payload_list(plan.get("no_rollback") or [])
        return {
            "plan_id": plan_id,
            "updates": updates,
            "blockers": blockers,
            "blockers_i18n": self.translations_list(raw_blockers),
            "raw_blockers": raw_blockers,
            "no_rollback": no_rollback,
            "no_rollback_i18n": self.translations_list(raw_no_rollback),
            "raw_no_rollback": raw_no_rollback,
        }

    def _outcome_result(self, code: int, outcome) -> dict:
        status = str(outcome.status)
        key = getattr(outcome, "message_key", "")
        if not isinstance(key, str):
            key = ""
        raw_args = {str(name): str(value) for name, value in (getattr(outcome, "message_args", ()) or ())}
        raw_message = self.core.scrub(str(outcome.message))
        args_i18n = {}
        message_i18n = {}
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            lang_translator = self._translator_for(language)
            lang_args = {name: ui_i18n.translate_log(value, lang_translator)
                         for name, value in raw_args.items()}
            args_i18n[language] = lang_args
            if key and lang_translator.has(key):
                message_i18n[language] = (lang_translator.t(key, **lang_args) if lang_args
                                          else lang_translator.t(key))
            else:
                message_i18n[language] = ui_i18n.translate_log(raw_message, lang_translator)
        current_language = getattr(self.translator, "language", "") or self.language
        localized_args = args_i18n.get(current_language, raw_args)
        data = {"status": status,
                "message": message_i18n.get(current_language, raw_message),
                "message_i18n": message_i18n}
        if key:
            data["message_key"] = key
            if localized_args:
                data["message_args"] = localized_args
                data["message_args_i18n"] = args_i18n
        return {"code": int(code), "outcome": data}

    def execute(self, request: Request):
        method = request.method
        if method == "hello" and getattr(self.args, "test_hang_once", False):
            marker = self.data_dir / "test-hang-once.done"
            if not marker.exists():
                try:
                    marker.write_text("1", encoding="utf-8")
                except OSError:
                    pass
                time.sleep(60)
        if method == "hello":
            if request.args:
                raise AdapterError("bad_request", "hello не принимает аргументов.")
            return self.hello_data()
        if method == "set_language":
            if (not isinstance(request.args, dict) or set(request.args.keys()) != {"language"}
                    or not isinstance(request.args.get("language"), str)):
                raise AdapterError("bad_request", "Некорректные аргументы языка.")
            return self._apply_language_change(request.args["language"])
        if method == "translate_logs":
            return self._translate_logs_payload(request.args)
        if method == "usb":
            if request.args:
                raise AdapterError("bad_request", "usb не принимает аргументов.")
            try:
                ids = tuple(str(value) for value in self.gui_polish.read_usb_ids())
            except Exception as exc:
                self.usb_seen_ids = None
                code = ""
                core_ref = getattr(self, "core", None)
                classifier = getattr(core_ref, "error_code", None)
                if callable(classifier):
                    try:
                        code = str(classifier(exc) or "")
                    except Exception:
                        code = ""
                translator = getattr(self, "translator", None)
                message = translator.t("adapter.usb_error") if translator is not None else "adapter.usb_error"
                if not message or message == "adapter.usb_error":
                    message = "Не удалось проверить подключение USB."
                raise AdapterError("usb_error", message, error_code=code) from None
            changed = self.usb_seen_ids != ids
            self.usb_seen_ids = ids
            count = len(ids)
            mismatch = False
            if count == 1 and self.engine.snapshot is not None:
                expected = str(getattr(self.engine, "last_read_usb_id", "") or "")
                mismatch = expected != ids[0]
            return {"count": count, "changed": changed, "mismatch": mismatch}
        if method == "view":
            if request.args:
                if (not isinstance(request.args, dict) or set(request.args.keys()) != {"expert"}
                        or not isinstance(request.args.get("expert"), bool)):
                    raise AdapterError("bad_request", "Некорректные аргументы view.")
            if request.args:
                self.engine.set_expert_mode(request.args["expert"])
            with self.engine.callbacks(request.emit, request.ask):
                view = self.engine.view()
            return self._decorate_view(view)
        if method == "device":
            if request.args:
                raise AdapterError("bad_request", "device не принимает аргументов.")
            with self.engine.callbacks(request.emit, request.ask):
                with self.core.device_operation_lock():
                    overview = self.engine.read()
            with self._language_lock:
                return self._decorate_view(self.engine.device_view(overview))
        if method == "expert_mode":
            if (not isinstance(request.args, dict) or set(request.args.keys()) != {"enabled"}
                    or not isinstance(request.args.get("enabled"), bool)):
                raise AdapterError("bad_request", "Некорректные аргументы экспертного режима.")
            self.engine.set_expert_mode(request.args["enabled"])
            return {"enabled": bool(self.engine.expert_mode)}
        if method == "refresh":
            if request.args:
                if (not isinstance(request.args, dict) or set(request.args.keys()) != {"expert"}
                        or not isinstance(request.args.get("expert"), bool)):
                    raise AdapterError("bad_request", "refresh не принимает аргументов.")
            if request.args:
                self.engine.set_expert_mode(request.args["expert"])
            with self.engine.callbacks(request.emit, request.ask):
                view = self.engine.refresh()
            self.last_usb_ids = (str(self.engine.last_read_usb_id),) if self.engine.last_read_usb_id else ()
            data = self._decorate_view(view)
            if isinstance(self.args.test_delay_ms, int) and self.args.test_delay_ms > 0:
                time.sleep(self.args.test_delay_ms / 1000.0)
            if isinstance(self.args.test_log_flood, int) and self.args.test_log_flood > 0:
                for index in range(self.args.test_log_flood):
                    request.emit(f"Тестовая строка журнала {index:05d}\n")
            return data
        if method == "bind":
            choices = self._validate_bind(request.args)
            self.write_started = False
            self._confirm_cards_i18n = self._build_confirm_cards_i18n(choices)
            try:
                with self.engine.callbacks(request.emit, request.ask):
                    self.write_started = True
                    code = self.engine.bind(choices)
            finally:
                self._confirm_cards_i18n = {}
            transcript = list(self.engine.transcript)
            outcome = self.gui_backend.operation_outcome("INSTALL", code, transcript, translator=self.translator)
            return self._outcome_result(code, outcome)
        if method == "reset":
            reset_args = request.args
            if (isinstance(reset_args, dict) and set(reset_args.keys()) == {"slots", "expert"}):
                if not isinstance(reset_args.get("expert"), bool):
                    raise AdapterError("bad_request", "Некорректный режим экспертной установки.")
                self.engine.set_expert_mode(reset_args["expert"])
                reset_args = {"slots": reset_args.get("slots")}
            slots = self._validate_slots(reset_args)
            with self.engine.callbacks(request.emit, request.ask):
                code = self.engine.reset(slots)
            outcome = self.gui_backend.operation_outcome("RESET", code, list(self.engine.transcript), translator=self.translator)
            return self._outcome_result(code, outcome)
        if method == "update_plan":
            if request.args:
                if (not isinstance(request.args, dict)
                        or set(request.args.keys()) != {"expert"}
                        or not isinstance(request.args.get("expert"), bool)):
                    raise AdapterError("bad_request", "Некорректные аргументы update_plan.")
                self.engine.set_expert_mode(request.args["expert"])
            with self.engine.callbacks(request.emit, request.ask):
                plan = self.engine.update_binding_plan()
            plan_id = self._store_plan("update", plan)
            return self._serialize_update_plan(plan, plan_id)
        if method == "update_apply":
            plan_id, slots = self._validate_plan_apply(request.args)
            chosen = []
            with self._plan_lock:
                item = self._plans.get(plan_id)
                if item is None or item[0] != "update":
                    raise AdapterError("stale_plan", "План устарел; выполните проверку заново.")
                full_plan = item[1]
                selected = set(slots)
                chosen = [entry for entry in (full_plan.get("updates") or [])
                          if entry.get("slot") in selected]
            if not chosen:
                raise AdapterError("empty_selection", "Не выбрана ни одна SIM для обновления.")
            with self._plan_lock:
                item = self._plans.get(plan_id)
                if item is None or item[0] != "update":
                    raise AdapterError("stale_plan", "План устарел; выполните проверку заново.")
                del self._plans[plan_id]
                filtered = dict(item[1], updates=chosen)
            with self.engine.callbacks(request.emit, request.ask):
                code = self.engine.update_binding_apply(filtered)
            outcome = self.gui_backend.operation_outcome("UPDATE", code, list(self.engine.transcript), translator=self.translator)
            return self._outcome_result(code, outcome)
        if method == "rollback_plan":
            if request.args:
                if (not isinstance(request.args, dict)
                        or set(request.args.keys()) != {"expert"}
                        or not isinstance(request.args.get("expert"), bool)):
                    raise AdapterError("bad_request", "Некорректные аргументы rollback_plan.")
                self.engine.set_expert_mode(request.args["expert"])
            with self.engine.callbacks(request.emit, request.ask):
                plan = self.engine.rollback_binding_plan()
            plan_id = self._store_plan("rollback", plan)
            return self._serialize_rollback_plan(plan, plan_id)
        if method == "rollback_apply":
            plan_id, slots = self._validate_plan_apply(request.args)
            with self._plan_lock:
                item = self._plans.get(plan_id)
                if item is None or item[0] != "rollback":
                    raise AdapterError("stale_plan", "План устарел; выполните проверку заново.")
                selected = set(slots)
                chosen = [entry for entry in (item[1].get("updates") or [])
                          if entry.get("slot") in selected]
                if not chosen:
                    raise AdapterError("empty_selection", "Не выбрана ни одна SIM для отката.")
                del self._plans[plan_id]
                filtered = dict(item[1], updates=chosen)
            with self.engine.callbacks(request.emit, request.ask):
                code = self.engine.rollback_binding_apply(filtered)
            outcome = self.gui_backend.operation_outcome("ROLLBACK", code, list(self.engine.transcript), translator=self.translator)
            return self._outcome_result(code, outcome)
        if method == "firmware_list":
            model = self._validate_model_args(request.args)
            rows = []
            for record in self.engine.firmware_list(model) or []:
                if not isinstance(record, dict):
                    continue
                rows.append({
                    "device": str(record.get("device") or model),
                    "version": str(record.get("version") or ""),
                    "build": str(record.get("build") or ""),
                    "released": str(record.get("released") or ""),
                    "channel": str(record.get("channel") or "stable"),
                    "ota": bool(record.get("ota") or record.get("ota_urls")),
                })
            return {"model": model, "rows": rows}
        if method == "target_cache":
            target = self._validate_target(request.args)
            summary = self.engine.cached_target_summary(dict(target))
            return {"target": target, "summary": summary}
        if method == "download":
            target = self._validate_target(request.args)
            self.engine.validate_target(dict(target))
            delay_ms = getattr(self.args, "test_download_delay_ms", 0) or 0
            delay = delay_ms / 1000.0 if isinstance(delay_ms, int) and delay_ms > 0 else 0.0
            def progress(done, total, ok, failed):
                request.progress(int(done), int(total), int(ok), int(failed))
                if delay and request.stop_event.wait(delay):
                    return
            with self.engine.callbacks(request.emit, request.ask):
                result = self.engine.download(dict(target), request.stop_event.is_set, progress)
            data = {
                "done": int(result.get("done", 0)),
                "total": int(result.get("total", 0)),
                "ok": int(result.get("ok", 0)),
                "failed": int(result.get("failed", 0)),
                "canceled": bool(result.get("canceled")),
                "cache_summary": result.get("cache_summary") or {},
                "target": dict(target),
            }
            return data
        if method == "cache_inventory":
            if request.args:
                raise AdapterError("bad_request", "cache_inventory не принимает аргументов.")
            rows = []
            for row in self.engine.cache_inventory() or []:
                if not isinstance(row, dict):
                    continue
                rows.append({
                    "product": str(row.get("product") or ""),
                    "hardware": str(row.get("hardware") or ""),
                    "build": str(row.get("build") or ""),
                    "ios": str(row.get("ios") or ""),
                    "count": int(row.get("count") or 0),
                    "total": None if row.get("total") is None else int(row["total"]),
                    "matched": None if row.get("matched") is None else int(row["matched"]),
                    "note": self.core.scrub(str(row.get("note") or "")),
                })
            return {"rows": rows}
        if method == "cache_delete":
            target = self._validate_cache_target(request.args)
            with self.engine.callbacks(request.emit, request.ask):
                outcome = self.engine.delete_cache_set(dict(target))
            return self._outcome_result(0, outcome)
        if method == "cache_clear":
            if request.args:
                raise AdapterError("bad_request", "cache_clear не принимает аргументов.")
            with self.engine.callbacks(request.emit, request.ask):
                outcome = self.engine.clear_cache()
            return self._outcome_result(0, outcome)
        if method == "saved_log":
            if request.args:
                raise AdapterError("bad_request", "saved_log не принимает аргументов.")
            text = self._read_saved_log()
            return {"text": text}
        raise AdapterError("bad_request", "Неизвестный метод.")

    def _read_saved_log(self) -> str:
        c = self.core
        try:
            path = c.log_path()
        except Exception:
            path = None
        if path is None:
            return self.translator.t("journal.saved_missing")
        try:
            path = Path(path)
            if not path.is_file():
                return self.translator.t("journal.saved_missing")
            with path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                start = max(0, size - 512000)
                handle.seek(start)
                raw = handle.read(512000)
            if start > 0:
                cut = raw.find(b"\n")
                if 0 <= cut < len(raw) - 1:
                    raw = raw[cut + 1:]
            text = raw.decode("utf-8", errors="replace")
            return ui_i18n.translate_log_json(c.scrub(text), self.translator)
        except Exception:
            return self.translator.t("journal.saved_read_failed")

    def _send(self, req: Request, data=None, error: Exception | None = None) -> None:
        if error is None:
            final = {"id": req.id, "type": "final", "success": True, "data": data,
                     "code": "", "message": ""}
        else:
            error_code = ""
            if isinstance(error, AdapterError):
                code = error.code
                message = str(error)
                error_code = getattr(error, "error_code", "") or ""
            elif isinstance(error, self.core.BuildError):
                code = "build_error"
                message = self.core.explain_error(error)
            elif isinstance(error, (ConnectionError, OSError, TimeoutError)):
                code = "network"
                message = self.core.explain_error(error)
            else:
                code = "error"
                message = self.core.explain_error(error)
            if not error_code:
                classifier = getattr(getattr(self, "core", None), "error_code", None)
                if callable(classifier):
                    try:
                        error_code = str(classifier(error) or "")
                    except Exception:
                        error_code = ""
            translator = getattr(self, "translator", None)
            raw_message = self.core.scrub(message or "Не удалось завершить операцию.")[:1700]
            if error_code:
                key = f"adapter.error.{error_code}"
                if translator is not None and translator.has(key):
                    message = translator.t(key)
                else:
                    message = ui_i18n.translate_log(raw_message, translator)
            else:
                message = ui_i18n.translate_log(raw_message, translator)
            final = {"id": req.id, "type": "final", "success": False, "data": None,
                     "code": code, "error_code": error_code, "message": message,
                     "raw_message": raw_message}
        self.writer.enqueue_final(final)

    def _worker(self, req: Request) -> None:
        data = None
        error: BaseException | None = None
        try:
            try:
                data = self.execute(req)
            except BaseException as exc:  # never let an exception kill the adapter silently
                error = exc
        finally:
            req.flush_buffered_warnings()
            self._finish_engine_language()
        # Clear the active slot before the final response becomes visible, so a
        # client that immediately sends its next serialized request after reading
        # final never observes a stale busy state.
        with self._active_lock:
            if self._active is req:
                self._active = None
        try:
            self._send(req, data=data, error=error)
        except Exception:
            pass

    def _reject_active_confirm(self) -> None:
        with self._active_lock:
            active = self._active
        if active is not None:
            active.reject_pending()

    def _handle_line(self, line: bytes) -> bool:
        """Returns False when input is invalid and the request channel must close."""
        if len(line) > MAX_REQUEST_LINE:
            return False
        try:
            text = line.decode("utf-8")
            data = json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return False
        if type(data) is not dict:
            return False
        request_id = data.get("id")
        method = data.get("method")
        args = data.get("args", {})
        if type(request_id) is not int or type(method) is not str or type(args) is not dict:
            return False
        if method in ("answer", "stop"):
            with self._active_lock:
                active = self._active
            if active is not None and active.id == request_id:
                if method == "answer":
                    nonce = args.get("nonce")
                    approved = args.get("approved")
                    if isinstance(nonce, str) and isinstance(approved, bool):
                        active.answer(nonce, approved)
                else:
                    active.stop()
            return True
        if method not in ALLOWED_METHODS:
            self.writer.enqueue_required({"id": request_id, "type": "final", "success": False,
                                          "code": "bad_request",
                                          "message": ui_i18n.translate_log("Метод не разрешён.", self.translator),
                                          "data": None})
            return True
        with self._active_lock:
            if self._active is not None:
                busy = True
                awaiting_confirm = bool(getattr(self._active, "awaiting_confirm", False))
            else:
                busy = False
                awaiting_confirm = False
                req = Request(request_id, method, args, self)
                self._active = req
                self._active_thread = threading.Thread(
                    target=self._worker, args=(req,), name="CarrierAdapterWorker", daemon=False)
        if busy:
            if method in ("set_language", "translate_logs"):
                try:
                    if method == "set_language":
                        if (not isinstance(args, dict) or set(args.keys()) != {"language"}
                                or not isinstance(args.get("language"), str)):
                            raise AdapterError("bad_request", "Некорректные аргументы языка.")
                        data = self._apply_language_change(
                            args["language"], include_rows=True, background=True)
                    else:
                        data = self._translate_logs_payload(args)
                    self.writer.enqueue_required({"id": request_id, "type": "final", "success": True,
                                                  "data": data, "code": "", "message": ""})
                except AdapterError as exc:
                    self.writer.enqueue_required({"id": request_id, "type": "final", "success": False,
                                                  "code": exc.code,
                                                  "message": ui_i18n.translate_log(str(exc), self.translator),
                                                  "data": None})
                except Exception:
                    self.writer.enqueue_required({"id": request_id, "type": "final", "success": False,
                                                  "code": "error",
                                                  "message": self.translator.t("adapter.error.request_failed"),
                                                  "data": None})
            else:
                self.writer.enqueue_required({"id": request_id, "type": "final", "success": False,
                                              "code": "busy",
                                              "message": self.translator.t("adapter.error.busy"),
                                              "data": None})
            return True
        with self._state_lock:
            self._engine_busy = True
        self._active_thread.start()
        return True

    def run(self) -> int:
        protocol_fd = self._redirect_protocol_stdout()
        self.writer = ProtocolWriter(protocol_fd, on_lost=self._reject_active_confirm,
                                     translator=self.translator)
        try:
            self.setup()
        except SystemExit:
            self.writer.mark_lost()
            return 66
        except Exception:
            self.writer.enqueue_final({"id": 0, "type": "final", "success": False,
                                       "code": "startup",
                                       "message": self.translator.t("adapter.error.startup_failed"),
                                       "data": None})
            self.writer.close()
            return 65

        buffer = bytearray()
        input_bad = False
        eof = False
        input_queue = None
        if os.name == "nt":
            import queue as queue_module
            input_queue = queue_module.Queue()

            def read_stdin() -> None:
                while True:
                    try:
                        data = os.read(0, 65536)
                    except OSError:
                        data = b""
                    input_queue.put(data if data else None)
                    if not data:
                        return

            threading.Thread(target=read_stdin, name="CarrierAdapterInput", daemon=True).start()
        while True:
            if self.writer.lost:
                break
            if input_queue is not None:
                try:
                    chunk = input_queue.get(timeout=0.1)
                except Exception:
                    continue
                if chunk is None:
                    eof = True
                    break
            else:
                try:
                    readable, _, _ = select.select([0], [], [], 0.1)
                except (OSError, ValueError):
                    break
                if self.writer.lost:
                    break
                if not readable:
                    continue
                try:
                    chunk = os.read(0, 65536)
                except OSError:
                    eof = True
                    break
                if not chunk:
                    eof = True
                    break
            buffer.extend(chunk)
            while True:
                newline = buffer.find(b"\n")
                if newline < 0:
                    break
                line = bytes(buffer[:newline])
                del buffer[:newline + 1]
                if not self._handle_line(line):
                    input_bad = True
                    self.writer.mark_lost()
                    break
            if input_bad:
                break
            if len(buffer) > MAX_REQUEST_LINE:
                input_bad = True
                self.writer.mark_lost()
                break
        if eof and buffer.strip():
            if not self._handle_line(bytes(buffer)):
                input_bad = True
                self.writer.mark_lost()
        if eof:
            self._reject_active_confirm()
        with self._active_lock:
            thread = self._active_thread
        if thread is not None and thread.is_alive():
            thread.join()
        self.writer.close()
        try:
            self._stack.close()
        except Exception:
            pass
        return 0 if not input_bad else 0


def parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--virtual-bench", action="store_true")
    parser.add_argument("--test-large-rows", type=int, default=0)
    parser.add_argument("--test-log-flood", type=int, default=0)
    parser.add_argument("--test-delay-ms", type=int, default=0)
    parser.add_argument("--test-cancel-confirm-ms", type=int, default=0)
    parser.add_argument("--test-restart-delay", type=int, default=0)
    parser.add_argument("--test-scenario", default="")
    parser.add_argument("--test-behaviours", default="")
    parser.add_argument("--test-restart-mode", default="")
    parser.add_argument("--test-reset-answer", default="")
    parser.add_argument("--test-log-mode", default="")
    parser.add_argument("--test-absent-now", type=int, default=0)
    parser.add_argument("--test-download-delay-ms", type=int, default=0)
    parser.add_argument("--test-hang-once", action="store_true")
    parser.add_argument("--lang", default="")
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        raise SystemExit(64)
    extra = (args.test_large_rows or args.test_log_flood or args.test_delay_ms or
             args.test_cancel_confirm_ms or args.test_restart_delay or
             args.test_scenario or args.test_behaviours or args.test_restart_mode or
             args.test_reset_answer or args.test_log_mode or args.test_absent_now or
             args.test_download_delay_ms or args.test_hang_once)
    if extra and not args.virtual_bench:
        raise SystemExit(64)
    if args.test_scenario not in ("", "default", "update", "ota22h352"):
        raise SystemExit(64)
    behaviours = [item for item in str(args.test_behaviours).split(",") if item]
    if any(item not in ("ok", "reject", "drop", "ignore", "reject_masked", "early_revert") for item in behaviours):
        raise SystemExit(64)
    if args.test_restart_mode and args.test_restart_mode not in ("ok", "refuse", "silent"):
        raise SystemExit(64)
    if args.test_reset_answer and args.test_reset_answer not in ("reject", "accept"):
        raise SystemExit(64)
    if args.test_log_mode and args.test_log_mode not in ("ok", "broken", "silent"):
        raise SystemExit(64)
    if args.test_absent_now < 0 or args.test_download_delay_ms < 0:
        raise SystemExit(64)
    if len(args.lang) > 64 or any(ord(ch) < 32 for ch in args.lang):
        raise SystemExit(64)
    return args


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    adapter = Adapter(args)
    return adapter.run()


if __name__ == "__main__":
    raise SystemExit(main())
