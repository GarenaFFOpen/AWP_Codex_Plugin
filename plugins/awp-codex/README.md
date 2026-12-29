# AWP Codex Plugin

本目录是插件本体，包含 manifest、首轮 SessionStart Hook、工作流 Skill
和 MCP 配置示例。完整安装、主分支发布及本地校验步骤见
[仓库说明](../../README.md)。

插件复用用户本机 `awp` MCP，后台提示词仍由 Platform 管理；
没有打包第二套 MCP 服务或业务模板。

SessionStart 在 Windows 使用系统自带的 Windows PowerShell 5.1，在 macOS 使用系统自带的
Shell、osascript（JavaScript for Automation）、Foundation 和 curl，两端都不需要额外安装运行时。
Hook 自动选择入口，当前未提供 Linux 入口。脚本读取用户级 Codex 的 awp URL，
通过 MCP `prompts/get` 获取通用规则并输出 Hook 上下文。
成功会话标记保存在 PLUGIN_DATA，不持久缓存提示词正文；普通消息不重复取词。
macOS 请求过程使用权限受限的临时目录，结束时清理。两端都需要已登录的 AWP 网页
连接同一个 Daemon、选择正确项目，才能获取 Platform 提示词。
没有任务绑定或解绑工具，也不自动选择任务。完整依赖、失败边界和测试说明见仓库 README。
