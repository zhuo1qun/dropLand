#!/usr/bin/python3
"""dropLand — a GNOME file shelf and optional AirDrop frontend."""

import os
import re
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time
import uuid as uid
from html.parser import HTMLParser
from pathlib import Path

import gi
import preferences
import integrations

from airdrop import (
    DEVICE_NAME,
    OWLY,
    SAVE_DIR,
    bluetooth_ready,
    browse,
    clean_label,
    listen,
    radio_ready,
)
from wifi import WifiSession, channel_options

# GTK 3 popup placement uses the X11 backend, including XWayland.
os.environ["GDK_BACKEND"] = "x11"
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

css = Path(__file__).resolve().with_name("style.css").read_bytes()
COPY = Gdk.DragAction.COPY
URI = Gtk.TargetEntry.new("text/uri-list", 0, 1)


def button(label, fn):
    b = Gtk.Button(label=label)
    b.connect("clicked", lambda *_: fn())
    return b


def shape(width, height, loaded=False, visible=False, accent="#69e4ad"):
    t = min(13, height * 0.33)
    b = min(24, height * 0.67)
    w = width
    h = height
    path = f"M0 0 H{w} Q{w - t} 0 {w - t} {t} V{h - b} Q{w - t} {h} {w - t - b} {h} H{t + b} Q{t} {h} {t} {h - b} V{t} Q{t} 0 0 0Z"
    dot = (
        f'<rect x="{w / 2 - 12}" y="2" width="24" height="3" rx="1.5" fill="#8dcaff"/>'
        if loaded
        else ""
    )
    if visible:
        dot = f'<rect x="{w / 2 - 18}" y="2" width="36" height="3" rx="1.5" fill="{accent}"/>'
    # Match the Shell panel at the join, then fade to the collapsed handle's dark tone.
    gradient = (
        '<defs><linearGradient id="glass" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#181818" stop-opacity=".45"/>'
        '<stop offset=".08" stop-color="#181818" stop-opacity=".45"/>'
        '<stop offset=".92" stop-color="#111111" stop-opacity=".588"/>'
        '<stop offset="1" stop-color="#111111" stop-opacity=".588"/>'
        "</linearGradient></defs>"
    )
    if height == 7 and not loaded and not visible:
        dot = f'<rect x="{w / 2 - 19}" y="2" width="38" height="3" rx="1.5" fill="#dddde2"/>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">{gradient}<path d="{path}" fill="url(#glass)"/>{dot}</svg>'
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.write(svg.encode())
    loader.close()
    return loader.get_pixbuf()


# One slot is a 90 px tile plus its 8 px gap. Two fit the compact shelf.
HANDLE_HIT_WIDTH = 200
ZONE_GAP = 5
SLOT = 98
COMPACT = 362


def load_thumbnail(image, path):
    """Decode off the GTK thread and cancel when the tile is replaced."""
    mime = Gio.content_type_guess(path, None)[0]
    if not mime.startswith("image/"):
        return
    image.set_size_request(44, 44)
    cancel = Gio.Cancellable()
    image.connect("destroy", lambda *_: cancel.cancel())

    def decoded(stream, result):
        try:
            pix = GdkPixbuf.Pixbuf.new_from_stream_finish(result)
            if not cancel.is_cancelled():
                pix = pix.apply_embedded_orientation()
                if pix.get_height() > 44:
                    width = max(1, round(44 * pix.get_width() / pix.get_height()))
                    pix = pix.scale_simple(width, 44, GdkPixbuf.InterpType.BILINEAR)
                image.set_from_pixbuf(pix)
        except GLib.Error:
            pass  # Keep the generic icon for unsupported or damaged images.
        finally:
            stream.close_async(GLib.PRIORITY_DEFAULT, None, None)

    def opened(file, result):
        try:
            stream = file.read_finish(result)
        except GLib.Error:
            return
        GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
            stream, 76, 44, True, cancel, lambda _, res: decoded(stream, res)
        )

    Gio.File.new_for_path(path).read_async(GLib.PRIORITY_DEFAULT, cancel, opened)


class ClipboardHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.hidden += 1
        elif tag == "br" and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.hidden = max(0, self.hidden - 1)
        elif tag in ("p", "div", "li", "tr", "h1", "h2", "h3") and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def clipboard_files(raw):
    paths = []
    for uri in raw.decode("utf-8").rstrip("\0").splitlines():
        if re.match(r"^file:(?:/(?!/)|//(?:localhost)?/)", uri, re.IGNORECASE):
            path = Gio.File.new_for_uri(uri).get_path()
            if path and os.path.exists(path) and path not in paths:
                paths.append(path)
    return paths


def bind_file(button, group, launch):
    button.set_focus_on_click(False)
    def press(widget, event):
        if event.button != 1:
            return False
        previous = getattr(group, '_picked_file', None)
        if previous is not None and previous is not widget:
            previous.get_style_context().remove_class('picked')
        group._picked_file = widget
        widget.get_style_context().add_class('picked')
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            launch()
        return False

    def keyboard(widget, event):
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            launch()
            return True
        return False

    button.connect('button-press-event', press)
    button.connect('key-press-event', keyboard)


def file_label(path):
    title = Path(path).name.replace("\n", " ").replace("\r", " ")
    name = Gtk.Label(label=title, xalign=0.5, yalign=0.5)
    name.set_name("filename")
    name.set_justify(Gtk.Justification.CENTER)
    name.set_line_wrap(True)
    name.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    name.set_lines(2)
    name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    name.set_max_width_chars(1)
    name.set_halign(Gtk.Align.CENTER)
    name.set_size_request(80, 30)
    return name


