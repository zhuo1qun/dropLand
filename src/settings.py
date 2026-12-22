"""Run in a separate process because the shelf uses GTK 3."""

import subprocess
import sys
from pathlib import Path

import gi

import integrations
from preferences import DEFAULTS, OPTIONS, read, save

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk


def build(app):
    window = Adw.PreferencesWindow(application=app, title="dropLand 设置", search_enabled=False)
    window.set_default_size(560, 760)
    page = Adw.PreferencesPage(title="通用", icon_name="preferences-system-symbolic")
    window.add(page)
    values = read()
    rows = {}
    updating = False

    def group(title):
        section = Adw.PreferencesGroup(title=title)
        page.add(section)
        return section

    def sync():
        nonlocal updating
        updating = True
        for key, row in rows.items():
            if key == "open_folder":
                row.set_active(values[key])
            else:
                row.set_selected(sorted(OPTIONS[key]).index(values[key]))
        updating = False
        reset.set_sensitive(values != DEFAULTS)
        refresh_external()

    def change(new):
        if updating or new == values:
            return
        try:
            save(new)
            values.update(new)
        except OSError:
            window.add_toast(Adw.Toast(title="无法保存设置，请检查配置目录权限"))
        sync()

    def combo(section, key, title, fmt, subtitle=None):
        choices = sorted(OPTIONS[key])
        model = Gtk.StringList.new([fmt(v) for v in choices])
        row = Adw.ComboRow(title=title, model=model)
        if subtitle:
            row.set_subtitle(subtitle)
        section.add(row)
        rows[key] = row
        row.connect(
            "notify::selected", lambda r, _: change({**values, key: choices[r.get_selected()]})
        )

    tray = group("文件托盘")
    combo(
        tray,
        "hover",
        "悬停展开",
        lambda v: f"{v} 毫秒" if v else "关闭",
        "关闭后仍可点击横条或拖入文件展开",
    )
    combo(tray, "collapse", "指针移开后收起", lambda v: f"{v / 1000:g} 秒")
    combo(tray, "slots", "最多显示", lambda v: f"{v} 个文件", "超出后可横向滚动查看")
    share = group("隔空投送")
    combo(share, "seconds", "设备搜索时长", lambda v: f"{v} 秒")
    row = Adw.SwitchRow(title="接收后打开所在文件夹")
    share.add(row)
    rows["open_folder"] = row
    row.connect("notify::active", lambda r, _: change({**values, "open_folder": r.get_active()}))
    footer = group("")
    reset = Gtk.Button(label="恢复默认设置", halign=Gtk.Align.CENTER)
    reset.add_css_class("flat")
    reset.connect("clicked", lambda *_: change(DEFAULTS))
    footer.add(reset)
    quit_button = Gtk.Button(label="退出 dropLand", halign=Gtk.Align.CENTER)
    quit_button.add_css_class("destructive-action")
    quit_button.add_css_class("flat")

    def quit_shelf(confirmed=False):
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("dropland.py")),
                "--quit" if confirmed else "--request-quit",
            ],
            check=False,
        )
        if result.returncode == 0:
            app.quit()
        elif result.returncode == 2 and not confirmed:
            dialog = Adw.MessageDialog(
                transient_for=window,
                heading="退出 dropLand？",
                body="托盘会清空，剪贴板生成的临时文件会删除。其他原文件会保留。",
            )
            dialog.add_response("cancel", "取消")
            dialog.add_response("quit", "退出")
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            dialog.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect(
                "response", lambda _, answer: quit_shelf(True) if answer == "quit" else None
            )
            dialog.present()
        else:
            window.add_toast(Adw.Toast(title="暂时无法退出，请先结束投送、截图或拖动"))

    quit_button.connect("clicked", lambda *_: quit_shelf())
    footer.add(quit_button)
    external = Adw.PreferencesPage(title="外接应用", icon_name="application-x-executable-symbolic")
    window.add(external)
    section = Adw.PreferencesGroup(
        title="右侧工具区", description="从托盘右侧向左滑动或点击手柄即可打开。"
    )
    external.add(section)
    apps = integrations.catalog()
    keys = [""] + [a.key for a in apps]
    names = ["不连接"] + [a.name for a in apps]
    if values["external"] not in keys:
        keys.append(values["external"])
        names.append("应用已不可用")
    picker = Adw.ComboRow(title="连接应用", enable_search=True, model=Gtk.StringList.new(names))
    section.add(picker)
    details = Adw.PreferencesGroup(title="工具按钮")
    external.add(details)
    behavior = Adw.PreferencesGroup(title="文件操作")
    external.add(behavior)
    widgets = []

    def select_app(row, _):
        if not updating and row.get_selected() < len(keys):
            change({**values, "external": keys[row.get_selected()]})

    picker.connect("notify::selected", select_app)

    def refresh_external():
        nonlocal updating
        updating = True
        picker.set_selected(keys.index(values["external"]))
        for parent, widget in widgets:
            parent.remove(widget)
        widgets.clear()
        adapter = integrations.resolve(values["external"])
        available = bool(adapter and adapter.available())
        picker.set_subtitle("未安装或不可用" if values["external"] and not available else "")
        details.set_visible(available)
        behavior.set_visible(bool(available and adapter.drop))

        def add(parent, title, active, callback):
            widget = Adw.SwitchRow(title=title, active=active)
            widget.connect(
                "notify::active", lambda r, _: callback(r.get_active()) if not updating else None
            )
            parent.add(widget)
            widgets.append((parent, widget))

        def toggle(key, on):
            hidden = set(values["hidden"])
            (hidden.discard if on else hidden.add)(key)
            change({**values, "hidden": sorted(hidden)})

        if available:
            for action in adapter.actions:
                key = adapter.key + ":" + action.key
                add(
                    details,
                    action.label,
                    key not in values["hidden"],
                    lambda on, k=key: toggle(k, on),
                )
            if adapter.drop:
                add(
                    behavior,
                    adapter.drop_label,
                    values["external_drop"],
                    lambda on: change({**values, "external_drop": on}),
                )
            if adapter.attachment_label:
                add(
                    behavior,
                    adapter.attachment_label,
                    values["attach_selected"],
                    lambda on: change({**values, "attach_selected": on}),
                )
        updating = False

    sync()
    return window


def activate(app):
    window = app.get_active_window() or build(app)
    window.present()


if __name__ == "__main__":
    app = Adw.Application(application_id="io.github.zhuo1qun.dropLand.Settings")
    app.connect("activate", activate)
    app.run(None)
