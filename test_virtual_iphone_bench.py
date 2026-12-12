import threading
import unittest
import socket
import os
from pathlib import Path
from virtual_iphone_bench import VirtualIPhoneBench

class VirtualIPhoneBenchTests(unittest.TestCase):
    def test_real_engine_read_and_gui_refresh(self):
        with VirtualIPhoneBench() as b:
            view=b.refresh_view()
            self.assertEqual(view['device']['product'],'iPhone16,1')
            self.assertIn('MTS',b.app.sim_labels['kOne'].cget('text'))
            for name in b.app.pages:
                b.app.show_page(name);b.root_window.update()
                self.assertEqual(b.app.current_page,name)

    def test_navigation_works_during_background_read(self):
        with VirtualIPhoneBench() as b:
            release=threading.Event()
            b.app.start('Тестовая фоновая операция',lambda:release.wait(1),mode='read')
            b.app.show_page('Настройки');b.root_window.update()
            self.assertEqual(b.app.current_page,'Настройки')
            release.set();self.assertTrue(b.pump(2, lambda: not b.app.busy))
            self.assertFalse(b.app.busy)

    def test_usb_loss_restores_gui(self):
        with VirtualIPhoneBench() as b:
            b.phone.absent_now=1
            b.app.refresh()
            b.pump(1.5,lambda:not b.app.busy)
            self.assertFalse(b.app.busy)
            self.assertIsNone(b.app.view)

class VirtualOperationTests(unittest.TestCase):
    def test_install_through_real_engine_and_fake_transport(self):
        with VirtualIPhoneBench() as b:
            code=b.install_first_profile()
            self.assertEqual(code, 0)
            view=b.refresh_view()
            self.assertTrue(view['lines']['kOne']['usable'])
            self.assertTrue(b.phone.sims[0].user_active)
            self.assertEqual((b.phone.sims[0].bundle, b.phone.sims[0].version),
                             ('com.apple.Vodafone_ro', '73.0'))
            self.assertEqual(b.phone.sent_selectors, [b.phone.sims[0].selector])
            self.assertFalse(b.phone.orphans)

    def test_native_lookup_with_local_metadata_and_saved_baseline(self):
        import json
        from unittest.mock import patch
        with VirtualIPhoneBench(dual_sim=True) as b:
            self.assertEqual(b.install_first_profile(),0)
            view=b.refresh_view()
            self.assertEqual(view['lines']['kOne']['baseline_profile'],'MTS_ru 73.0')
            self.assertIn('Не определён',view['lines']['kOne']['native_profile'])
            # Synthetic firmware metadata ONLY for the simulated phone. It is
            # not evidence of an actual Apple IPSW and must never ship in the app.
            indexes=b.root/'indexes';indexes.mkdir(exist_ok=True)
            (indexes/'iPhone16,1_24B156_d83.json').write_text(json.dumps({
                'format':1,'device':'iPhone16,1','build':'24B156','ios':'27.2.1','hardware':'d83',
                'profiles':{'MTS_ru.bundle':{'identifier':'com.apple.MTS_ru','version':'73.0','override_groups':[]}},
                'numeric_aliases':{'25001':'MTS_ru.bundle'}
            }))
            with patch.dict(os.environ,{'CARRIER_CDN_DISABLE':'0'}):
                view=b.engine.view()
            self.assertEqual(view['lines']['kOne']['native_profile'],'MTS_ru 73.0 или новее')
            self.assertEqual(view['lines']['kTwo']['native_profile'],'MTS_ru 73.0 или новее')
            self.assertEqual(view['lines']['kOne']['baseline_profile'],'MTS_ru 73.0')

    def test_reset_through_real_engine_and_fake_transport(self):
        with VirtualIPhoneBench() as b:
            self.assertEqual(b.install_first_profile(), 0)
            self.assertTrue(b.phone.sims[0].user_active)
            code=b.reset_sim()
            self.assertEqual(code, 0)
            self.assertFalse(b.phone.sims[0].user_active)
            self.assertEqual((b.phone.sims[0].bundle, b.phone.sims[0].version), b.phone.sims[0].system)
            self.assertEqual(b.phone.resets, 1)

