# dropLand

[简体中文](README.md) · [MIT](LICENSE)

A temporary file shelf at the top of your GNOME desktop. Drag files to the top center, switch windows, then drag them out to copy them. The current interface is in Simplified Chinese.

Click the gear or run `dropland --settings` to customize hover and collapse delays, visible file count, discovery duration and opening the folder after a transfer. Changes are saved automatically in `~/.config/dropland/settings.json`.

![A shelf with five sample files](docs/shelf.png)

## Install

Tested on Ubuntu 26.04 with GNOME 50 and XWayland. The GTK 3 popup uses X11 positioning. A Wayland session needs XWayland.

```bash
sudo apt install git python3 python3-gi gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common xwayland libnotify-bin
git clone https://github.com/zhuo1qun/dropLand.git
cd dropLand
./install.py
~/.local/bin/dropland --open
```

Run the installer as your desktop user. Use `./install.py --autostart` to launch at login, or run `/usr/bin/python3 src/dropland.py --open` from the checkout without installing.

- Hover over the small handle or drag files to the top center of the primary display.
- Drop files and folders on the right. Reorder them by dragging. The shelf grows to seven visible items and scrolls horizontally beyond that.
- Click 粘贴 (Paste) next to Clear to add copied local files, images as PNG, or plain and rich text as UTF-8 TXT. The clipboard is read only on click. Generated files are temporary and cleaned up on normal exit. Drag them out to keep a copy.
- Click × or Clear to forget a file. Originals stay in place. The shelf holds references in memory until the app exits.
- For screenshots, create a GNOME custom shortcut such as Alt+Shift+4. Run `printf '%s\n' "$HOME/.local/bin/dropland --capture"` to print the exact command to bind. This requires an interactive desktop screenshot portal.

## Optional AirDrop support

Install [Owly 0.5.0](https://github.com/t4t5/owly/releases/tag/v0.5.0) separately using its official system package, including the radio service. Check [hardware compatibility](https://github.com/t4t5/owly#supported-hardware), run `owly doctor`, then restart dropLand. The CLI adapter targets the 0.5.0 text format.

![Nearby device picker with simulated devices](docs/nearby.png)

**Send** by dropping local files on the left and choosing a device. Zip folders first. Click the AirDrop tile to send the whole shelf or enable receiving.

**Receive** by switching on the ten-minute session. Click again during setup to cancel. When the switch takes on your accent color, look for your Linux login name in the Apple share sheet. Anyone nearby can discover the receiver during that session. Requests require explicit approval and time out automatically. The receiver stops after one batch and opens the containing folder under your Downloads directory, in `隔空投送`.

**Network behavior.** This build targets Owly shared mode with Bluetooth, NetworkManager, a systemd user session and one connected Wi-Fi interface. Shared mode needs channel 6, 44 or 149. Scanning checks cached results first. Both sending and receiving require confirmation before switching. On open networks a matching name cannot establish trust. Switching to a compatible access point with matching SSID and security may briefly interrupt connectivity. The app uses a temporary profile and attempts to restore the original connection afterwards, with a fallback cleanup timer. It does not change the router. See [Owly troubleshooting](https://github.com/t4t5/owly#known-issues) for discovery issues.

## Remove

Stop active transfers first. From the checkout run:

```bash
~/.local/bin/dropland --quit
./install.py --uninstall
```

Downloads, custom shortcuts and Owly are kept. See [development and credits](README.md#开发) for the test commands and related projects.
