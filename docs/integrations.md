# 外接应用接口 v1

右侧工具区一次连接一个应用。打开设置 → 外接应用，搜索已安装应用或选择「不连接」。工具按钮的可见性按应用保存。拖入开关对整个工具区生效。移除连接不会关闭、卸载外部应用，也不会更改系统默认打开方式。

## 系统应用

普通应用使用桌面环境注册的 .desktop 条目。通过 Gio.AppInfo.launch 启动，支持文件或 URI 的应用还可打开托盘选中文件、接收拖入的本地文件。能否打开具体格式取决于目标应用。配置只保存桌面 ID，不接受自定义命令行。

## 专用适配器

在 src/integrations.py 中声明 Integration 并注册到 BUILTINS。key 是稳定 ID，name 为显示名，actions 决定按钮顺序。executable 在用户的 .local/bin 和 PATH 中查找。通过参数数组执行，不拼接 shell 命令。每个 Action 包含稳定的 key、标题、图标和一个命令参数。selected 表示携带选中的本地文件。attachment_label 非空时文件可选。带 stop 的按钮通过 bus 所指的会话总线名称监听运行状态。退出仅针对所属应用。drop 接收去重后的本地绝对路径，每个文件占一个参数。成功返回 0。

| Mapp Desktop 操作 | 参数 |
|---|---|
| 新建便签 | --new-note [文件] |
| 打开画布或启动 | --board |
| 整理桌面 | --organize |
| 切换便签显示 | --toggle-widgets |
| 从文件生成便签 | --import-note 文件… |
| 退出 Mapp Desktop | --quit |

Mapp Desktop 的可执行文件为 mapp-desktop，会话总线名称为 io.mapp.WidgetsSeven。
