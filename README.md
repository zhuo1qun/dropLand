# dropLand

**GNOME 顶部的文件中转站。** 把文件拖到屏幕顶部中央，松手暂存。切到另一个窗口，再拖出去。

[English](README.en.md) · [安装](#安装) · [隔空投送](#隔空投送) · [MIT](LICENSE)

设置中的「外接应用」可以管理右侧工具区，详见[外接应用接口](docs/integrations.md)。要退出 dropLand，请在「通用」页底部点击退出。
点击托盘齿轮或运行 `dropland --settings` 打开设置。悬停和收起延迟、托盘显示数量、设备搜索时长及接收后打开文件夹均可调整，修改自动保存至 `~/.config/dropland/settings.json`。

![从屏幕顶部展开的 dropLand，托盘中有五个示例文件](docs/shelf.png)

仅在点击「粘贴」时读取剪贴板。生成的临时文件在应用正常退出时清理，如需保留请先拖出复制。

## 使用

| 操作 | 结果 |
| --- | --- |
| 悬停或点击顶部细条 | 展开面板，移开后自动收起 |
| 将文件拖到右侧 | 暂存本地文件或文件夹，按路径去重 |
| 在托盘内拖动 | 调整顺序，靠近边缘自动滚动，按 Esc 取消 |
| 从托盘拖到其他应用 | 提供复制操作，保留暂存项 |
| 点击清空左侧的「粘贴」 | 添加复制的本地文件，或将图片存为 PNG、文本和常见富文本存为 UTF-8 TXT。再点「隔空投送」→「发送托盘」 |
| 悬停后点 × 或清空 | 只移除托盘中的引用，原件保留 |
| 将文件拖到左侧 | 搜索附近的 AirDrop 设备，选中后发送 |
| 点击左侧区域 | 开启限时接收，或发送整个托盘 |

托盘按文件数量居中展开，最多同时显示七项。文件名最多两行。文件引用只保留在当前进程中，退出后清空。

## 安装

主要测试环境为 Ubuntu 26.04、GNOME 50、Wayland + XWayland。窗口定位依赖 GTK 3 的 X11 后端，界面为简体中文。纯 Wayland 环境暂不支持。

```bash
sudo apt install git python3 python3-gi gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common xwayland libnotify-bin
git clone https://github.com/zhuo1qun/dropLand.git
cd dropLand
./install.py
~/.local/bin/dropland --open
```

安装脚本以普通用户运行。需要登录自启时运行 `./install.py --autostart`。也可直接从源码运行 `/usr/bin/python3 src/dropland.py --open`。

### 截图直接入托盘

在 GNOME「设置 → 键盘 → 自定义快捷键」中新建快捷键。用下面的命令打印应填写的完整路径，可绑定 Alt+Shift+4。

```bash
printf '%s\n' "$HOME/.local/bin/dropland --capture"
```

使用桌面截图门户，需要支持交互式截图的 xdg-desktop-portal 后端。完成截图后自动加入托盘，取消时不添加。安装器不会改写已有快捷键。

## 隔空投送

基础托盘和截图不依赖 Owly。需要和 Apple 设备互传时，另行安装 [Owly 0.5.0](https://github.com/t4t5/owly/releases/tag/v0.5.0) 的官方系统包。先查看[网卡支持列表](https://github.com/t4t5/owly#supported-hardware)。以 Ubuntu amd64 为例，在下载目录运行：

```bash
sudo apt install ./owly_0.5.0-1_amd64.deb
owly doctor
```

请安装完整系统包，包含 `owlyd`、D-Bus 和网络配置。dropLand 以普通用户运行，调用外部 CLI，不随仓库分发 Owly。当前适配 0.5.0 的文本接口。安装后请重启 dropLand。

| 发送 | 接收 |
| --- | --- |
| ![横向设备列表](docs/nearby.png) | ![开启接收后的倒计时和开关](docs/receive.png) |

图中设备和文件为演示数据。开关颜色跟随系统强调色。

- **发送**。将文件拖入隔空投送区，在横向列表里选设备。对方可开启「所有人，10 分钟」。文件夹请先压缩。
- **接收**。点击隔空投送，打开开关。滑块右移时正在准备，再点可取消。出现强调色和倒计时后，在 iPhone 上选择「分享 → 隔空投送 → 你的 Linux 登录用户名」。
- **隐私**。默认关闭。开启后附近所有人最多可见 10 分钟。仅手动确认后接收文件，超时拒绝。一次会话处理一批文件，完成后打开系统下载目录下的 `隔空投送` 文件夹。不会自动打开收到的文件。

### Wi-Fi 会怎样变化？

目前仅支持 Owly 的 shared 模式，需 NetworkManager、systemd 用户服务、蓝牙和一张已连接的 Wi-Fi 网卡。支持的频率为 2437、5220、5745 MHz，分别对应信道 6、44、149。

需要换信道时会检查同名、同安全模式的兼容接入点。先读取缓存，没有匹配项时再刷新。发送和接收前均需确认切换。开放网络无法仅凭同名验证接入点身份，请仅在可信环境中确认。切换可能导致本机短暂断网。程序创建临时连接配置，投送结束后尝试恢复原连接，并设置 18 分钟的兜底清理计时器。不会修改路由器。没有兼容接入点时不会强制断开 Wi-Fi。

如果找不到设备，检查 `owly doctor`、蓝牙、双方可见性及 [Owly 已知问题](https://github.com/t4t5/owly#known-issues)。接收依赖 awdl0 上的 TCP 8771。网络环境、驱动和 Apple 系统版本都可能影响发现与传输。

## 更新与卸载

请先结束投送。更新时退出后运行 `git pull --ff-only`，再重新安装并启动。卸载命令如下。

```bash
~/.local/bin/dropland --quit
./install.py --uninstall
```

卸载保留下载的文件、手工添加的快捷键和单独安装的 Owly。

## 开发

源码按界面、协议和网络管理拆分为 [dropland.py](src/dropland.py)、[airdrop.py](src/airdrop.py)、[wifi.py](src/wifi.py)。样式见 [style.css](src/style.css)。

```bash
PYTHONPATH=src /usr/bin/python3 -m unittest discover -s tests -v
# 完整界面测试另需 xvfb、xauth 和 dbus-daemon
DROPLAND_TEST_UI=1 PYTHONPATH=src xvfb-run -a -s "-screen 0 1600x1000x24" dbus-run-session -- /usr/bin/python3 -m unittest discover -s tests -v
```

测试使用模拟设备与网络，不会开启真实接收或切换 Wi-Fi。

## 致谢

界面交互参考 [Boring Notch](https://github.com/TheBoredTeam/boring.notch) 和 [NekoDrop](https://github.com/zheznanohana/nekodrop)。临时信道切换思路来自 [MultiDrop](https://github.com/digitaldanis/multidrop)。感谢 [Owly](https://github.com/t4t5/owly) 提供 Linux 上的 AirDrop 互操作能力。

dropLand 使用 [MIT 许可证](LICENSE)。独立项目，与 Apple 无隶属关系。
