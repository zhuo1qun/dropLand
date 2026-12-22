"""GTK tests for Xvfb. Device names, files and network events are fixtures."""

import os
import threading
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.environ.get("DROPLAND_TEST_UI") == "1", "Run in an isolated X display")
class ShelfTests(unittest.TestCase):
    def setUp(self):
        import dropland

        self.app = dropland
        prefs = patch.object(
            dropland.preferences, "read", side_effect=dropland.preferences.DEFAULTS.copy
        )
        prefs.start()
        self.addCleanup(prefs.stop)
        self.s = dropland.Shelf()
        self.s.animate = False
        self.s.expand()

    def tearDown(self):
        self.s.cancel_timer()
        self.s.w.destroy()
        self.s.tip.destroy()

    def test_width(self):
        s = self.s
        for n in [0, 1, 2, 3, 7, 10, 0]:
            s.files = [f"/example/{i}.jpg" for i in range(n)]
            s.refresh()
            self.assertEqual(s.size[0], 388 + 98 * max(0, min(7, n) - 2))
            self.assertEqual(s.clear_btn.get_sensitive(), bool(n))

    def test_pending_switch(self):
        s = self.s
        s.receiver_row()
        s.plan = None
        sw = s.receive_btn
        sw.set_sensitive(True)
        with patch.object(threading.Thread, "start"):
            sw.set_active(True)
            self.assertTrue(sw.get_active())
            self.assertFalse(sw.get_state())
            self.assertTrue(sw.get_sensitive())
            sw.set_active(False)
            self.assertTrue(s.job.is_set())
            s.update(s.job, "ready", 600)
            self.assertFalse(sw.get_state())

    def test_accent_after_ready(self):
        s = self.s
        s.receiver_row()
        s.plan = None
        sw = s.receive_btn
        sw.set_sensitive(True)
        with patch.object(threading.Thread, "start"):
            sw.set_active(True)
            s.update(s.job, "ready", 600)
            self.assertTrue(sw.get_state())
            sw.set_active(False)
            self.assertFalse(sw.get_active())

    def test_thumbnail(self):
        import tempfile
        import time
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "图片.png"
            pb = self.app.GdkPixbuf
            pix = pb.Pixbuf.new(pb.Colorspace.RGB, False, 8, 400, 200)
            pix.fill(0x1199AAFF)
            pix.savev(str(path), "png", [], [])
            self.s.files = [str(path)]
            self.s.refresh()
            self.s.refresh()  # cancel the first tile
            tile = self.s.rows.get_children()[0].get_child()
            image = tile.get_child().get_children()[0]
            deadline = time.monotonic() + 2
            while image.get_pixbuf() is None and time.monotonic() < deadline:
                self.app.GLib.MainContext.default().iteration(False)
                time.sleep(0.005)
            preview = image.get_pixbuf()
            self.assertIsNotNone(preview)
            self.assertEqual((preview.get_width(), preview.get_height()), (76, 38))
            self.assertEqual(preview.get_pixels()[:3], bytes.fromhex("1199aa"))

    def test_recenter_before_first_hover(self):
        import time
        from types import SimpleNamespace
        from unittest.mock import Mock

        s = self.s
        s.hide()
        monitor = Mock()
        bounds = SimpleNamespace(x=0, width=1280)
        work = SimpleNamespace(y=32, width=1280)
        monitor.get_geometry.return_value = bounds
        monitor.get_workarea.return_value = work

        def pump(seconds):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                context = self.app.GLib.MainContext.default()
                while context.pending() and time.monotonic() < until:
                    context.iteration(False)
                time.sleep(0.005)

        pump(0.2)  # Finish mapping the original popup before simulating resize.
        with patch.object(s, "primary_monitor", return_value=monitor):
            s.place()
            pump(0.1)
            self.assertEqual(tuple(s.tip.get_position()), (540, 32))
            s.display_changed()
            pump(0.06)
            bounds.width = 1600
            pump(0.25)
            self.assertEqual(tuple(s.tip.get_position()), (700, 32))
            self.assertFalse(s.open)
            work.width = 1600
            work.y = 36
            s.display_changed()
            pump(0.1)
            self.assertEqual(tuple(s.tip.get_position()), (700, 36))

    def test_paste(self):
        from pathlib import Path
        from unittest.mock import Mock

        a, s = self.app, self.s
        clip = a.Gtk.Clipboard.get(a.Gdk.SELECTION_CLIPBOARD)
        clip.set_text("中文\n第二行", -1)
        s.paste_btn.clicked()
        self.assertEqual(len(s.files), 1)
        self.addCleanup(s.clip_dir.cleanup)
        path = Path(s.files[0])
        self.assertEqual(path.read_text(), "中文\n第二行")
        pix = a.GdkPixbuf.Pixbuf.new(a.GdkPixbuf.Colorspace.RGB, True, 8, 10, 10)
        pix.fill(0xFF00FFFF)
        clip.set_image(pix)
        s.paste_btn.clicked()
        self.assertEqual(len(s.files), 2)
        self.assertTrue(Path(s.files[-1]).read_bytes().startswith(b"\x89PNG"))
        sel = Mock()
        sel.get_data.return_value = "<p>第一段</p><b>加粗</b>".encode()
        s.paste_html(clip, sel)
        self.assertEqual(Path(s.files[-1]).read_text(), "第一段\n加粗")
        s.clear()
        sel.get_data.return_value = ("cut\n" + path.as_uri() + "\n" + path.as_uri()).encode()
        s.paste_files(clip, sel)
        self.assertEqual(s.files, [str(path)])
        self.assertTrue(path.exists())

    def test_file_labels(self):
        for title in ("A&B.pdf", "包.tar.gz", ".env", "旅行计划" * 6 + ".docx"):
            label = self.app.file_label(title)
            self.assertEqual(label.get_text(), title)
            self.assertTrue(label.get_line_wrap())
            self.assertEqual(label.get_lines(), 2)
            self.assertEqual(tuple(label.get_size_request()), (80, 30))
            self.assertEqual(label.get_halign(), self.app.Gtk.Align.CENTER)
            self.assertEqual((label.get_xalign(), label.get_yalign()), (0.5, 0.5))
            self.assertEqual(label.get_ellipsize(), self.app.Pango.EllipsizeMode.MIDDLE)

    def test_network_prompt(self):
        s = self.s
        plan = ("profile", "02:00:00:00:00:01", 44, "wlan0", True)
        s.finish("切换信道后可接收", None, [plan])
        self.assertIn("未加密", s.extra.get_children()[0].get_text())
        self.assertIsNone(s.job)
        with (
            patch.object(s, "available", return_value=True),
            patch.object(threading.Thread, "start"),
        ):
            s.extra.get_children()[-1].get_children()[0].clicked()
            self.assertTrue(s.receive_btn.get_active())
            self.assertFalse(s.receive_btn.get_state())
            s.receive_btn.set_active(False)
            self.assertTrue(s.job.is_set())

    def test_changed_plan_requires_confirmation(self):
        a, s = self.app, self.s
        plan = ("profile", "02:00:00:00:00:01", 44, "wlan0", True)
        with (
            patch.object(a, "channel_options", return_value=[plan]),
            patch.object(a.WifiSession, "activate") as activate,
            patch.object(a.GLib, "idle_add") as idle,
        ):
            for paths in (None, ["example"]):
                s.run(threading.Event(), paths, (*plan[:-1], False))
                self.assertEqual(idle.call_args.args[-1], [plan])
                activate.assert_not_called()

    def test_recheck(self):
        s = self.s
        s.receiver_row()
        s.ready_menu(s.menu_id, None, None, "当前网络不支持隔空投送")
        self.assertEqual(s.extra.get_children()[0].get_children()[0].get_label(), "重新检测")

    def test_search_guidance(self):
        s = self.s
        s.job = threading.Event()
        for channel in (None, 149):
            s.update(s.job, "searching", channel)
            hints = s.extra.get_children()
            self.assertIn("无需连接同一 Wi-Fi", hints[0].get_text())
            self.assertIn("所有人 10 分钟", hints[1].get_text())
            self.assertEqual("149" in s.note.get_text(), channel is not None)
        hints[-1].get_children()[0].clicked()
        self.assertTrue(s.job.is_set())

    def test_retry_channel(self):
        a, s = self.app, self.s
        current = ("profile", "", 149, "wlan0", False)
        other = ("profile", "02:00:00:00:00:01", 44, "wlan0", False)
        with (
            patch.object(a, "channel_options", return_value=[current, other]),
            patch.object(a.WifiSession, "activate") as activate,
            patch.object(a.GLib, "idle_add") as idle,
            patch.object(a.Path, "exists", return_value=True),
            patch.object(a.sp, "Popen") as spawn,
        ):
            s.run(threading.Event(), ["example"], None)
            spawn.assert_not_called()
            self.assertEqual(idle.call_args.args[-1], [current, other])
            proc = spawn.return_value.__enter__.return_value
            proc.communicate.side_effect = [("mode shared", ""), ("", "")]
            proc.returncode = 0
            s.run(threading.Event(), ["example"], current)
            self.assertEqual(spawn.call_args.args[0][-2:], ["--seconds", "14"])
            self.assertEqual(idle.call_args.args[-1], [other, current])
            activate.assert_not_called()
        s.finish("重试", ["example"], [other, current])
        buttons = s.extra.get_children()[-1].get_children()
        with patch.object(s, "start") as start:
            buttons[1].clicked()
            start.assert_called_once_with(["example"], current)

    def test_live_preferences(self):
        s = self.s
        s.files = [f"/example/{i}.jpg" for i in range(8)]
        s.refresh()
        with patch.object(
            self.app.preferences, "read", return_value=dict(s.prefs, slots=4, hover=0)
        ):
            s.reload_settings()
        self.assertEqual(s.size[0], 388 + 2 * 98)
        s.enter_tip()
        self.assertFalse(s.hover)

    def test_external_tools(self):
        s = self.s
        api = self.app.integrations
        with patch.object(api.Integration, "binary", return_value="/fixture/mapp-desktop"):
            s.build_tools()
            self.assertEqual(len(s.tools.get_children()), 5)
            s.prefs["hidden"] = ["mapp:board"]
            s.build_tools()
            self.assertEqual(len(s.tools.get_children()), 4)
            with patch.object(api.Gio.Subprocess, "new") as launch:
                api.MAPP.dispatch(None, ["/tmp/a b", "/tmp/c"], False, None)
                self.assertEqual(
                    launch.call_args.args[0][1:], ["--import-note", "/tmp/a b", "/tmp/c"]
                )
                api.MAPP.dispatch(api.MAPP.actions[-1], [], True, None)
                self.assertEqual(launch.call_args.args[0][-1], "--quit")
        for key in ("", "desktop:missing-application-432.desktop"):
            s.prefs["external"] = key
            s.build_tools()
            self.assertIsNone(s.integration)
            self.assertIsNone(s.right_slide.drag_dest_get_target_list())
