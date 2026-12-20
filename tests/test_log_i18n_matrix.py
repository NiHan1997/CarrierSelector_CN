"""Comprehensive localization, log translation, TZ/DST, and adapter-buffer matrix tests.

Strictly outside ``engine/core/``; never modifies core files or release artifacts.
"""
from __future__ import annotations

import json
import os
import re
import string
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "engine" / "core"
BRIDGE_DIR = ROOT / "engine" / "bridge"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import i18n as ui_i18n  # noqa: E402

CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
FORMATTER = string.Formatter()


def _placeholders(template: str) -> set[str]:
    names: set[str] = set()
    for _literal, field_name, _spec, _conv in FORMATTER.parse(template):
        if field_name is not None:
            names.add(field_name)
    return names


class LocaleSchemaAndParityTests(unittest.TestCase):
    def test_validate_locales_and_exact_key_placeholder_parity(self) -> None:
        self.assertEqual(ui_i18n.validate_locales(), [])
        en = json.loads((ROOT / "engine" / "locales" / "en.json").read_text(encoding="utf-8"))
        ru = json.loads((ROOT / "engine" / "locales" / "ru.json").read_text(encoding="utf-8"))
        zh = json.loads((ROOT / "engine" / "locales" / "zh.json").read_text(encoding="utf-8"))
        self.assertEqual(len(en), 762)
        self.assertEqual(len(ru), 762)
        self.assertEqual(len(zh), 762)
        self.assertEqual(set(en.keys()), set(ru.keys()))
        self.assertEqual(set(en.keys()), set(zh.keys()))

        en_cjk = {}
        ru_cjk = {}
        for key in sorted(en.keys()):
            en_val = en[key]
            ru_val = ru[key]
            zh_val = zh[key]
            # Check balanced format braces and exact placeholder parity (supports plural dicts)
            if isinstance(en_val, dict) and isinstance(ru_val, dict) and isinstance(zh_val, dict):
                en_phs = set().union(*(_placeholders(v) for v in en_val.values()))
                ru_phs = set().union(*(_placeholders(v) for v in ru_val.values()))
                zh_phs = set().union(*(_placeholders(v) for v in zh_val.values()))
                self.assertEqual(en_phs, ru_phs, f"plural placeholder mismatch for {key}: en={en_phs} ru={ru_phs}")
                self.assertEqual(en_phs, zh_phs, f"plural placeholder mismatch for {key}: en={en_phs} zh={zh_phs}")
                for v in (*en_val.values(), *ru_val.values()):
                    self.assertIsInstance(v, str, key)
                    self.assertIsNone(CJK_RE.search(v), f"CJK in plural {key}: {v}")
                for v in zh_val.values():
                    self.assertIsInstance(v, str, key)
                    self.assertIsNone(CYRILLIC_RE.search(v), f"Cyrillic in zh plural {key}: {v}")
            else:
                self.assertIsInstance(en_val, str, key)
                self.assertIsInstance(ru_val, str, key)
                self.assertIsInstance(zh_val, str, key)
                en_ph = _placeholders(en_val)
                ru_ph = _placeholders(ru_val)
                zh_ph = _placeholders(zh_val)
                self.assertEqual(en_ph, ru_ph, f"placeholder mismatch for {key}: en={en_ph} ru={ru_ph}")
                self.assertEqual(en_ph, zh_ph, f"placeholder mismatch for {key}: en={en_ph} zh={zh_ph}")
                if CJK_RE.search(en_val):
                    en_cjk[key] = en_val
                if CJK_RE.search(ru_val):
                    ru_cjk[key] = ru_val

        self.assertEqual(en_cjk, {"language.chinese": "简体中文"})
        self.assertEqual(ru_cjk, {"language.chinese": "简体中文"})

        for lang_name, data in (("en", en), ("zh", zh)):
            cyr = {}
            for k, v in data.items():
                if isinstance(v, str) and CYRILLIC_RE.search(v):
                    cyr[k] = v
                elif isinstance(v, dict):
                    for pk, pv in v.items():
                        if isinstance(pv, str) and CYRILLIC_RE.search(pv):
                            cyr[f"{k}.{pk}"] = pv
            self.assertEqual(cyr, {"language.russian": "Русский"}, lang_name)

    def test_log_templates_have_no_obsolete_menu_refs_or_gluing(self) -> None:
        for fname in ("en.json", "ru.json", "zh.json"):
            data = json.loads((ROOT / "engine" / "locales" / fname).read_text(encoding="utf-8"))
            for key, value in data.items():
                if not key.startswith("log.") or not isinstance(value, str):
                    continue
                for bad in ("Пункт 3", "Пункт 4", "пункт 3", "пункт 4", "уже разрешена",
                            "профили главный экран", "сброс раздел"):
                    self.assertNotIn(bad, value, f"{fname}:{key}: {value}")
        for fname in ("en.json", "zh.json"):
            data = json.loads((ROOT / "engine" / "locales" / fname).read_text(encoding="utf-8"))
            for key in ("backend.evidence_unreadable", "backend.binding_unreadable", "log.reboot_manually"):
                for bad in ("item 3", "item 4", "пункт 3", "пункт 4"):
                    self.assertNotIn(bad, data[key].lower(), f"{fname}:{key}: {data[key]}")


