---
name: awp-workflow
description: 独立 Codex 处理 AWP 项目问答、方案、实现和工作台文档时，按本轮意图获取项目规则与适用 Skill。也适用于没有工作台任务的项目工作。
---

# AWP 工作流

复用用户本机 Daemon 的 `awp` MCP 连接，不重复注册连接、不修改 Hook 信任，
不把后台业务提示词复制到本地配置。

## 每轮先取当前规则

普通聊天和无关项目跳过。处理 AWP 项目工作时，每轮先调用只读工具
`awp_get_task_context`。无工作台任务也能调用，不传用户原话、对话或本地路径。

- 分别选择 `mode` 和 `task_type`。同一段代码，解释原理选 `ask` + `code`，
  设计方案选 `plan` + `code`，明确要求执行才用 `agent` + `code`。
  用户分组和 Codex 审批模式不决定本轮意图。只读分析不得改文件。
- 能识别任务类型时优先传 `code`、`config`、`doc`、`bugfix`、`review`、`test`、
  `ue`、`data` 或 `custom`。无法识别才传 `task_type=default`，由 Daemon 根据
  已认证项目的用户分组推荐类型，如程序组推荐 `code`，策划组推荐 `doc`。
  已知是配置修改，即使用户属于程序组也传 `config`。仅明确的 Doc 润色问答或执行
  （`ask` 或 `agent`）传 `requirement_variant=polish`。
- 已知 `project_id` 必传。用户明确引用旧任务且已知其节点 ID 时，传
  `task_node_id`，类型不明时传 `task_type=default` 由 Daemon 核实并解析。
  不用需求 ID、工单号或最近打开的任务代替。切换项目、任务或模式后重新获取。

## 读全规则再执行

1. 核对 `status`、项目、模式和类型。只有上下文里已有与 `base_id` 匹配的完整
   `[AWP base …]` 通用规则时才跳过补取。标记不符、正文缺失或截断时，
   将 `base_cursor` 原样传给同一工具的 `cursor`，其余参数与初次请求一致。
2. 保留首个响应及补取响应的分页信息。每次收到 `next_cursor`，都将它原样作为
   `cursor` 继续调用同一工具，其他参数不变。各自读到没有下一页再执行。
   续取失败时说明规则不完整，不将半截规则当作执行授权。
3. 遵循已读全的通用规则和本轮 `rules`。若 `fallback` 表示回退，以实际返回为准。
   核对 `skills.status` 和警告，按本轮 `skills.items` 的 `load` 指引读取相关正文。
   不将看到名称视作已读，不因返回规则扩大写权限。
4. 仅当本轮列表包含 `gameplay-guide` 且涉及局内玩法方案或实现时，
   调用 `awp_gameplay_guide`。写方案传 `mode=plan`，执行传 `mode=agent`。
   先不传 `chapters` 取目录，再按需每次读取 1 至 3 章。清单不可用时说明缺失。

## 定位工作台任务

- 已知任务节点 ID 时用 `awp_knowledge_get_node` 核实；否则用
  `awp_knowledge_search_nodes` 检索 Workbench 树并检查节点。多个匹配时询问，
  不选择最近打开的任务。确认旧任务 ID 后重新取规则。
- 只有用户要求新任务时才定位所属需求并调用 `awp_knowledge_create_node`，
  使用要求的任务类型；不因开始新会话就创建任务。
- 不需要绑定或解绑会话。任务身份以用户确认的节点及 MCP 返回的数据为准。
  仅要求在对话里给出方案时直接回复，不创建、修改或提交工作台文档。

## 任务文档

修改已有文档前按返回的 `content_id` 调用 `awp_knowledge_get_doc` 读取正文，
使用工具返回的本地路径编辑，再调用 `awp_knowledge_submit_doc`；缺失的任务文档
使用已确认的节点、kind、role 调用 `awp_knowledge_create_doc` 创建。
本地文件修改不等于 Platform 提交成功，保留 revision/冲突检查并报告失败。

Doc 执行要求需求已经绑定 Wiki 正文；没有权威目标时请用户先在 AWP 创建
或关联，不猜测目录和初始文件名。

Confluence 发布使用 AWP 发布界面确认选项，不伪造发布 Runtime。

## 上下文生命周期

`SessionStart` 通过 MCP Prompt 取通用规则。已注入的会话恢复时只通知 Daemon。
`UserPromptSubmit` 每轮仅提供本地提醒，实际任务规则由 Codex 调工具获取。
切勿把提醒当作取词成功。项目或用户变化时建议新开会话，旧上下文不会撤回。

## 连接问题

缺少 `awp` 时请用户启动 Daemon、连接 AWP 的正确项目，并从 MCP 配置帮助
取得实际端口，保留 TLS 校验。MCP 地址需配置在用户级 `CODEX_HOME/config.toml`
的 `[mcp_servers.awp]`。区分旧版 Daemon 缺少工具、Prompt 不可用、Platform 未连接、
项目不匹配和任务无权限。工具不可用时说明本轮规则未加载，仅按已有资料和权限继续；
涉及未确认项目或写入目标时先核实，不自动建任务或套用上一轮权限。
