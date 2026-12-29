# AWP_Codex_Plugin

AWP 对外 Codex 插件的独立源码与分发仓库。只保存插件资源、marketplace
入口和本地维护工具，不包含 Platform/Daemon 源码，不配置自动发布 CI。

## 目录

```text
.agents/plugins/marketplace.json
plugins/awp-codex/
  .codex-plugin/plugin.json
  hooks/hooks.json
  hooks/session_start.ps1
  hooks/session_start.sh
  hooks/session_start.js
  hooks/task_context.json
  skills/awp-workflow/SKILL.md
  mcp.json.template
  README.md
tools/validate_plugin.py
tests/
requirements-dev.txt
```

插件本体集中在 `plugins/awp-codex/`，marketplace 入口只引用该目录，
不保存第二份插件正文。`tools/` 和 `tests/` 是维护资源，不是插件运行依赖。

## 用户安装

在已安装 Codex CLI 的终端中运行以下命令安装插件。

```powershell
codex plugin marketplace add https://github.com/GarenaFFOpen/AWP_Codex_Plugin.git --ref main
codex plugin add awp-codex@awp
```

安装后在 Codex 检查 `SessionStart`、`UserPromptSubmit` 两个 Hook 的信任状态，
并连接已登录正确项目的 AWP Daemon。仅启用 MCP 不代表 Hook 已运行。
插件 0.3.0 的按轮取词需要 Daemon 提供只读工具 `awp_get_task_context`。

## 核对任务规则

在独立 Codex 中对同一个 AWP 项目依次要求解释一段代码、给方案、动手实现。
在工具记录里核对每轮都先调用 `awp_get_task_context`，`task_type` 保持 `code`，
`mode` 依次为 `ask`、`plan`、`agent`。无工作台任务也能取词，普通聊天应跳过。
检查返回的 `project_id`、`prompt_mode`、`task_type`、`source_filename`、
`fallback`、`rules` 和 `skills.status`。启用插件、发现 Hook、成功取词和实际遵循规则
需要分别验证。旧版 Daemon 缺少工具时，首轮通用提示词仍可用，模型应说明本轮规则未加载。

明确要求执行时才选 `agent`。已知任务类型时直接传该类型，无法判断才传
`task_type=default`，由 Daemon 根据已认证项目分组推荐，例如程序用 `code`、策划用 `doc`。
首轮提示词缺失、截断或与本轮 `base_id` 不符时，用 `base_cursor` 补取通用规则。
所有响应的 `next_cursor` 都要跟到最后一页。每次把游标原样传给同一工具的 `cursor`，
其他参数不变，读完再执行。仅在本轮 `skills.items` 包含 `gameplay-guide` 且涉及局内玩法
方案或实现时读取玩法清单。

## 修改与发布

1. 修改 `plugins/awp-codex/` 下的资源，并递增
   `.codex-plugin/plugin.json` 的 `version`，同步两个 SessionStart 脚本的 `clientInfo.version`。
2. 在本地安装维护依赖并执行校验：

   ```powershell
   python -m pip install -r requirements-dev.txt
   python tools/validate_plugin.py
   python -m pytest tests -q
   ```

3. 经评审将已验证的改动提交并推送到本仓库 `main`。
   该提交对订阅者可见，就是本方案的发布；不需要创建
   `awp-plugin-stable`、运行带 Token 的发布脚本或上传 ZIP。

本仓库不自动修改版本号，也不配置 CI 自动提交、推送或发布。
版本 tag 可以按团队需要保留，但用户订阅的是 `main`，不要把来源固定
到旧 tag 后又期待自动跟随主分支更新。

已用本机 VSCode 捆绑运行时 `0.164.0-alpha.11.1` 和隔离的模拟 Git 来源
验证启动时自动同步来源、插件缓存及 Skill。网络、Git 权限、客户端版本
和 Hook 信任状态仍可能影响更新；这不等于所有运行中会话立即热更新。
需要强制刷新或排查时可以运行：

```powershell
codex plugin marketplace upgrade awp
```

## 功能边界

- `SessionStart` 只匹配 startup、resume、clear、fork。另一个 `UserPromptSubmit` Hook
  只输出插件包内固定的 `hooks/task_context.json`，不读取标准输入、对话或工作区，不联网。
  Codex 收到提醒后根据本轮意图调用工具，按返回的规则和 Skill 工作。提醒本身不能保证模型调用。