class RealLogTranslationAndPurityTests(unittest.TestCase):
    REAL_LINES = [
        "Чтение данных iPhone и SIM…",
        "Каталог получен: 2756 пакетов",
        "12:00:00 Каталог получен: 100 пакетов",
        "ВНИМАНИЕ: Пакет из iOS 27.2.1; текущая iOS 27.3 (24C69) — возможна несовместимость.",
        "ВНИМАНИЕ: Кеш: пакет из iOS 27.2.1 (24B156), текущая iOS 27.3 (24C69) — возможна несовместимость.",
        "ВНИМАНИЕ: на SIM 1 сейчас активен ранее установленный пакет MTN_cy 74.0, а MTN_cy 73.0 — более старая версия. Поверх нашего пакета iOS может такую версию не принять: удалить её и включить встроенный профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). Надёжный порядок: сначала верните исходный профиль (пункт 3), затем установите MTN_cy 73.0. Телефон не изменён. Продолжено в экспертном режиме.",
        "ВНИМАНИЕ: на SIM 2 сейчас активен ранее установленный пакет VimpelCom_ru 74.0, а Vodafone_tr 73.0 — более старая версия. Поверх нашего пакета iOS может такую версию не принять: удалить её и включить встроенный профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). Надёжный порядок: сначала верните исходный профиль (пункт 3), затем установите Vodafone_tr 73.0. Телефон не изменён. Продолжено в экспертном режиме.",
        "Ожидание iPhone после перезагрузки (осталось 60 с): сейчас SIM 1 VimpelCom_ru 74.0, SIM 2 MTS_ru 74.0; ожидается SIM 1 MTN_cy 73.0, SIM 2 Vodafone_tr 73.0.",
        "iPhone ответил после перезагрузки, но оставил другие профили — вероятное отклонение или откат версии (запись попытки остаётся pending).",
        "ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён.",
        "  Последний этап: перезагрузка выполнена, профили не подтверждены.",
        "  Сейчас на iPhone:",
        "    SIM 1: MTN_cy 74.0 (нужен MTN_cy 73.0)",
        "    SIM 2: Vodafone_tr 74.0 (нужен Vodafone_tr 73.0)",
        "RETRY разрешает повтор только тогда, когда запись этой попытки уже разрешена.",
        "Сама перезагрузка и совпадение текущего профиля с отправленным запрет не снимают:",
        "ответьте Q, проверьте профили пунктом 4, при необходимости выполните сброс",
        "пунктом 3 — он снимает запрет и записывает SIM как свободную.",
        "Для повторной отправки введите RETRY (или Q):",
        "Отменено; телефон не изменён.",
    ]

    def test_all_real_lines_translate_cleanly_in_en_ru_and_fallback(self) -> None:
        ru_tr = ui_i18n.Translator("ru")
        en_tr = ui_i18n.Translator("en")
        fb_tr = ui_i18n.Translator("de")  # non-ru fallback -> en

        for raw in self.REAL_LINES:
            raw_copy = str(raw)
            ru_out = ui_i18n.translate_log(raw, ru_tr)
            self.assertNotIn("профили главный экран", ru_out, raw)
            self.assertNotIn("сброс раздел", ru_out, raw)
            self.assertNotIn("уже разрешена", ru_out, raw)
            self.assertNotIn("(2026-12-19 08:39 UTC)", ru_out, raw)

            for label, tr in (("en", en_tr), ("de->en", fb_tr)):
                out = ui_i18n.translate_log(raw, tr)
                self.assertNotIn("Message details are unavailable in English", out, f"{label}: {raw} -> {out}")
                self.assertIsNone(CYRILLIC_RE.search(out), f"{label}: {raw} -> {out}")
                self.assertNotIn("★", out, out)
                self.assertNotIn("internet.mts.ru", out, out)
                self.assertNotIn("(2026-12-19 08:39 UTC)", out, out)

            self.assertEqual(raw, raw_copy)

    def test_downgrade_variants_cli_gui_and_expert_mode(self) -> None:
        import gui_backend

        variants = [
            (
                "на SIM 1 сейчас активен отправленный ранее пакет исходного профиля MTS_ru 74.0, "
                "а MTS_ru 73.0 — более старая версия. iOS может не принять такую версию поверх пакета. "
                "Надёжный порядок: сначала выполните сброс (пункт 3) — он удаляет пакет, — затем "
                "установите MTS_ru 73.0. Телефон не изменён",
                ("SIM 1", "MTS_ru 74.0", "MTS_ru 73.0"),
            ),
            (
                "на SIM 1 сейчас активен ранее установленный пакет MTN_cy 74.0, а MTN_cy 73.0 — "
                "более старая версия. Поверх нашего пакета iOS может такую версию не принять: "
                "удалить её и включить встроенный профиль (так было на iPhone 15 Pro с Telia_dk 68.0 "
                "поверх Vodafone_ro 73.0). Надёжный порядок: сначала верните исходный профиль "
                "(пункт 3), затем установите MTN_cy 73.0. Телефон не изменён",
                ("SIM 1", "MTN_cy 74.0", "MTN_cy 73.0", "Telia_dk 68.0", "Vodafone_ro 73.0"),
            ),
            (
                "на SIM 2 записан отправленный ранее пакет VimpelCom_ru 74.0, а сейчас определяется "
                "MTS_ru 74.0. Привязка пакета к SIM не подтверждена, поэтому более старая версия "
                "Vodafone_tr 73.0 не отправляется. Порядок: сначала выполните сброс (пункт 3), затем "
                "установите Vodafone_tr 73.0. Телефон не изменён",
                ("SIM 2", "VimpelCom_ru 74.0", "MTS_ru 74.0", "Vodafone_tr 73.0"),
            ),
        ]
        en_tr = ui_i18n.Translator("en")
        for base, tokens in variants:
            candidates = (
                base,
                gui_backend.gui_message(base),
                "ВНИМАНИЕ: " + base + ". Продолжено в экспертном режиме.",
                gui_backend.gui_message("ВНИМАНИЕ: " + base + ". Продолжено в экспертном режиме."),
            )
            for raw in candidates:
                raw_copy = str(raw)
                out = ui_i18n.translate_log(raw, en_tr)
                self.assertIsNone(CYRILLIC_RE.search(out), out)
                self.assertNotIn("Message details are unavailable in English", out, out)
                self.assertNotIn("item 3", out.lower(), out)
                self.assertNotIn("пункт 3", out.lower(), out)
                self.assertFalse(ui_i18n._is_en_recommendation_hint(out), out)
                self.assertIn("RESET", out, out)
                self.assertIn("Reset bindings", out, out)
                for tok in tokens:
                    self.assertIn(tok, out, f"missing {tok} in {out}")
                if "Продолжено в экспертном режиме." in raw:
                    self.assertIn("Continued in expert mode.", out, out)
                self.assertEqual(raw, raw_copy)

    def test_unresolved_attempt_variants_cli_and_gui_install_and_reset(self) -> None:
        import carrier_app as c
        import gui_backend

        sim1 = {
            "slot": "kOne", "mcc": "250", "mnc": "01",
            "bundle_identifier": "com.apple.MTS_ru", "bundle_version": "74.0",
        }
        sim2 = {
            "slot": "kTwo", "mcc": "250", "mnc": "99",
            "bundle_identifier": "com.apple.VimpelCom_ru", "bundle_version": "74.0",
        }
        variants = [
            c.unresolved_attempt_message(sim1, "MTN_cy 73.0", {"reason": "carrier-install", "identity": sim1}),
            c.unresolved_attempt_message(sim2, "Vodafone_tr 73.0", {"reason": "reset-sent", "identity": sim2}),
        ]
        en_tr = ui_i18n.Translator("en")
        for raw in variants:
            for src in (raw, gui_backend.gui_message(raw)):
                out = ui_i18n.translate_log(src, en_tr)
                self.assertIsNone(CYRILLIC_RE.search(out), out)
                self.assertNotIn("Message details are unavailable in English", out, out)
                self.assertIn("RESET", out, out)

    def test_special_characters_multiline_crlf_and_future_lines_never_crash(self) -> None:
        en_tr = ui_i18n.Translator("en")
        ru_tr = ui_i18n.Translator("ru")
        inputs = [
            "",
            None,
            "Operator (Test) [v1+2*3.4\\5] ok\r\nSecond line",
            "A" * 5000,
            "CommCenter[iPhone20,1] iOS 28.0 (25A100): custom os_trace event\r\n",
            "ВНИМАНИЕ: неизвестная будущая строка iOS 28.0 (25A100) [test+1]",
            json.dumps({"nested": {"a": [1, None, "★ Рекомендуемый для МТС (MCC 250): APN internet.mts.ru"]}}, ensure_ascii=False),
        ]
        for item in inputs:
            raw_before = item
            ru_out = ui_i18n.translate_log(item, ru_tr)
            en_out = ui_i18n.translate_log(item, en_tr)
            self.assertIsInstance(ru_out, str)
            self.assertIsInstance(en_out, str)
            self.assertEqual(item, raw_before)
            if isinstance(item, str) and item.startswith("{"):
                j_en = ui_i18n.translate_log_json(item, en_tr)
                self.assertIsNone(CYRILLIC_RE.search(j_en), j_en)
                self.assertNotIn("★", j_en)
                self.assertNotIn("internet.mts.ru", j_en)

    def test_idempotency_no_double_timezone_shift_or_duplicate_offset(self) -> None:
        raw = "ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён."
        ru_tr = ui_i18n.Translator("ru")
        en_tr = ui_i18n.Translator("en")
        ru1 = ui_i18n.translate_log(raw, ru_tr)
        ru2 = ui_i18n.translate_log(ru1, ru_tr)
        # Switching RU -> EN in the app always retranslates from raw (not from display ru1).
        en1 = ui_i18n.translate_log(raw, en_tr)
        en2 = ui_i18n.translate_log(en1, en_tr)
        self.assertEqual(ru1, ru2)
        self.assertEqual(en1, en2)
        self.assertEqual(ru1.count("(UTC"), 1, ru1)
        self.assertEqual(en1.count("(UTC"), 1, en1)
        self.assertEqual(en2.count("(UTC"), 1, en2)
        self.assertIn("(2026-12-19 08:39 UTC)", raw)


