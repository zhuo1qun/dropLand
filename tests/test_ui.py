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
            self.assertEqual(s.size[0], 412 + 123 * max(0, min(7, n) - 2))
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
