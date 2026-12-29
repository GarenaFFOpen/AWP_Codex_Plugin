# AWP Codex Plugin

本目录是插件本体，包含 manifest、首轮 SessionStart Hook、逐轮 UserPromptSubmit 提醒、工作流 Skill
和 MCP 配置示例。完整安装、主分支发布及本地校验步骤见
[仓库说明](../../README.md)。

插件复用用户本机 `awp` MCP，后台提示词仍由 Platform 管理；
没有打包第二套 MCP 服务或业务模板。

SessionStart 在 Windows 使用系统自带的 Windows PowerShell 5.1，在 macOS 使用系统自带的
Shell、osascript（JavaScript for Automation）、Foundation 和 curl，两端都不需要额外安装运行时。
Hook 自动选择入口，当前未提供 Linux 入口。脚本读取用户级 Codex 的 awp URL，
通过 MCP `prompts/get` 获取通用规则并输出 Hook 上下文。
成功会话标记保存在 PLUGIN_DATA，不持久缓存提示词正文。普通消息不会重复触发 SessionStart。
macOS 请求过程使用权限受限的临时目录，结束时清理。两端都需要已登录的 AWP 网页
连接同一个 Daemon、选择正确项目，才能获取 Platform 提示词。

每次提交消息时，第二个 Hook 只输出本地静态提醒，不读用户输入、对话记录或工作区，不发请求。
Codex 处理 AWP 项目时应先调用只读工具 `awp_get_task_context`，按当前意图和任务类型
获取规则与适用 Skill。仅明确执行才选 `agent`，类型不明才用 `default` 请求分组推荐。
按 `base_id` 核对通用规则，缺失时用 `base_cursor` 补取，依 `next_cursor` 读完各页再执行。
普通聊天跳过。无任务也可取词，不会自动建任务或授予写权限。
旧版 Daemon 不支持该工具时，首轮流程保持不变，本轮任务规则不可用。
安装或更新后请核对两个 Hook 的信任状态，并在新会话检查实际工具调用。