- Windows PowerShell 与 macOS Shell/JXA Hook 执行 MCP initialize、initialized 通知和 `prompts/get`，请求 `awp_agent_context`，
  将文本转为 `additionalContext`；后台仍是提示词唯一来源，不缓存正文。
- 成功输出后在 Codex 提供的 `PLUGIN_DATA` 中写会话哈希标记；OS 文件锁防止并发重复。
  同一会话恢复或 Daemon 重启后不重复注入；失败不写成功标记，下次启动/恢复可重试。
  进程在输出与标记写入之间异常终止时不能保证严格一次交付。
- 恢复已注入过的会话时，仍会请求一次 `awp_agent_context`，但不输出正文，失败也不报错；
  作用只是让 Daemon 知道这个会话又打开了。
- 插件不读取、不转发对话内容。用过 AWP 知识库的会话由本机 Daemon 整段上传到平台、不脱敏，
  默认开启；没用过的不读取。平台把 `platform.collect_standalone_sessions` 设为 `false` 即可关闭。
- macOS 使用系统 `flock` 文件锁，进程退出后自动释放。HTTP 请求头和响应仅暂存于
  权限为 0700 的独立临时目录，正常结束或失败时删除，不作为提示词缓存；强制终止可能留下临时目录。
- 首轮 Hook 默认只取通用规则，无需任务 ID。逐轮工具不创建或绑定任务，也不授予写权限。
  Hook 只向 `prompts/get` 传入 Codex SessionStart 的 `session_id`，不传 `cwd`；Daemon 校验会话标识，但默认 Base 取词不据此推断任务或建立关联。
  新版 Daemon 默认请求 `GET /api/prompts/base?audience=standalone`，与网页模板分开缓存。
  后续请求携带 `known_hash` 校验版本，按当前项目替换用户身份，并在末尾标出 `[AWP base …]`。
  旧平台忽略参数时沿用原 Base，不能据此认为本轮独立任务词已加载。
  支持 MCP Prompts 的客户端可显式传入原接口的 mode、可选 task_type 和 requirement_variant；
  指定其他模式时由 Daemon 返回 Base 与对应任务规则；build 保留 Build + Agent 组合。
  这个 MCP Prompt 不接收任务 ID。独立的 `awp_get_task_context` 工具可用明确的
  `task_node_id` 查询旧任务类型。两者都不生成文档目标，不预取全部模板。
- 后台改词或项目/用户变更后开始新会话；已有模型上下文不会撤回。发布确认仍使用 AWP 发布界面。
- 首轮 Hook 只访问 loopback MCP，禁用重定向和代理，不跳过 TLS 校验。总网络预算 7 秒，
  超时 10 秒，正文最多 64 KiB，additionalContextLimit 为 16000。它仅解析用户级
  `config.toml` 中的 `[mcp_servers.awp]` 及单独的请求头表，支持节标题和 URL 行尾注释。
  逐轮静态提醒超时 5 秒，additionalContextLimit 为 2048。
- 插件不携带后台业务提示词、Daemon 实现、个人凭据或固定开发机路径。

代码整理、本地校验和原生发现测试不能替代新版 Platform/Daemon 部署、
首轮 Hook 的真实客户端执行、从 GitHub 安装和更新插件、客户端 GUI 和 macOS
的完整验收。

## 可选原生加载测试

将 `AWP_CODEX_RUNTIME` 设置为待测客户端捆绑的 Codex 可执行文件，再运行
`python -m pytest tests/test_runtime_loading.py -q`。
测试使用独立 CODEX_HOME，只安装并检查 Plugin/Skill/Hook 元数据；
不信任或执行 Hook，不请求模型，不修改用户主配置。

设置 `AWP_DAEMON_ROOT` 为配套 AIWorkflowDaemon 目录后，可运行
`python -m pytest tests/test_daemon_prompt_integration.py -q`。
该测试需要 Daemon 的测试依赖，使用临时本地 HTTPS 服务、测试证书和隔离配置，
实际执行打包的 Hook 命令并调用真实 Daemon MCP Prompt；不访问用户真实后台或模型。

`tests/test_session_start.py` 在各平台执行对应的原生入口，覆盖去重、并发、失败重试、
配置请求头、响应大小和网络期限。`tests/test_session_start_javascript.py` 可使用开发机的
Node 验证 macOS 脚本中的纯 JavaScript 协议逻辑；Node 仅供测试，插件运行不需要。
跨平台逻辑测试不能替代 Mac 上的 osascript、系统 TLS、文件锁及真实客户端验收。
