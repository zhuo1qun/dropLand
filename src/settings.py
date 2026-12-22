"""Run in a separate process because the shelf uses GTK 3."""

import gi

from preferences import DEFAULTS, OPTIONS, read, save

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk


def build(app):
    window = Adw.PreferencesWindow(application=app, title="dropLand 设置", search_enabled=False)
    window.set_default_size(540, 590)
    page = Adw.PreferencesPage(title="设置")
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
    sync()
    return window


def activate(app):
    window = app.get_active_window() or build(app)
    window.present()


if __name__ == "__main__":
    app = Adw.Application(application_id="io.github.zhuo1qun.dropLand.Settings")
    app.connect("activate", activate)
    app.run(None)