class LanguageDetectionAndDstTests(unittest.TestCase):
    def test_os_language_resolution_matrix(self) -> None:
        cases = (
            ("ru_RU.UTF-8", "ru"),
            ("ru-RU", "ru"),
            ("en_US.UTF-8", "en"),
            ("en-GB", "en"),
            ("de_DE.UTF-8", "en"),
            ("C", "en"),
            ("POSIX", "en"),
            ("", "en"),
        )
        for tag, expected in cases:
            self.assertEqual(ui_i18n.resolve_language(os_languages=[tag]), expected, tag)
            self.assertEqual(ui_i18n.resolve_language(env=tag), expected, f"env={tag}")
        self.assertEqual(ui_i18n.resolve_language(saved="en", cli="ru", os_languages=["ru_RU.UTF-8"]), "en")
        self.assertEqual(ui_i18n.resolve_language(cli="ru", os_languages=["en_US.UTF-8"]), "ru")

    def test_utc_to_local_dst_and_midnight_rollover(self) -> None:
        if not hasattr(time, "tzset"):
            self.skipTest("time.tzset() unavailable")
        old_tz = os.environ.get("TZ")
        cases = (
            ("UTC", "2026-12-19 23:30", "2026-12-19 23:30 (UTC+00:00)"),
            ("Europe/Moscow", "2026-12-19 23:30", "2026-12-20 02:30 (UTC+03:00)"),
            ("America/New_York", "2026-12-19 01:30", "2026-12-18 20:30 (UTC-05:00)"),
            ("America/New_York", "2026-07-15 12:00", "2026-07-15 08:00 (UTC-04:00)"),
        )
        try:
            for tz_name, stamp, expected in cases:
                os.environ["TZ"] = tz_name
                time.tzset()
                self.assertEqual(ui_i18n._format_utc_to_local(stamp), expected, f"{tz_name} {stamp}")
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

    def test_flush_on_phase_boundary_and_retry_raw_matching(self) -> None:
        import adapter as adapter_mod

        short_w = "ВНИМАНИЕ: Пакет из iOS 27.2.1; текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        events: list[dict] = []

        class DummyWriter:
            lost = False

            def enqueue(self, obj: dict) -> bool:
                events.append(obj)
                return True

        dummy_adapter = SimpleNamespace(
            translator=ui_i18n.Translator("en"),
            language="en",
            writer=DummyWriter(),
            core=SimpleNamespace(scrub=lambda s: str(s)),
            _active_lock=threading.Lock(),
            _active=None,
            _finish_engine_language=lambda: None,
        )
        req = adapter_mod.Request(3, "bind", {}, dummy_adapter)
        req.emit(short_w)
        self.assertEqual(events, [])
        req.emit("План:\n")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["raw"], short_w)
        self.assertIsNone(CYRILLIC_RE.search(events[0]["text"]), events[0]["text"])
        self.assertEqual(adapter_mod.first_confirm_word("Для повторной отправки введите RETRY (или Q):"), "RETRY")
        self.assertEqual(adapter_mod.first_confirm_word("Confirm resending this plan (or click Cancel):"), "CONFIRM")

    def test_adapter_translate_logs_handles_mixed_jsonl_plain_and_edge_cases(self) -> None:
        import adapter as adapter_mod

        mixed = [
            json.dumps(
                {
                    "ts": "2026-12-19T08:39:32Z",
                    "event": "plan",
                    "mcc": "250",
                    "expert_mode": True,
                    "message": "ВНИМАНИЕ: Кеш: пакет из iOS 27.2.1 (24B156), текущая iOS 27.3 (24C69) — возможна несовместимость.",
                },
                ensure_ascii=False,
            ),
            "12:00:00 Каталог получен: 100 пакетов",
            "",
            "{broken json ВНИМАНИЕ: тест",
            '["ВНИМАНИЕ: тест", 1, 2]',
        ]
        mixed_before = list(mixed)
        en_tr = ui_i18n.Translator("en")
        ru_tr = ui_i18n.Translator("ru")

        def make_fake_adapter(active_lang: str):
            active_tr = en_tr if active_lang == "en" else ru_tr
            emitted: list[dict] = []

            class DummyWriter:
                def enqueue_required(self, obj: dict) -> bool:
                    emitted.append(obj)
                    return True

            fake = SimpleNamespace(
                translator=active_tr,
                language=active_lang,
                writer=DummyWriter(),
                _state_lock=threading.Lock(),
                _active_lock=threading.Lock(),
                _active=SimpleNamespace(awaiting_confirm=False),
                _other_translators={},
                _translator_for=lambda code: en_tr if code == "en" else ru_tr,
            )
            fake._translate_logs_payload = lambda a: adapter_mod.Adapter._translate_logs_payload(fake, a)
            return fake, emitted

        # Test idle branch (execute -> _translate_logs_payload) and busy branch (_handle_line)
        for active_lang in ("en", "ru"):
            fake, emitted = make_fake_adapter(active_lang)
            # 1) Direct payload helper with active language
            res = adapter_mod.Adapter._translate_logs_payload(fake, {"texts": mixed})
            out = res["texts"]
            self.assertEqual(len(out), len(mixed))
            if active_lang == "en":
                parsed = json.loads(out[0])
                self.assertEqual(parsed["mcc"], "250")
                self.assertTrue(parsed["expert_mode"])
                self.assertIn("24B156", parsed["message"])
                self.assertIn("24C69", parsed["message"])
                self.assertIsNone(CYRILLIC_RE.search(parsed["message"]))
                self.assertNotIn("Message details are unavailable in English", out[0])
                self.assertEqual(out[1], "12:00:00 Catalog loaded: 100 bundles")
                self.assertEqual(out[2], "")
                self.assertIsNone(CYRILLIC_RE.search(out[3]))
                self.assertIsNone(CYRILLIC_RE.search(out[4]))
            else:
                self.assertEqual(out, mixed)

            # 2) Busy fast-path (_handle_line) with explicit language override
            target = "en" if active_lang == "ru" else "ru"
            line_bytes = json.dumps(
                {"id": 99, "method": "translate_logs", "args": {"texts": mixed, "language": target}}
            ).encode("utf-8")
            self.assertTrue(adapter_mod.Adapter._handle_line(fake, line_bytes))
            self.assertEqual(len(emitted), 1)
            self.assertTrue(emitted[0]["success"], emitted[0])
            busy_out = emitted[0]["data"]["texts"]
            if target == "en":
                self.assertEqual(busy_out[1], "12:00:00 Catalog loaded: 100 bundles")
                self.assertIn("24B156", json.loads(busy_out[0])["message"])
                self.assertIsNone(CYRILLIC_RE.search(busy_out[0]))
            else:
                self.assertEqual(busy_out, mixed)

        # Invalid language rejected
        fake, _ = make_fake_adapter("en")
        with self.assertRaises(adapter_mod.AdapterError):
            adapter_mod.Adapter._translate_logs_payload(fake, {"texts": ["ok"], "language": "xx"})
        self.assertEqual(mixed, mixed_before)


if __name__ == "__main__":
    unittest.main()
