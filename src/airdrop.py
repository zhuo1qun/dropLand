"""Protocol boundary for the Owly 0.5.0 CLI. No automatic acceptance."""

import json
import os
import re
import select
import shutil
import signal
import subprocess as sp
import threading
import time
from pathlib import Path

from gi.repository import GLib

OWLY = shutil.which("owly") or "/usr/bin/owly"


def browse(text):
    for line in text.splitlines():
        m = re.fullmatch(r'(\S+)\s+(".*") \(([^)]+)\)', line)
        if m:
            try:
                name = json.loads(m[2])
            except ValueError:
                name = m[2][1:-1]
            yield m[1], name, m[3]


DEVICE_NAME = GLib.get_user_name()
SAVE_DIR = (
    Path(
        GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        or Path.home() / "Downloads"
    )
    / "隔空投送"
)


def bluetooth_ready():
    try:
        return "Powered: yes" in sp.check_output(
            ["/usr/bin/bluetoothctl", "show"],
            text=True,
            timeout=4,
            stderr=sp.DEVNULL,
            env=dict(os.environ, LC_ALL="C.UTF-8"),
        )
    except (OSError, sp.SubprocessError):
        return None


def clean_label(value):
    return "".join(c for c in value if c.isprintable())[:120]


def parse_offer(buffer):
    # v0.5 prints debug-quoted sender, model and filenames to stderr. Fail closed.
    lines = buffer.decode("utf8", "replace").splitlines()
    header = next(
        (i for i in reversed(range(len(lines))) if lines[i].endswith(" wants to send:")), None
    )
    if header is None:
        return None
    quoted = r'"(?:[^"\\]|\\.)*"'
    sender = re.fullmatch("(" + quoted + r") \(" + quoted + r"\) wants to send:", lines[header])
    if not sender:
        return None
    names = []
    for line in lines[header + 1 :]:
        if line.startswith("accept?"):
            break
        f = re.fullmatch("  (" + quoted + r") \S+ (?:\d+ bytes)?", line)
        if not f:
            return None
        names.append(clean_label(f[1][1:-1]))
    if not names:
        return None
    return clean_label(sender[1][1:-1]), names


def radio_ready(radio, job, timeout=12):
    # awdl0 appears before owlyd publishes its session and announcement settings.
    ready = threading.Event()

    def drain():
        with radio.stdout as output:
            for line in output:
                if b"awdl0 is up" in line:
                    ready.set()

    threading.Thread(target=drain, daemon=True).start()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if job.is_set():
            raise RuntimeError("已取消")
        if radio.poll() != None:
            raise RuntimeError("无线服务启动失败，请检查 Wi-Fi")
        if ready.is_set() and Path("/sys/class/net/awdl0").exists():
            print("Owly: radio session ready", flush=True)
            return
        job.wait(0.05)
    raise RuntimeError("无线服务未就绪，请重试")


def listen(job, notify, folder, limit=600, owly=OWLY, radio=None):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.is_symlink() or not os.access(folder, os.W_OK):
        raise RuntimeError("无法写入接收文件夹")
    argv = [owly, "receive", "--dir", str(folder), "--name", DEVICE_NAME]
    # One listener per offer. Never pass --accept or queue a reply for another request.
    with sp.Popen(argv, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, bufsize=0) as rx:
        try:
            started = time.monotonic()
            deadline = started + 10
            ready = False
            accepted = False
            discovered = False
            output = b""
            buf = b""
            prompt = b"accept? [y/N] "
            last = -1
            while not job.is_set():
                if radio is not None and radio.poll() != None:
                    print("Owly: radio stopped during reception", flush=True)
                    raise RuntimeError("无线连接已中断，请重新开启接收")
                now = time.monotonic()
                if now >= deadline:
                    if accepted:
                        raise RuntimeError("接收超时，请检查下载目录")
                    if ready:
                        return "可见时间已结束"
                    raise RuntimeError("接收启动超时")
                if ready and not accepted and int(deadline - now) != last:
                    last = int(deadline - now)
                    notify("clock", last + 1)
                streams = select.select([rx.stderr, rx.stdout], [], [], 0.2)[0]
                for stream in streams:
                    data = os.read(stream.fileno(), 65536)
                    if not data:
                        raise RuntimeError("接收器已退出，请检查无线连接或端口")
                    if stream == rx.stdout:
                        if not accepted:
                            continue
                        output += data
                        while b"\n" in output:
                            line, output = output.split(b"\n", 1)
                            if not line or b"\0" in line:
                                continue
                            saved = Path(os.fsdecode(line))
                            if not saved.is_absolute() or not saved.exists():
                                continue
                            parent = saved.parent.resolve()
                            if not parent.is_relative_to(folder.resolve()):
                                continue
                            if job.is_set():
                                return "已停止接收"
                            notify("received", parent)
                            return "文件已接收，已关闭可见性"
                        if len(output) > 65536:
                            raise RuntimeError("请检查接收目录")
                        continue
                    buf += data
                    if len(buf) > 262144:
                        raise RuntimeError("请求信息过长，已拒绝")
                    if not ready and b"receiving as " in buf:
                        burst = bool(re.search(rb"(?m)^announcing \d+ times ", buf))
                        print(
                            "Owly: receiver listening, periodic announcements:", burst, flush=True
                        )
                        ready = True
                        deadline = time.monotonic() + limit
                        notify("ready", limit)
                    if not discovered and b"seen by " in buf:
                        discovered = True
                        print("Owly: received discovery request", flush=True)
                    if b"transfer failed:" in buf:
                        raise RuntimeError("传输失败，请重试")
                    if b"the request was withdrawn" in buf:
                        return "对方已取消"
                    if not accepted and buf.endswith(prompt):
                        offer = parse_offer(buf)
                        if not offer:
                            return "仅接收文件，未识别的请求已拒绝"
                        reply = []
                        expiry = time.monotonic() + 13.5
                        notify("offer", offer, reply, expiry)
                        while not reply and not job.wait(0.06) and time.monotonic() < expiry:
                            pass
                        if job.is_set():
                            return "已停止接收"
                        if not reply or time.monotonic() >= expiry:
                            return "未确认，已自动拒绝"
                        if not reply[0]:
                            return "已拒绝本次请求"
                        rx.stdin.write(b"y\n")
                        rx.stdin.close()
                        accepted = True
                        buf = b""
                        deadline = started + 880
                        notify("incoming")
                    elif not accepted and b"wants to send:" not in buf and len(buf) > 8192:
                        buf = buf[-2048:]
            return "已停止接收"
        finally:
            if rx.poll() is None:
                rx.send_signal(signal.SIGINT)
                try:
                    rx.wait(timeout=2)
                except sp.TimeoutExpired:
                    rx.kill()
                    rx.wait()
