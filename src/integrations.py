"""External tool contract shared by GTK 3 and GTK 4. No shell command strings."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    icon: str
    command: str = ""
    selected: bool = False
    stop: str = ""


@dataclass(frozen=True)
class Integration:
    key: str
    name: str
    actions: tuple[Action, ...]
    executable: str = ""
    bus: str = ""
    drop: str = ""
    drop_label: str = "拖入文件时用此应用打开"
    attachment_label: str = ""

    def binary(self):
        if not self.executable:
            return None
        local = Path.home() / ".local/bin" / self.executable
        return (
            str(local)
            if local.is_file() and os.access(local, os.X_OK)
            else shutil.which(self.executable)
        )

    def desktop(self):
        return lookup(self.key[8:])

    def available(self):
        return bool(self.binary() if self.executable else self.desktop())

    def dispatch(self, action, paths, running, done):
        if action is None and not self.drop:
            raise ValueError("No drop action")
        if not self.executable:
            app = self.desktop()
            if not app or not app.launch([Gio.File.new_for_path(p) for p in paths], None):
                raise OSError(self.name)
            return
        exe = self.binary()
        if not exe:
            raise FileNotFoundError(self.executable)
        command = (
            self.drop
            if action is None
            else (action.stop if running and action.stop else action.command)
        )
        Gio.Subprocess.new([exe, command, *paths], Gio.SubprocessFlags.NONE).wait_check_async(
            None, done
        )


MAPP = Integration(
    "mapp",
    "Mapp Desktop",
    (
        Action("new", "新建便签", "list-add-symbolic", "--new-note", True),
        Action("board", "打开画布", "view-grid-symbolic", "--board"),
        Action(
            "arrange",
            "整理桌面 / 完成整理",
            '<path d="M4 5h10v9H4zM18 5h10v15H18zM4 18h10v9H4zM18 25h10"/>',
            "--organize",
        ),
        Action("toggle", "显示或隐藏便签", "view-reveal-symbolic", "--toggle-widgets"),
        Action("power", "启动或退出", "media-playback-start-symbolic", "--board", stop="--quit"),
    ),
    "mapp-desktop",
    "io.mapp.WidgetsSeven",
    "--import-note",
    "拖入文件生成便签",
    "新建便签时附加选中文件",
)
BUILTINS = {MAPP.key: MAPP}


def desktop_adapter(app):
    accepts = app.supports_files() or app.supports_uris()
    actions = (Action("launch", "启动应用", "system-run-symbolic"),)
    if accepts:
        actions += (Action("open", "打开选中文件", "document-open-symbolic", selected=True),)
    return Integration(
        "desktop:" + app.get_id(), app.get_display_name(), actions, drop="open" if accepts else ""
    )


def lookup(identifier):
    try:
        return Gio.DesktopAppInfo.new(identifier)
    except TypeError:  # PyGObject reports a missing desktop entry as NULL.
        return None


def resolve(key):
    if key in BUILTINS:
        return BUILTINS[key]
    if key.startswith("desktop:") and "/" not in key and key.endswith(".desktop"):
        app = lookup(key[8:])
        if app and app.should_show():
            return desktop_adapter(app)
    return None


def catalog():
    apps = [
        desktop_adapter(a)
        for a in Gio.AppInfo.get_all()
        if a.get_id()
        and a.should_show()
        and a.get_id()
        not in ("io.github.zhuo1qun.dropLand.desktop", "io.mapp.WidgetsSeven.desktop")
    ]
    return [*BUILTINS.values(), *sorted(apps, key=lambda a: a.name.casefold())]
