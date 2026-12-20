"""Offline regression tests. Never activate a radio or touch real profiles."""

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import airdrop
import wifi


class Discovery(unittest.TestCase):
    def test_same_name(self):
        peers = list(airdrop.browse('a "Phone" ([fe80::1]:8771)\nb "Phone" ([fe80::2]:8771)'))
        self.assertEqual([p[0] for p in peers], ["a", "b"])

    def test_offer(self):
        request = '"设备" ("iPhone") wants to send:\n  "IMG 01.jpg" public.jpeg 2048 bytes\naccept? [y/N] '
        self.assertEqual(airdrop.parse_offer(request.encode()), ("设备", ["IMG 01.jpg"]))
        self.assertIsNone(
            airdrop.parse_offer(
                b'"A" ("B") wants to send:\n  "https://example.org/"\naccept? [y/N] '
            )
        )

    def test_receive(self):
        with TemporaryDirectory() as td:
            folder = Path(td) / "received"
            cli = Path(td) / "fake-owly"
            cli.write_text("""#!/usr/bin/python3
import sys,time
from pathlib import Path
assert '--accept' not in sys.argv
print('receiving as "example"',file=sys.stderr,flush=True)
print('"Test" ("iPhone") wants to send:',file=sys.stderr)
print('  "photo.jpg" public.jpeg 4 bytes',file=sys.stderr)
print('accept? [y/N] ',file=sys.stderr,end='',flush=True)
if sys.stdin.readline().strip()=='y':
 path=Path(sys.argv[sys.argv.index('--dir')+1])/'photo.jpg'
 path.write_bytes(b'test')
 print(path,flush=True)
time.sleep(2)
""")
            cli.chmod(0o700)
            for accept in [False, True]:
                opened = []

                def notify(event, *args, accept=accept, opened=opened):
                    if event == "offer":
                        args[1].append(accept)
                    if event == "received":
                        opened.append(args[0])

                airdrop.listen(threading.Event(), notify, folder, limit=3, owly=str(cli))
                self.assertEqual(opened, [folder] if accept else [])


class Network(unittest.TestCase):
    def test_candidates(self):
        def fake(*args, **kw):
            if args[-2:] == ("device", "status"):
                return "wlan0:wifi:connected"
            if "GENERAL.CON-UUID" in args:
                return "12345678-1234-1234-1234-123456789abc"
            if "802-11-wireless.bssid" in args:
                return ""
            return (
                "*:02:00:00:00:00:01:5180 MHz:90:WPA2:Home:5G\n"
                " :02:00:00:00:00:02:5220 MHz:80:WPA2:Other\n"
                " :02:00:00:00:00:03:2437 MHz:85:WPA3:Home:5G\n"
                " :02:00:00:00:00:04:5745 MHz:65:WPA2:Home:5G"
            )

        with patch.object(wifi, "nm", fake):
            self.assertEqual(wifi.network_plan()[1:], ("02:00:00:00:00:04", 149, "wlan0", False))

    def test_restore_respects_manual_network_switch(self):
        temp = "dropland-air-" + "a" * 32
        with patch.object(
            wifi, "nm", side_effect=[temp, "temporary", "manual", "manual", ""]
        ) as nm:
            wifi.restore_wifi("original", temp, "wlan0")
            self.assertFalse(any("up" in call.args for call in nm.call_args_list))
            nm.assert_called_with("con", "delete", "uuid", "temporary")

    def test_cancel_before_activation(self):
        job = threading.Event()
        job.set()
        with patch.object(wifi, "current", return_value="original"), patch.object(wifi, "nm") as nm:
            with self.assertRaises(RuntimeError):
                wifi.WifiSession().activate(("original", "unused", 149, "wlan0", False), job)
            nm.assert_not_called()


class WifiCompatibility(unittest.TestCase):
    def test_scan(self):
        uuid = "12345678-1234-1234-1234-123456789abc"
        active = "*:02:00:00:00:00:01:5300 MHz:90::Guest"
        other = ":02:00:00:00:00:02:5220 MHz:80::Guest"
        for row, scans in [
            (active.replace("5300", "2437"), ["no"]),
            (active + "\n" + other, ["no"]),
            (active, ["no", "yes"]),
        ]:
            requests = []

            def fake(*args, requests=requests, row=row, **kwargs):
                if "802-11-wireless.bssid" in args:
                    return ""
                requests.append(args[-1])
                return row if args[-1] == "no" else row + "\n" + other

            with (
                patch.object(wifi, "station", return_value="wlan0"),
                patch.object(wifi, "current", return_value=uuid),
                patch.object(wifi, "nm", fake),
            ):
                plan = wifi.network_plan()
                if "2437" in row:
                    self.assertIsNone(plan)
                else:
                    self.assertEqual(plan[2:], (44, "wlan0", True))
                self.assertEqual(requests, scans)