def file_drag_icon(widget, context, image, icon):
    # Reuse the decoded thumbnail or the current icon theme without disk I/O.
    if image.get_storage_type() == Gtk.ImageType.PIXBUF:
        pix = image.get_pixbuf()
        Gtk.drag_set_icon_pixbuf(context, pix, pix.get_width() // 2, pix.get_height() // 2)
    else:
        Gtk.drag_set_icon_gicon(context, icon, 16, 16)


class Shelf:
    def __init__(self):
        self.prefs = preferences.read()
        self.shot_request = None
        self.files = []
        self.job = None
        self.timer = 0
        self.open = False
        self.dragging = False
        self.waiting = False
        self.menu = False
        self.menu_id = 0
        self.width_tick = 0
        self.goal_width = None
        self.reveal_last = False
        self.marked = None
        self.edge_timer = 0
        self.edge = 0
        self.drag_x = 0
        w = self.w = Gtk.Window(type=Gtk.WindowType.POPUP)
        w.set_title("文件中转站")
        w.set_accept_focus(False)
        w.set_visual(w.get_screen().get_rgba_visual() or w.get_screen().get_system_visual())
        p = Gtk.CssProvider()
        p.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(w.get_screen(), p, 800)
        self.bind_accent()
        root = Gtk.Overlay()
        w.add(root)
        root.add(Gtk.Box())
        self.surface = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        self.surface.set_name("surface")
        root.add_overlay(self.surface)
        self.hover = 0
        self.block_until = 0
        self.progress = 0.0
        self.tick = 0
        self.animate = Gtk.Settings.get_default().get_property("gtk-enable-animations")
        h = self.h = Gtk.EventBox()
        h.set_name("handle")
        h.set_size_request(HANDLE_HIT_WIDTH, 30)
        self.tab = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        h.add(self.tab)
        h.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        h.connect("enter-notify-event", self.enter_tip)
        h.connect("leave-notify-event", self.leave_tip)
        h.connect("button-press-event", lambda *_: self.expand())
        tip = self.tip = Gtk.Window(type=Gtk.WindowType.POPUP)
        tip.set_title("中转站入口")
        tip.set_visual(w.get_visual())
        tip.set_accept_focus(False)
        tip.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        tip.set_keep_above(True)
        tip.add(h)
        tip.drag_dest_set(Gtk.DestDefaults.MOTION, [URI], COPY)
        tip.connect("drag-motion", self.trigger)
        tip.connect("drag-leave", self.leave)
        body = self.body = Gtk.Box(orientation=1, spacing=ZONE_GAP)
        body.set_name("body")
        root.add_overlay(body)
        bar = self.bar = Gtk.Box(spacing=6)
        body.add(bar)
        note = self.note = Gtk.Label(xalign=0)
        note.set_name("note")
        note.set_max_width_chars(28)
        note.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        bar.pack_start(note, True, True, 5)
        self.paste_btn = button("粘贴", self.paste)
        self.paste_btn.set_name("small")
        self.paste_btn.set_tooltip_text("从剪贴板添加文件、图片或文本")
        bar.add(self.paste_btn)
        self.clear_btn = button("清空", self.clear)
        self.clear_btn.set_name("small")
        bar.add(self.clear_btn)
        settings = Gtk.Button.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.MENU)
        settings.set_name("small")
        settings.set_tooltip_text("设置")
        settings.get_accessible().set_name("设置")
        settings.connect("clicked", lambda *_: self.show_settings())
        bar.add(settings)
        close = Gtk.Button()
        close.connect("clicked", lambda *_: self.hide())
        close.set_name("small")
        close.set_tooltip_text("收起")

        def glyph(path, size=32):
            svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 32 32" fill="none" stroke="#f6f6f7" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">{path}</svg>'
            loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
            loader.write(svg.encode())
            loader.close()
            return Gtk.Image.new_from_pixbuf(loader.get_pixbuf())

        close.add(glyph('<path stroke-width="3" d="M7 20L16 11L25 20"/>', 16))
        bar.add(close)
        zones = Gtk.Box(spacing=0)
        body.add(zones)

        def tile(name, icon, title, fn, width):
            b = Gtk.Button()
            b.set_name(name)
            b.connect("clicked", lambda *_: fn())
            box = Gtk.Box(orientation=1, spacing=7, valign=Gtk.Align.CENTER)
            box.add(glyph(icon))
            box.add(Gtk.Label(label=title))
            b.add(box)
            b.set_size_request(width, 96)
            return b

        waves = (
            '<path d="M8.54 24.8A12.5 12.5 0 1 1 23.46 24.8 M10.98 21.51A8.4 8.4 0 1 1 21.02 21.51 M13.43 18.22A4.3 4.3 0 1 1 18.57 18.22"/>'
            '<path fill="#f6f6f7" stroke-width="1.3" d="M15.35 21.4Q16 20.4 16.65 21.4L22.05 28Q22.6 29 21.4 29H10.6Q9.4 29 9.95 28Z"/>'
        )
        inbox = (
            '<path d="M16 3.5V16M11 11L16 16L21 11"/>'
            '<path d="M9 8H8Q6.8 8 6.4 9.4L3 19V24Q3 27 6 27H26Q29 27 29 24V19L25.6 9.4Q25.2 8 24 8H23 M3 19H10Q11 19 11.5 20.4Q12 22.4 14 22.4H18Q20 22.4 20.5 20.4Q21 19 22 19H29"/>'
        )
        share = tile("share", waves, "隔空投送", self.share, 96)
        self.tools_open = False
        self.left_slide = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT)
        share.set_margin_end(8)
        self.left_slide.add(share)
        self.left_slide.set_reveal_child(True)
        zones.pack_start(self.left_slide, False, False, 0)
        self.stack = Gtk.Stack()
        self.stack.set_homogeneous(False)
        zones.pack_start(self.stack, True, True, 0)
        self.tray = tile("zone", inbox, "文件托盘", self.hint, 206)
        self.stack.add_named(self.tray, "empty")
        self.rows = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER, margin_start=12, margin_end=13)
        sc = self.sc = Gtk.ScrolledWindow()
        sc.set_name("tray")
        sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        sc.add(self.rows)
        sc.get_hadjustment().connect("changed", self.scroll_new)
        sc.set_size_request(206, 96)
        self.stack.add_named(sc, "files")
        self.zones = [self.stack, share]
        self.tools = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
        self.right_slide = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.set_name('app-zone')
        panel.set_size_request(-1, 96)
        panel.pack_start(self.tools, True, True, 0)
        panel.set_margin_start(8)
        self.tools.set_margin_start(6)
        self.tools.set_margin_end(6)
        self.right_slide.add(panel)
        zones.pack_start(self.right_slide, False, False, 0)
        self.tool_glyph = glyph
        self.right_slide.connect('drag-data-received', self.drop_external)
        self.build_tools()
        self.right_slide.set_reveal_child(False)
        for slide in (self.left_slide,self.right_slide):
            slide.set_transition_duration(260 if self.animate else 0)

        self.zone_row = zones
        self.handles = []
        for left in (True, False):
            grip = Gtk.EventBox(visible_window=True)
            grip.set_size_request(16, 96)
            bar = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            bar.set_size_request(3, 30)
            bar.set_name('page-handle')
            grip.add(bar)
            reveal = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT)
            reveal.add(grip)
            reveal.set_transition_duration(260 if self.animate else 0)
            reveal.set_reveal_child(not left)
            zones.pack_start(reveal,False,False,0)
            if left:
                zones.reorder_child(reveal,0)
            gesture = Gtk.GestureDrag.new(grip)
            gesture.connect('drag-end',self.slide_notes)
            grip.add_events(Gdk.EventMask.SMOOTH_SCROLL_MASK|Gdk.EventMask.SCROLL_MASK)
            grip.connect('scroll-event', self.scroll_notes)
            self.handles.append((reveal,gesture))
        self.grip = grip
        self.extra = Gtk.Box(orientation=1, spacing=6)
        self.extra.set_name("extra")
        body.add(self.extra)
        w.drag_dest_set(Gtk.DestDefaults(0), [URI], COPY)
        w.drag_dest_set_track_motion(True)
        w.connect("drag-drop", self.request_drop)
        w.connect("drag-motion", self.motion)
        w.connect("drag-leave", self.leave)
        w.connect("drag-data-received", self.drop)
        w.add_events(Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK)
        w.connect("leave-notify-event", lambda *_: self.later())
        w.connect("enter-notify-event", lambda *_: self.cancel_timer())
        self.watch_display()
        root.show_all()
        self.refresh()
        self.hide()

    def show_settings(self):
        self.hide()
        sp.Popen([sys.executable, str(Path(__file__).resolve().with_name("settings.py"))],
                 env={k:v for k,v in os.environ.items() if k != "GDK_BACKEND"})

    def reload_settings(self):
        prefs = preferences.read()
        if prefs != self.prefs:
            rebuild = any(prefs[k]!=self.prefs[k] for k in ("external", "hidden", "external_drop"))
            self.prefs = prefs
            if rebuild:
                self.build_tools()
            self.leave_tip()
            self.place()

    def bind_accent(self):
        self.palette = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(self.w.get_screen(), self.palette, 805)
        self.accent = None
        self.portal = None
        try:
            self.portal = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES,
                None,
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Settings",
                None,
            )
            self.portal.connect("g-signal", self.appearance_changed)
            key = GLib.Variant("(ss)", ("org.freedesktop.appearance", "accent-color"))
            rgb = self.portal.call_sync(
                "ReadOne", key, Gio.DBusCallFlags.NONE, 1200, None
            ).unpack()[0]
            self.apply_accent(rgb)
        except GLib.Error:
            self.apply_accent(None)

    def appearance_changed(self, proxy, sender, signal, data):
        if signal != "SettingChanged":
            return
        group, key, value = data.unpack()
        if group == "org.freedesktop.appearance" and key == "accent-color":
            self.apply_accent(value)

    def apply_accent(self, rgb):
        if rgb and len(rgb) == 3 and all(0 <= v <= 1 for v in rgb):
            self.accent = "#{:02x}{:02x}{:02x}".format(*tuple(round(v * 255) for v in rgb))
        else:
            _, color = self.w.get_style_context().lookup_color("theme_selected_bg_color")
            self.accent = "#{:02x}{:02x}{:02x}".format(
                *tuple(round(v * 255) for v in (color.red, color.green, color.blue))
            )
        self.palette.load_from_data(("#receive:checked {background:" + self.accent + ";}").encode())
        if self.waiting:
            self.tab.set_from_pixbuf(shape(160, 7, bool(self.files), True, self.accent))

    def enter_tip(self, *_):
        self.leave_tip()
        if self.prefs["hover"] and GLib.get_monotonic_time() > self.block_until:

            def show():
                self.hover = 0
                self.expand()
                return False

            self.hover = GLib.timeout_add(self.prefs["hover"], show)

    def leave_tip(self, *_):
        if self.hover:
            GLib.source_remove(self.hover)
            self.hover = 0

    def watch_display(self):
        self.monitor = None
        self.monitor_signals = []
        self.layout_tasks = []
        screen = self.w.get_screen()
        signals = [
            screen.connect(event, self.display_changed)
            for event in ("monitors-changed", "size-changed")
        ]

        def cleanup(*_):
            self.cancel_layout_tasks()
            self.watch_monitor(None)
            for handle in signals:
                screen.disconnect(handle)

        self.w.connect("destroy", cleanup)

    def watch_monitor(self, monitor):
        if self.monitor == monitor:
            return
        for handle in self.monitor_signals:
            self.monitor.disconnect(handle)
        self.monitor = monitor
        self.monitor_signals = []
        if monitor:
            for prop in ("geometry", "workarea", "scale-factor"):
                self.monitor_signals.append(
                    monitor.connect("notify::" + prop, self.display_changed)
                )

    def cancel_layout_tasks(self):
        for handle in self.layout_tasks:
            GLib.source_remove(handle)
        self.layout_tasks.clear()

    def display_changed(self, *_):
        # XWayland may report the new output before GNOME updates its work area.
        self.cancel_layout_tasks()

        def refresh_after(ms):
            def refresh():
                self.layout_tasks.remove(handle)
                self.place()
                return False

            handle = GLib.timeout_add(ms, refresh) if ms else GLib.idle_add(refresh)
            self.layout_tasks.append(handle)

        for ms in (0, 150, 750, 1600):
            refresh_after(ms)

    def primary_monitor(self):
        display = Gdk.Display.get_default()
        return display.get_primary_monitor() or (
            display.get_monitor(0) if display.get_n_monitors() else None
        )

    def build_tools(self):
        for child in self.tools.get_children():
            child.destroy()
        self.integration = app = integrations.resolve(self.prefs['external'])
        self.right_slide.drag_dest_unset()
        if app and app.available():
            for action in app.actions:
                if app.key+':'+action.key in self.prefs['hidden']:
                    continue
                self.add_tool(app,action)
            if app.drop and self.prefs['external_drop']:
                self.right_slide.drag_dest_set(Gtk.DestDefaults.ALL,[URI],COPY)
        if not self.tools.get_children():
            btn=button('设置外接应用',self.show_settings)
            btn.set_name('note-action')
            self.tools.add(btn)
        self.tools.show_all()

    def add_tool(self,app,action):
        btn=Gtk.Button()
        btn.set_name('note-action')
        self.tools.add(btn)
        def state(running):
            btn.running=running
            label=action.label
            icon=action.icon
            if action.stop:
                label=('退出 ' if running else '启动 ')+app.name
                icon=('<path d="M15 5H6v22h9M13 16h15m-6-6 6 6-6 6"/>' if running
                      else '<path d="M17 5h9v22h-9M4 16h16m-6-6 6 6-6 6"/>')
            if btn.get_child():
                btn.get_child().destroy()
            image=(self.tool_glyph(icon,21) if icon.startswith('<') else
                   Gtk.Image.new_from_icon_name(icon,Gtk.IconSize.BUTTON))
            btn.add(image)
            image.show()
            btn.set_tooltip_text(label)
            btn.get_accessible().set_name(label)
            btn.set_sensitive(True)
        state(False)
        if action.stop and app.bus:
            btn.set_sensitive(False)
            watch=Gio.bus_watch_name(Gio.BusType.SESSION,app.bus,Gio.BusNameWatcherFlags.NONE,
                lambda *_:state(True),lambda *_:state(False))
            btn.connect('destroy',lambda *_:Gio.bus_unwatch_name(watch))
        def clicked(*_):
            selected=getattr(self.rows,'_picked_file',None)
            paths=[]
            if action.selected and (not app.attachment_label or self.prefs['attach_selected']):
                if selected and selected.reference_path in self.files:
                    paths=[str(Path(selected.reference_path).absolute())]
                elif not app.attachment_label:
                    self.status('请先选中托盘里的文件')
                    return
            if action.stop:
                btn.set_sensitive(False)
                GLib.timeout_add(1200,lambda:btn.set_sensitive(True) if btn.get_parent() else False)
            self.run_tool(action,paths,btn.running)
        btn.connect('clicked',clicked)

    def scroll_notes(self, grip, event):
        _,dx,dy=event.get_scroll_deltas()
        if abs(dx)>abs(dy) and dx:
            self.slide_notes(None,-30 if dx>0 else 30,0)
        return True

    def slide_notes(self, gesture, dx, dy):
        if self.dragging or abs(dy)>max(8,abs(dx)) or 6 <= abs(dx) < 16: return
        opened=not self.tools_open if abs(dx)<6 else dx<0
        if opened==self.tools_open: return
        self.tools_open=opened
        for left,(handle,gesture_ref) in zip((True,False),self.handles):
            handle.set_reveal_child(left==opened)
        self.grip=self.handles[0 if opened else 1][0].get_child()
        self.tray.set_size_request(98 if opened else 206,96)
        self.sc.set_size_request(98 if opened else 206,96)
        self.stack.set_size_request(-1,96)
        self.left_slide.set_reveal_child(not opened)
        self.right_slide.set_reveal_child(opened)
        self.place()

    def drop_external(self, widget, context, x, y, data, info, timestamp):
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in data.get_uris() or []]
        local = list(dict.fromkeys(path for path in paths if path))
        if local and self.tools_open and self.prefs['external_drop'] and self.integration and self.integration.drop:
            self.run_tool(None,local)

    def run_tool(self,action,paths,running=False):
        app=self.integration
        def failed():
            self.status(f'无法执行操作，请检查 {app.name} 是否可用')
        def done(proc,result):
            try:
                proc.wait_check_finish(result)
            except GLib.Error:
                failed()
        try:
            app.dispatch(action,paths,running,done)
        except (GLib.Error,OSError,ValueError):
            failed()

    def place(self):
        if self.menu:
            self.send_all.set_sensitive(bool(self.files) and not self.job)
            self.send_all.set_label("发送托盘" + (f" · {len(self.files)} 项" if self.files else ""))
        self.extra.set_visible(bool(self.extra.get_children()))
        self.clear_btn.set_sensitive(bool(self.files) and not self.dragging)
        m = self.primary_monitor()
        self.watch_monitor(m)
        if m is None:
            return
        a = m.get_workarea()
        bounds = m.get_geometry()
        slots = max(2, min(self.prefs["slots"], len(self.files), 2 + (a.width - COMPACT) // SLOT))
        # Measure the surrounding chrome separately from the animated children.
        chrome = COMPACT - 96 - 206 - ZONE_GAP
        tray_width = (min(3, max(1,len(self.files))) * SLOT + 17 if self.tools_open
                      else max(206,slots*SLOT+17))
        side = self.tools.get_preferred_width()[1] if self.tools_open else 96
        width = min(a.width, chrome + tray_width + side + 8 + 16)
        self.tip.move(bounds.x + (bounds.width - HANDLE_HIT_WIDTH) // 2, a.y)
        if self.width_tick:
            self.w.remove_tick_callback(self.width_tick)
            self.width_tick = 0
        start = self.size[0] if self.goal_width else width
        self.goal_width = width

        def resize(px):
            height = self.body.get_preferred_height_for_width(px)[1]
            self.size = px, height
            self.w.set_size_request(px, height)
            self.w.resize(px, height)
            self.w.move(bounds.x + (bounds.width - px) // 2, a.y)
            self.frame()

        if not self.open or not self.animate or start == width or self.dragging:
            resize(width)
        else:
            begin = GLib.get_monotonic_time()
            duration = 260000

            def step(*_):
                t = min(1, (GLib.get_monotonic_time() - begin) / duration)
                resize(round(start + (width - start) * (1 - (1 - t)**3)))
                if t < 1:
                    return True
                self.width_tick = 0
                return False

            self.width_tick = self.w.add_tick_callback(step)

    def frame(self):
        width, height = self.size
        p = self.progress
        side = round((width - 160) * 0.5 * (1 - p) ** 4)
        height = max(7, height - round((height - 7) * (1 - p) ** 3))
        self.surface.set_from_pixbuf(shape(width - 2 * side, height))
        t = max(0, min(1, (p - 0.36) / 0.64))
        self.body.set_opacity((1 - (1 - t)**3))

    def transition(self):
        if self.tick:
            self.w.remove_tick_callback(self.tick)
            self.tick = 0
        start = self.progress
        end = float(self.open)
        duration = (210000 if self.open else 160000) * abs(end - start) if self.animate else 0
        begin = GLib.get_monotonic_time()

        def step(*_):
            t = min(1, (GLib.get_monotonic_time() - begin) / duration) if duration else 1
            self.progress = start + (end - start) * t
            self.frame()
            if t < 1:
                return True
            self.tick = 0
            if not self.open:
                self.w.hide()
                self.tip.show_all()
                self.tip.set_opacity(1)
                handle = self.tip.get_window()
                handle.set_pass_through(False)
                handle.raise_()
                self.tip.queue_draw()
            return False

        if step():
            self.tick = self.w.add_tick_callback(step)

    def trigger(self, w, c, x, y, t):
        self.expand()
        Gdk.drag_status(c, Gdk.DragAction(0), t)
        return True

    def expand(self):
        self.cancel_timer()
        if self.open:
            self.later(4500)
            return
        if not self.open:
            self.open = True
            self.place()
            self.w.show()
            self.tip.show_all()
            self.tip.get_window().set_pass_through(True)
            self.tip.set_opacity(0)
            self.transition()
            self.later(4500)

    def hide(self):
        self.block_until = GLib.get_monotonic_time() + 420000
        self.cancel_timer()
        self.open = False
        self.place()
        self.transition()

    def cancel_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def later(self, ms=None):
        self.cancel_timer()

        def check():
            self.timer = 0
            _, x, y = Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
            a, b = self.w.get_position()
            w, h = self.w.get_size()
            if (
                not self.dragging
                and (not self.job or self.waiting)
                and not (a <= x < a + w and b <= y < b + h)
            ):
                self.hide()
            return False

        self.timer = GLib.timeout_add(ms or self.prefs["collapse"], check)

    def target(self, x, y):
        for i, b in enumerate(self.zones):
            if i and self.tools_open: continue
            u, v = self.w.translate_coordinates(b, x, y) or (-1, -1)
            if 0 <= u < b.get_allocated_width() and 0 <= v < b.get_allocated_height():
                return i
        return None

    def hot(self, n):
        for i, b in enumerate(self.zones):
            if i and self.tools_open: continue
            s = (self.stack.get_visible_child() if b == self.stack else b).get_style_context()
            (s.add_class if n == i else s.remove_class)("hot")

    def scroll_new(self, adj):
        if self.reveal_last and adj.get_upper() >= SLOT * len(self.files) + 17:
            self.reveal_last = False
            adj.set_value(max(0, adj.get_upper() - adj.get_page_size()))

    def slot_at(self, x):
        local = self.w.translate_coordinates(self.rows, x, 0)
        if not local:
            return None
        return max(0, min(len(self.files) - 1, local[0] // SLOT))

    def mark(self, index=None):
        if self.marked:
            style = self.marked.get_style_context()
            style.remove_class("before")
            style.remove_class("after")
            self.marked = None
        if index is None or not self.dragging:
            return
        old = self.files.index(self.dragging)
        if index == old:
            return
        self.marked = self.rows.get_children()[index].get_child()
        self.marked.get_style_context().add_class("before" if index < old else "after")

    def edge_scroll(self, direction):
        self.edge = direction
        if not direction:
            if self.edge_timer:
                GLib.source_remove(self.edge_timer)
                self.edge_timer = 0
        elif not self.edge_timer:

            def scroll():
                adj = self.sc.get_hadjustment()
                adj.set_value(adj.get_value() + self.edge * 10)
                self.mark(self.slot_at(self.drag_x))
                return True

            self.edge_timer = GLib.timeout_add(30, scroll)

    def motion(self, w, c, x, y, t):
        if not w.drag_dest_find_target(c, None):
            return False
        self.expand()
        n = self.target(x, y)
        if n == 1 and self.job:
            n = None
        self.hot(None if self.dragging and n == 0 else n)
        if self.dragging and n == 0:
            self.drag_x = x
            u, _ = self.w.translate_coordinates(self.stack, x, y)
            self.mark(self.slot_at(x))
            self.edge_scroll(
                -1 if u < 24 else 1 if u > self.stack.get_allocated_width() - 24 else 0
            )
        else:
            self.mark()
            self.edge_scroll(0)
        Gdk.drag_status(c, COPY if n != None else Gdk.DragAction(0), t)
        return True

    def leave(self, *_):
        self.hot(None)
        self.mark()
        self.edge_scroll(0)
        self.later()

    def request_drop(self, w, c, x, y, t):
        fmt = w.drag_dest_find_target(c, None)
        if not fmt or self.target(x, y) == None:
            return False
        w.drag_get_data(c, fmt, t)
        return True

    def drop(self, w, c, x, y, data, info, t):
        n = self.target(x, y)
        paths = [Gio.File.new_for_uri(u).get_path() for u in (data.get_uris() or [])]
        ok = False
        try:
            if not paths or not all(p and os.path.exists(p) for p in paths):
                self.note.set_text("请拖入仍然存在的本地文件")
            elif n == 0:
                if self.dragging:
                    # Keep the actual GTK drag source alive through drag-end.
                    if paths != [self.dragging]:
                        return
                    old = self.files.index(self.dragging)
                    new = self.slot_at(x)
                    if new is not None and old != new:
                        self.files.insert(new, self.files.pop(old))
                        self.rows.reorder_child(self.rows.get_children()[old], new)
                else:
                    updated = list(dict.fromkeys(self.files + paths))
                    if updated != self.files:
                        self.files = updated
                        self.refresh(reveal=True)
                ok = True
            elif n == 1 and not self.job:
                ok = all(os.path.isfile(p) for p in paths)
                self.start(paths)
        finally:
            Gtk.drag_finish(c, ok, False, t)
            self.leave()

    def add_screenshot(self, path):
        if self.dragging:
            return True
        if os.path.isfile(path) and path not in self.files:
            self.files.append(path)
            self.refresh(reveal=True)
        return False

    def screenshot(self):
        if self.shot_request or self.dragging:
            return
        if self.open:
            self.hide()
        self.shot_request = True
        GLib.timeout_add(200 if self.tick else 40, self.request_screenshot)

    def request_screenshot(self):
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        service = "org.freedesktop.portal.Desktop"
        token = "shelf_" + uid.uuid4().hex
        owner = bus.get_unique_name()[1:].replace(".", "_")
        self.shot_request = "/org/freedesktop/portal/desktop/request/" + owner + "/" + token

        def complete(error=None):
            bus.signal_unsubscribe(subscription)
            self.shot_request = None
            if error:
                print(error, file=sys.stderr)
                sp.Popen(["/usr/bin/notify-send", "文件中转站", "无法获取截图，请重试"])

        def response(conn, sender, path, iface, name, params):
            if path != self.shot_request:
                return
            code, result = params.unpack()
            if code:
                complete(None if code == 1 else "Screenshot portal failed")
                return
            uri = result.get("uri", "")
            file = Gio.File.new_for_uri(uri).get_path() if uri else None
            if not file or not os.path.isfile(file):
                complete("Screenshot file unavailable")
                return
            complete()
            if self.add_screenshot(file):
                GLib.timeout_add(150, self.add_screenshot, file)

        def requested(conn, result):
            try:
                handle = conn.call_finish(result).unpack()[0]
                if self.shot_request:
                    self.shot_request = handle
            except GLib.Error as err:
                complete(err)

        subscription = bus.signal_subscribe(
            service,
            "org.freedesktop.portal.Request",
            "Response",
            None,
            None,
            Gio.DBusSignalFlags.NONE,
            response,
        )
        options = {"interactive": GLib.Variant("b", True), "handle_token": GLib.Variant("s", token)}
        bus.call(
            service,
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot",
            "Screenshot",
            GLib.Variant("(sa{sv})", ("", options)),
            GLib.VariantType.new("(o)"),
            Gio.DBusCallFlags.NONE,
            30000,
            None,
            requested,
        )
        return False

    def hint(self):
        if not self.job and not self.menu:
            self.status("拖入暂存，拖出复制到目标位置")
            self.place()

    def paste(self):
        if self.dragging or self.job or not self.paste_btn.get_sensitive():
            return
        self.paste_btn.set_sensitive(False)
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clip.request_contents(Gdk.Atom.intern("TARGETS", False), self.paste_targets)

    def paste_targets(self, clip, selection, *_):
        ok, atoms = selection.get_targets()
        targets = {a.name(): a for a in atoms} if ok else {}
        if any(name.startswith("image/") for name in targets):
            clip.request_image(self.paste_image)
            return
        for mime in ("x-special/gnome-copied-files", "text/uri-list"):
            if mime in targets:
                clip.request_contents(targets[mime], self.paste_files)
                return
        html = next((atom for name, atom in targets.items() if name.startswith("text/html")), None)

        def text_received(cb, text, *_):
            if not text and html:
                cb.request_contents(html, self.paste_html)
            else:
                self.finish_paste(text=text)

        clip.request_text(text_received)

    def paste_image(self, clip, image, *_):
        self.finish_paste(image=image)

    def paste_files(self, clip, selection, *_):
        raw = selection.get_data() or b""
        try:
            paths = clipboard_files(raw)
            urls = [
                line
                for line in raw.decode().splitlines()
                if line.startswith(("https://", "http://"))
            ]
        except UnicodeError:
            return self.finish_paste()
        self.finish_paste(paths=paths, text="\n".join(urls) if not paths else None)

    def paste_html(self, clip, selection, *_):
        raw = selection.get_data() or b""
        parser = ClipboardHTML()
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
        parser.feed(raw.decode(encoding, "replace").rstrip("\0"))
        parser.close()
        self.finish_paste(text="".join(parser.parts).strip())

    def finish_paste(self, paths=(), text=None, image=None):
        self.paste_btn.set_sensitive(True)
        if self.dragging or self.job:
            return
        if text or image is not None:
            try:
                if not hasattr(self, "clip_dir"):
                    self.clip_dir = tempfile.TemporaryDirectory(
                        prefix="dropland-", dir=GLib.get_user_runtime_dir()
                    )
                suffix = ".png" if image is not None else ".txt"
                with tempfile.NamedTemporaryFile(
                    dir=self.clip_dir.name,
                    prefix=time.strftime("剪贴板-%H%M%S-"),
                    suffix=suffix,
                    delete=False,
                ) as f:
                    if image is not None:
                        ok, data = image.save_to_bufferv("png", [], [])
                        if not ok:
                            raise OSError()
                        f.write(data)
                    else:
                        f.write(text.encode("utf-8"))
                paths = [f.name]
            except (OSError, GLib.Error, UnicodeError):
                self.status("无法保存剪贴板内容")
                return
        added = [p for p in paths if p not in self.files]
        if not added:
            self.status("文件已在托盘中" if paths else "剪贴板为空或格式不支持")
            return
        self.files.extend(added)
        self.refresh(reveal=True)

    def clear(self):
        if self.dragging:
            return
        self.files = []
        self.refresh()

    def remove(self, p):
        if self.dragging or p not in self.files:
            return
        self.files.remove(p)
        self.refresh()

    def refresh(self, reveal=False):
        self.rows._picked_file = None
        self.reveal_last = reveal
        for child in self.rows.get_children():
            child.destroy()
        for p in self.files:
            row = Gtk.Overlay()
            self.rows.add(row)
            b = Gtk.Button()
            b.set_name("file")
            b.set_tooltip_text(p)
            b.set_size_request(90, 88)
            b.reference_path = p
            bind_file(b, self.rows, lambda p=p: Gio.AppInfo.launch_default_for_uri(Path(p).as_uri(), None))
            content = Gtk.Box(orientation=1, spacing=2, valign=Gtk.Align.CENTER, margin_top=5)
            b.add(content)
            icon = (
                Gio.content_type_get_icon(Gio.content_type_guess(p, None)[0])
                if not os.path.isdir(p)
                else Gio.ThemedIcon.new("folder")
            )
            image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
            image.set_pixel_size(44)
            if os.path.isfile(p):
                load_thumbnail(image, p)
            content.add(image)
            content.add(file_label(p))
            b.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [URI], COPY)
            b.connect("drag-data-get", lambda b, c, d, i, t, p=p: d.set_uris([Path(p).as_uri()]))
            b.connect('drag-begin', lambda widget, ctx, p=p: self.begin(widget, p))
            b.connect_after('drag-begin', file_drag_icon, image, icon)
            b.connect("drag-end", self.end)
            row.add(b)
            remove = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START)
            remove.set_name("remove")
            remove.set_tooltip_text("从托盘移除")
            remove.set_opacity(0)
            remove.get_accessible().set_name("从托盘移除 " + Path(p).name)
            cross = Gtk.Image.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
            cross.set_pixel_size(11)
            remove.add(cross)
            row.add_overlay(remove)
            remove.connect("clicked", lambda _, p=p: self.remove(p))

            def hover(widget, event, action=remove, base=b):
                if event.detail == Gdk.NotifyType.INFERIOR:
                    return False
                over = event.type == Gdk.EventType.ENTER_NOTIFY and not self.dragging
                action.set_opacity(1 if over else 0)
                style = base.get_style_context()
                (style.add_class if over else style.remove_class)("over")
                return False

            for widget in (b, remove):
                widget.connect("enter-notify-event", hover)
                widget.connect("leave-notify-event", hover)
        self.rows.show_all()
        self.stack.set_visible_child_name("files" if self.files else "empty")
        self.tab.set_from_pixbuf(shape(160, 7, bool(self.files), self.waiting, self.accent))
        if not self.job and not self.extra.get_children():
            self.tray_status()
        self.place()
        if reveal:
            self.scroll_new(self.sc.get_hadjustment())

    def desktop_target(self, path):
        if Path(path).suffix.lower() != '.txt' or not Path(path).is_file(): return
        target=Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        target.set_title('DropLand TXT')
        target.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
        target.set_decorated(False)
        target.set_accept_focus(False)
        target.set_skip_taskbar_hint(True)
        target.set_keep_below(True)
        target.set_opacity(0.001)
        screen=target.get_screen()
        target.move(0,0)
        target.set_default_size(screen.get_width(),screen.get_height())
        target.drag_dest_set(Gtk.DestDefaults.ALL,[URI],COPY)
        def receive(_,ctx,x,y,data,info,t):
            if data.get_uris()==[Path(path).as_uri()]:
                left,top=target.get_position()
                self.note_command('--desktop-txt',[str(left+x),str(top+y),path])
        target.connect('drag-data-received',receive)
        target.show_all()
        target.get_window().lower()
        self.txt_target=target

    def close_target(self):
        target=getattr(self,'txt_target',None)
        if target:
            target.destroy()
            self.txt_target=None

    def begin(self, widget, path):
        self.close_target()
        self.desktop_target(path)
        if self.width_tick:
            self.w.remove_tick_callback(self.width_tick)
            self.width_tick = 0
        self.dragging = path
        self.cancel_timer()
        self.reveal_last = False
        self.clear_btn.set_sensitive(False)
        widget.get_style_context().add_class("origin")
        widget.get_parent().get_children()[1].set_opacity(0)
        if not self.job and not self.extra.get_children():
            self.note.set_text("拖动排序，拖到左侧投送，拖出复制")

    def end(self, widget, *_):
        self.close_target()
        self.leave()
        self.dragging = False
        widget.get_style_context().remove_class("origin")
        self.clear_btn.set_sensitive(bool(self.files) and not self.dragging)
        if not self.job and not self.extra.get_children():
            self.note.set_text(f"已暂存 {len(self.files)} 项 · 拖出即可复制")
        self.place()

    def status(self, title):
        self.note.set_text(title)
        self.note.set_tooltip_text(title)

    def tray_status(self):
        self.status(
            f"已暂存 {len(self.files)} 项 · 拖出即可复制" if self.files else "拖入文件以暂存或投送"
        )

    def reset_extra(self):
        self.menu = False
        self.menu_id += 1
        for c in self.extra.get_children():
            c.destroy()

    def controls(self, *actions):
        row = Gtk.Box(spacing=6, homogeneous=True)
        for title, fn in actions:
            btn = button(title, fn)
            btn.set_name("action")
            btn.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            btn.get_child().set_max_width_chars(14)
            row.add(btn)
        self.extra.add(row)
        return row.get_children()

    def caption(self, text, details=None):
        label = Gtk.Label(label=text, xalign=0)
        label.set_name("guide")
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(30)
        label.set_tooltip_text(details or text)
        self.extra.add(label)
        return label

    def render(self):
        self.extra.show_all()
        self.place()

    def dismiss(self):
        self.reset_extra()
        self.tray_status()
        self.place()

    def receiver_row(self, active=False):
        self.menu = True
        row = Gtk.Box(spacing=10)
        self.extra.add(row)
        label = Gtk.Label(label="接收 10 分钟", xalign=0)
        label.set_name("receiveTitle")
        row.pack_start(label, False, False, 6)
        sw = self.receive_btn = Gtk.Switch(valign=Gtk.Align.CENTER)
        sw.set_name("receive")
        sw.get_accessible().set_name("隔空投送接收")
        sw.set_active(active)
        sw.set_sensitive(active)
        sw.set_tooltip_text("关闭接收" if active else "正在检查 Wi-Fi 与蓝牙")
        sw.connect("state-set", self.toggle_receive)
        row.add(sw)
        self.send_all = button("发送托盘", lambda: self.start(self.files))
        self.send_all.set_name("action")
        self.send_all.set_size_request(116, -1)
        row.pack_end(self.send_all, False, False, 0)
        self.render()

    def toggle_receive(self, sw, on):
        if sw != self.receive_btn or not self.menu or not sw.get_sensitive():
            return True
        # GtkSwitch.active controls the thumb. Keep state (the track) off until ready.
        if on and not self.job:
            self.start(None)
        elif not on and self.job and not self.job.is_set():
            self.job.set()
            self.status("正在关闭接收…" if self.waiting else "正在取消开启…")
            self.waiting = False
            self.tab.set_from_pixbuf(shape(160, 7, bool(self.files)))
            sw.set_sensitive(False)
            sw.set_state(False)
        return True

    def available(self):
        if os.access(OWLY, os.X_OK):
            return True
        self.status("隔空投送需要安装 Owly 0.5.0")
        return False

    def share(self):
        if not self.available():
            return
        if self.job:
            return
        if self.menu:
            self.dismiss()
            return
        self.open_receiver()

    def open_receiver(self, message=None):
        self.reset_extra()
        token = self.menu_id
        self.status(message or "正在检测 Wi-Fi…")
        self.plan = None
        self.receiver_row()

        def inspect():
            try:
                bt = bluetooth_ready()
                plan = channel_options()
                GLib.idle_add(self.ready_menu, token, plan, bt, None)
            except (RuntimeError, sp.SubprocessError, OSError) as e:
                GLib.idle_add(
                    self.ready_menu,
                    token,
                    None,
                    None,
                    str(e) if isinstance(e, RuntimeError) else "无法读取 Wi-Fi 状态",
                )

        threading.Thread(target=inspect, daemon=True).start()

    def ready_menu(self, token, plan, bt, error):
        if self.menu_id != token or self.job:
            return
        self.plan = plan
        if error or bt is False:
            msg = error or "请开启蓝牙后重试"
            self.reset_extra()
            self.status(msg)
            self.controls(("重新检测", self.open_receiver), ("取消", self.dismiss))
            self.render()
            return
        if self.note.get_text() == "正在检测 Wi-Fi…":
            self.status("隔空投送 · 接收已关闭")
        self.receive_btn.set_tooltip_text("开启后附近所有人可见，接收一批后关闭")
        self.receive_btn.set_sensitive(True)
        self.render()

    def confirm_switch(self, paths, options):
        if any(p[-1] and p[1] for p in options):
            self.caption("开放网络未加密，同名接入点可能被冒用")
        if any(p[1] for p in options):
            self.caption("切换仅影响本机，可能短暂断网，结束后尝试恢复")

        def proceed(selected):
            self.reset_extra()
            if paths is None:
                self.receiver_row()
                self.receive_btn.set_sensitive(True)
            self.start(paths, selected)
            if paths is None and self.job:
                self.receive_btn.set_active(True)

        actions = []
        for option in options:
            label = ("切至 " if option[1] else "当前 ") + str(option[2])
            actions.append((label, lambda p=option: proceed(p)))
        buttons = self.controls(*actions, ("取消", self.dismiss))
        buttons[0].set_name("primary")

    def start(self, paths, switch=None):
        if not self.available():
            return
        if self.job:
            return
        if paths is not None:
            paths = list(dict.fromkeys(paths))
            if not paths or not all(os.path.isfile(p) for p in paths):
                self.status("请选择本地文件，文件夹请先压缩")
                return
        if paths is not None:
            self.reset_extra()
        self.folder_error = False
        job = self.job = threading.Event()
        self.status("正在检测 Wi-Fi…")
        if paths is None:
            self.receive_btn.set_tooltip_text("点击取消开启")
            self.send_all.set_sensitive(False)
        else:
            self.controls(("取消", job.set))
            self.render()
        threading.Thread(target=self.run, args=(job, paths, switch), daemon=True).start()

    def choose(self, job, peers, choice):
        if job != self.job or job.is_set():
            return
        self.reset_extra()
        self.status("选择接收设备 · 45 秒内有效")

        def send(ident):
            if choice or job.is_set():
                return
            choice.append(ident)
            self.reset_extra()
            self.controls(("取消发送", job.set))
            self.render()

        # The CLI lists a service ID, display name and address, without model or photo.
        avatar = GdkPixbuf.PixbufLoader.new_with_type("svg")
        avatar.write(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="52" height="52" viewBox="0 0 52 52"><circle cx="26" cy="26" r="26" fill="white"/><g fill="#bec2c9"><circle cx="26" cy="19" r="8.3"/><path d="M10.5 41C11 25.5 41 25.5 41.5 41A21.6 21.6 0 0 1 10.5 41"/></g></svg>'
        )
        avatar.close()
        strip = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroll.set_size_request(-1, 96)
        scroll.add(strip)
        self.extra.add(scroll)
        for ident, name, addr in peers:
            title = clean_label(name).strip() or "未命名设备"
            b = Gtk.Button()
            b.set_name("peer")
            b.set_size_request(108, 86)
            b.set_tooltip_text(title + " · " + addr)
            b.get_accessible().set_name(title)
            box = Gtk.Box(orientation=1, spacing=6, valign=Gtk.Align.CENTER)
            box.add(Gtk.Image.new_from_pixbuf(avatar.get_pixbuf()))
            label = Gtk.Label(label=title, justify=Gtk.Justification.CENTER)
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            label.set_max_width_chars(1)
            box.add(label)
            b.add(box)
            b.connect("clicked", lambda _, ident=ident: send(ident))
            strip.add(b)
        self.controls(("取消", job.set))
        self.render()

    def update(self, job, event, *args):
        if job != self.job or (job.is_set() and event != "restore"):
            return
        if event == "searching":
            self.reset_extra()
            channel = args[0]
            self.status(f"搜索中 · 本机信道 {channel}" if channel else "正在搜索附近设备…")
            self.caption("无需连接同一 Wi-Fi · 双方开启 Wi-Fi 和蓝牙")
            self.caption("请对方将隔空投送设为「所有人 10 分钟」")
            self.controls(("取消", job.set))
            self.render()
            return
        if event == "received":
            self.status("文件已接收")
            try:
                folder = args[0]
                if not folder.is_dir():
                    raise OSError()
                if self.prefs["open_folder"]:
                    Gio.AppInfo.launch_default_for_uri(folder.as_uri(), None)
                self.hide()
            except (GLib.Error, OSError):
                self.folder_error = True
            return
        if event == "status":
            self.status(args[0])
            return
        if event == "clock":
            left = args[0]
            self.status(f"接收已开启 · {left // 60:02d}:{left % 60:02d}")
            return
        if event == "ready" and self.menu:
            self.waiting = True
            self.receive_btn.set_state(True)
            self.receive_btn.set_tooltip_text("关闭接收")
            self.tab.set_from_pixbuf(shape(160, 7, bool(self.files), True, self.accent))
            self.later(2500)
            return
        self.reset_extra()
        self.waiting = event == "ready"
        self.tab.set_from_pixbuf(
            shape(160, 7, bool(self.files), event in ("ready", "offer", "incoming"), self.accent)
        )
        if event == "ready":
            self.receiver_row(True)
            self.later(2500)
        elif event == "offer":
            (sender, names), reply, expiry = args
            self.expand()
            self.status(sender + " 请求投送")
            self.caption(f"{len(names)} 个文件 · " + names[0], "\n".join(names[:20]))
            self.caption("仅接收你认识的设备发来的文件")

            def respond(allow):
                if not reply and time.monotonic() < expiry:
                    reply.append(allow)
                    yes.set_sensitive(False)
                    no.set_sensitive(False)

            no, yes = self.controls(
                ("拒绝", lambda: respond(False)), ("接收", lambda: respond(True))
            )
            yes.set_name("primary")
            yes.set_sensitive(False)

            def countdown():
                if self.job != job or reply or not yes.get_parent():
                    return False
                left = expiry - time.monotonic()
                yes.set_sensitive(0 < left < 13)
                yes.set_label(f"接收 · {max(0, int(left + 0.99))} 秒")
                return left > 0

            countdown()
            GLib.timeout_add(200, countdown)
        elif event == "incoming":
            self.status("正在接收文件…")
            self.controls(("取消传输", job.set))
        elif event == "restore":
            self.status("正在恢复原 Wi-Fi…")
            self.receiver_row()
        self.render()

    def finish(self, msg, paths, plan=None):
        self.job = None
        self.waiting = False
        self.reset_extra()
        self.status(msg)
        self.tab.set_from_pixbuf(shape(160, 7, bool(self.files)))
        if plan:
            self.confirm_switch(paths, plan)
        elif msg == "当前网络不支持隔空投送":
            retry = self.open_receiver if paths is None else lambda: self.start(paths)
            self.controls(("重新检测", retry), ("取消", self.dismiss))
        elif paths is None:
            failed = getattr(self, "folder_error", False)
            if failed:
                msg = "文件已接收，无法打开文件夹"
            self.open_receiver(msg)
            if failed or "恢复状态" in msg:
                self.expand()
        elif paths:
            self.caption(Path(paths[0]).name + f" · 共 {len(paths)} 个文件")
            self.controls(("重试", lambda: self.start(paths)), ("取消", self.dismiss))
        self.render()
        self.later(6000)

    def run(self, job, paths, switch):
        wifi = WifiSession()
        attempted = None
        pending = None

        def notify(event, *args):
            GLib.idle_add(self.update, job, event, *args)

        radio = None
        choice = []
        msg = "未能启动隔空投送"
        retry = paths

        def command(*args, timeout=15):
            if job.is_set():
                raise RuntimeError("已取消")
            with sp.Popen([OWLY, *args], stdout=sp.PIPE, stderr=sp.PIPE, text=True) as p:
                until = time.monotonic() + timeout
                while True:
                    if job.is_set() or time.monotonic() > until:
                        p.kill()
                        raise RuntimeError("操作超时")
                    try:
                        out, err = p.communicate(timeout=0.3)
                        return p.returncode, out, err
                    except sp.TimeoutExpired:
                        pass

        try:
            options = channel_options(job)
            if job.is_set():
                return
            if switch in options:
                plan = switch
            elif switch is None and len(options) == 1 and not options[0][1]:
                plan = options[0]
            else:
                pending = options
                msg = "选择投送信道" if paths is not None else "选择接收信道"
                return
            attempted = plan[2]
            rc, out, err = command("doctor")
            if not re.search(r"(?m)^mode\s+shared\b", out + err):
                raise RuntimeError("当前网卡无法共享，已保留网络连接")
            if plan[1]:
                if not re.search(r"(?m)^station\s+" + re.escape(plan[3]) + r"\s", out + err):
                    raise RuntimeError("接入网卡不匹配，已保留当前网络")
                notify("status", f"正在切换至信道 {plan[2]}…")
                wifi.activate(plan, job)
                rc, out, err = command("doctor")
            if "only share channel" in out + err or not re.search(
                r"(?m)^mode\s+shared\b", out + err
            ):
                raise RuntimeError("仍未接入兼容信道，请重新检测")
            if job.is_set():
                return
            if not Path("/sys/class/net/awdl0").exists():
                radio = sp.Popen(
                    [OWLY, "radio", "up", "--for", "900"], stdout=sp.PIPE, stderr=sp.STDOUT
                )
                radio_ready(radio, job)
            if job.is_set():
                return
            if paths is None:
                msg = listen(job, notify, SAVE_DIR, radio=radio)
                return
            notify("searching", attempted)
            seconds = self.prefs["seconds"]
            rc, out, err = command("browse", "--name", DEVICE_NAME, "--seconds", str(seconds), timeout=seconds + 8)
            peers = list(browse(out))
            if not peers:
                raise RuntimeError("未找到设备，请检查对方的可见性")
            GLib.idle_add(self.choose, job, peers, choice)
            for _ in range(450):
                if choice:
                    break
                if job.wait(0.1):
                    break
            if not choice or job.is_set():
                raise RuntimeError("设备选择已超时")
            notify("status", "正在发送 · 等待对方接收")
            rc, out, err = command(
                "send", "--name", DEVICE_NAME, "--to=" + choice[0], "--", *paths, timeout=800
            )
            if rc or "delivered" not in out:
                raise RuntimeError("对方已拒绝" if "declined" in out else "投送未完成")
            msg = "文件已送达"
            retry = None
        except RuntimeError as e:
            msg = str(e)
        except sp.SubprocessError:
            msg = "网络操作未完成，请检查 Wi-Fi"
        except OSError:
            msg = "无法启动服务或写入接收目录"
        except (ValueError, GLib.Error) as e:
            print(type(e).__name__, file=sys.stderr)
        finally:
            if radio and radio.poll() == None:
                try:
                    radio.send_signal(signal.SIGINT)
                    try:
                        radio.wait(timeout=4)
                    except sp.TimeoutExpired:
                        radio.kill()
                        radio.wait()
                except OSError:
                    pass
            if job.is_set():
                pending = None
                msg = "已停止接收" if paths is None else "已取消"
                retry = None if paths is None else []
            if wifi.temp:
                notify("restore")
                try:
                    wifi.close()
                except (sp.SubprocessError, OSError, RuntimeError, ValueError):
                    msg += " · 请检查 Wi-Fi 恢复状态"
            if retry and attempted and not job.is_set() and "恢复状态" not in msg:
                try:
                    available = channel_options(job, retry=True)
                    channels = [p[2] for p in available]
                    if attempted in channels:
                        i = channels.index(attempted) + 1
                        available = available[i:] + available[:i]
                    pending = available
                    if msg == "未找到设备，请检查对方的可见性":
                        msg = f"信道 {attempted} 未找到设备 · 选择信道重试"
                except (RuntimeError, sp.SubprocessError, OSError):
                    pass
            if job.is_set():
                pending = None
                retry = None if paths is None else []
            GLib.idle_add(self.finish, msg, retry, pending)


if __name__ == "__main__":
    app = Gtk.Application(
        application_id="io.github.zhuo1qun.dropLand",
        flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
    )

    def activate(app, cmd):
        args = cmd.get_arguments()[1:]
        existing = hasattr(app, "shelf")
        if not existing:
            app.hold()
            app.shelf = Shelf()
            preferences.CONFIG.parent.mkdir(parents=True, exist_ok=True)
            app.watch = Gio.File.new_for_path(str(preferences.CONFIG)).monitor_file(
                Gio.FileMonitorFlags.NONE, None)
            app.watch.connect("changed", lambda *_: app.shelf.reload_settings())
        if "--quit" in args or "--request-quit" in args:
            if app.shelf.job or app.shelf.dragging or app.shelf.shot_request:
                return 1
            if "--request-quit" in args and app.shelf.files:
                return 2
            app.quit()
        elif "--settings" in args:
            app.shelf.show_settings()
        elif "--capture" in args:
            app.shelf.screenshot()
        elif existing or "--open" in args:
            app.shelf.expand()
        return 0

    app.connect("command-line", activate)
    sys.exit(app.run(sys.argv))