class VirtualLifecycleTests(unittest.TestCase):
    def test_update_and_rollback_plans_are_safe_without_newer_packages(self):
        # The lean 7.0.0 catalog ships a single version per operator, so the
        # virtual phone cannot exercise a real UPDATE/ROLLBACK pair. The plans
        # must stay harmless: nothing offered, no recovery, no transport call.
        with VirtualIPhoneBench() as b:
            self.assertEqual(b.install_first_profile(), 0)
            update = b.engine.update_binding_plan()
            self.assertEqual(update.get('updates'), [])
            rollback = b.engine.rollback_binding_plan()
            self.assertEqual(rollback.get('updates'), [])
            self.assertEqual(b.phone.resets, 0)

    def test_dual_sim_install_and_reset_stay_independent(self):
        with VirtualIPhoneBench(dual_sim=True) as b:
            self.assertEqual(b.install_first_profile(), 0)
            self.assertTrue(b.phone.sims[0].user_active)
            self.assertFalse(b.phone.sims[1].user_active)
            self.assertEqual(b.reset_sim(), 0)
            self.assertFalse(b.phone.sims[0].user_active)
            self.assertEqual((b.phone.sims[1].bundle, b.phone.sims[1].version),
                             b.phone.sims[1].system)
            self.assertEqual(b.phone.resets, 1)

    def test_usb_reconnect_restores_the_view(self):
        with VirtualIPhoneBench() as b:
            b.refresh_view()
            b.phone.absent_now = 1
            b.app.refresh()
            b.pump(1.5, lambda: not b.app.busy)
            self.assertIsNone(b.app.view)
            b.phone.absent_now = 0
            b.app.refresh()
            self.assertTrue(b.pump(3, lambda: not b.app.busy))
            self.assertIsNotNone(b.app.view)
            self.assertEqual(b.app.view['device']['product'], 'iPhone16,1')

    def test_cache_page_refresh_without_phone(self):
        with VirtualIPhoneBench() as b:
            b.phone.absent_now = 1
            b.app.show_page('Управление кешем')
            b.app.refresh_cache_inventory()
            self.assertTrue(b.pump(3, lambda: not b.app.busy))
            self.assertEqual(b.app.cache_rows, {})
            self.assertIn('Скачанных комплектов', b.app.inventory_summary.cget('text'))

class VirtualIsolationTests(unittest.TestCase):
    def test_dual_sim_read(self):
        with VirtualIPhoneBench(dual_sim=True) as b:
            view = b.refresh_view()
            self.assertEqual(set(view["lines"]), {"kOne", "kTwo"})
            self.assertTrue(all(line["usable"] for line in view["lines"].values()))
            self.assertNotEqual(b.phone.sims[0].selector, b.phone.sims[1].selector)
            self.assertTrue(view["catalog_ready"])

    def test_external_network_connections_are_blocked(self):
        real_home = Path.home()
        previous_offline = os.environ.get("CARRIER_CDN_OFFLINE")
        with VirtualIPhoneBench() as b:
            self.assertEqual(Path.home(), b.root / "home")
            self.assertEqual(os.environ["CARRIER_CDN_OFFLINE"], "1")
            from carrier_cdn import integration
            provider = integration.provider()
            self.assertTrue(provider.offline)
            self.assertEqual(provider.index_root, b.root / "indexes")
            with socket.socket() as sock:
                with self.assertRaisesRegex(OSError, "Virtual bench"):
                    sock.connect(("203.0.113.1", 1))
            # Loopback stays available because Windows asyncio builds its
            # self-pipe through a loopback socketpair.
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                with socket.socket() as client:
                    client.connect(listener.getsockname())
        self.assertEqual(Path.home(), real_home)
        self.assertEqual(os.environ.get("CARRIER_CDN_OFFLINE"), previous_offline)


class VirtualGuiOperationTests(unittest.TestCase):
    def test_install_cancel_via_gui_button(self):
        with VirtualIPhoneBench(dual_sim=True) as b:
            view = b.refresh_view()
            self.assertTrue(view["catalog_ready"])
            self.assertIn("Vodafone_ro 73.0", b.app.choice_maps["kOne"])
            b.app.plan_vars["kOne"].set("Vodafone_ro 73.0")
            b.app.bind_button.invoke()
            self.assertTrue(b.pump(5, lambda: b.app.pending_confirm is not None))
            frame = b.app.confirm_frame

            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)

            buttons = [w for w in descendants(frame)
                       if w.winfo_class() == "TButton" and w.cget("text") == "Отмена"]
            self.assertEqual(len(buttons), 1)
            buttons[0].invoke()
            self.assertTrue(b.pump(5, lambda: not b.app.busy))
            self.assertIsNone(b.app.pending_confirm)
            self.assertIsNone(b.app.confirm_frame)
            self.assertIsNone(b.app.confirm_reply)
            self.assertFalse(frame.winfo_exists())
            self.assertEqual(b.phone.sent_selectors, [])
            self.assertEqual(b.phone.restarts, 0)
            self.assertFalse(any(sim.user_active for sim in b.phone.sims))


if __name__ == "__main__":
    unittest.main()
