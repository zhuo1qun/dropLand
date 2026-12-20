"""Temporary NetworkManager profiles for an Owly shared-radio session."""

import os
import re
import subprocess as sp
import sys
import time
import uuid as uid


def station():
    rows = nm("-t", "-f", "DEVICE,TYPE,STATE", "device", "status")
    devices = [line.split(":")[0] for line in rows.splitlines() if line.endswith(":wifi:connected")]
    if len(devices) != 1:
        raise RuntimeError("需要一张已连接的 Wi-Fi 网卡")
    return devices[0]


CHANNELS = {2437: 6, 5220: 44, 5745: 149}


def nm(*args, job=None):
    cmd = ["/usr/bin/nmcli", "-w", "20", *args]
    env = dict(os.environ, LC_ALL="C.UTF-8")
    if job is None:
        return sp.check_output(cmd, timeout=25, text=True, env=env).rstrip("\n")
    if job.is_set():
        raise RuntimeError("已取消")
    with sp.Popen(cmd, stdout=sp.PIPE, text=True, env=env) as p:
        end = time.monotonic() + 25
        while True:
            if job.is_set() or time.monotonic() > end:
                p.kill()
                p.communicate()
                raise RuntimeError("已取消" if job.is_set() else "网络操作超时")
            try:
                out, _ = p.communicate(timeout=0.15)
            except sp.TimeoutExpired:
                continue
            if p.returncode:
                raise sp.CalledProcessError(p.returncode, cmd)
            return out.rstrip("\n")


def current(device):
    return nm("-g", "GENERAL.CON-UUID", "device", "show", device)


def channel_options(job=None, *, retry=False):
    device = station()
    original = current(device)
    if not re.fullmatch("[a-fA-F0-9-]{36}", original):
        raise RuntimeError("请先连接 Wi-Fi")
    for refresh in ("no", "yes"):
        scan = nm(
            "-t",
            "-e",
            "no",
            "-f",
            "IN-USE,BSSID,FREQ,SIGNAL,SECURITY,SSID",
            "dev",
            "wifi",
            "list",
            "ifname",
            device,
            "--rescan",
            refresh,
            job=job,
        )
        rows = re.findall(
            r"^([* ]?):([0-9A-Fa-f:]{17}):(\d+)(?: MHz)?:(\d+):([^:]*):(.+)$", scan, re.MULTILINE
        )
        active = next((r for r in rows if r[0] == "*"), None)
        if not active:
            continue
        current_channel = CHANNELS.get(int(active[2]))
        pinned = nm("-g", "802-11-wireless.bssid", "con", "show", "uuid", original, job=job)
        if pinned and not current_channel:
            raise RuntimeError("该网络已指定接入点，未切换")
        # An empty BSSID means stay connected, never activate another AP.
        options = {}
        is_open = active[4] in ("", "--")
        if not pinned and (is_open or "WPA" in active[4]):
            for row in sorted(rows, key=lambda r: (-int(r[3]), r[1])):
                ch = CHANNELS.get(int(row[2]))
                if ch and row[4:] == active[4:]:
                    options.setdefault(ch, (original, row[1], ch, device, is_open))
        if current_channel:
            options[current_channel] = (original, "", current_channel, device, is_open)
        if options and not (retry and refresh == "no" and len(options) == 1 and not pinned):
            return [options[ch] for ch in (149, 44, 6) if ch in options]
    if not active:
        raise RuntimeError("未找到已连接的 Wi-Fi")
    raise RuntimeError("当前网络不支持隔空投送")


def restore_wifi(original, temp, device):
    if not re.fullmatch(r"dropland-air-[a-f0-9]{32}", temp):
        raise ValueError()
    if temp not in nm("-g", "NAME", "con", "show").splitlines():
        return
    target = nm("-g", "connection.uuid", "con", "show", "id", temp)
    active = current(device)
    if active == target or active in ("", "--"):
        nm("con", "up", "uuid", original, "ifname", device)
    if current(device) != target:
        nm("con", "delete", "uuid", target)
    else:
        raise RuntimeError("暂未恢复原网络")


class WifiSession:
    def __init__(self):
        self.temp = None

    def activate(self, plan, job):
        original, bssid, channel, device, _ = plan
        if current(device) != original:
            raise RuntimeError("Wi-Fi 已改变，请重新尝试")
        if job.is_set():
            raise RuntimeError("已取消")
        name = "dropland-air-" + uid.uuid4().hex
        # Arm cleanup before changing anything. The original profile stays intact.
        sp.run(
            [
                "/usr/bin/systemd-run",
                "--user",
                "--collect",
                "--quiet",
                "--unit=" + name,
                "--on-active=18m",
                "/usr/bin/python3",
                os.path.abspath(__file__),
                "--restore-wifi",
                original,
                name,
                device,
            ],
            check=True,
            timeout=12,
        )
        self.temp = name
        self.original = original
        self.device = device
        if job.is_set():
            raise RuntimeError("已取消")
        nm("con", "clone", "--temporary", "uuid", original, name)
        nm(
            "con",
            "modify",
            "--temporary",
            "id",
            name,
            "connection.autoconnect",
            "no",
            "802-11-wireless.band",
            "bg" if channel == 6 else "a",
            "802-11-wireless.channel",
            str(channel),
            "802-11-wireless.bssid",
            bssid,
        )
        if current(device) != original or job.is_set():
            raise RuntimeError("连接已改变或操作已取消")
        nm("con", "up", "id", name, "ifname", device, job=job)
        if job.is_set():
            raise RuntimeError("已取消")
        if current(device) != nm("-g", "connection.uuid", "con", "show", "id", name):
            raise RuntimeError("接入点切换未完成")

    def close(self):
        if not self.temp:
            return
        restore_wifi(self.original, self.temp, self.device)
        sp.run(
            ["/usr/bin/systemctl", "--user", "stop", self.temp + ".timer"], timeout=10, check=False
        )
        self.temp = None


if __name__ == "__main__" and sys.argv[1:2] == ["--restore-wifi"]:
    restore_wifi(*sys.argv[2:])
    sys.exit(0)
