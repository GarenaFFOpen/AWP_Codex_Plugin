---
name: awp-workflow
description: 在 Codex 中使用 AWP 工作台任务和文档。定位用户指定的需求或任务，通过现有 MCP 读取、创建和提交工作台或 Wiki 文档。
---

# AWP 工作流

复用用户本机 Daemon 的 `awp` MCP 连接，不重复注册连接、不修改 Hook 信任，
不把后台业务提示词复制到本地配置。

## 开始或继续任务

- 已知任务节点 ID 时用 `awp_knowledge_get_node` 核实；否则用
  `awp_knowledge_search_nodes` 检索 Workbench 树并检查节点。多个匹配时询问，
  不选择最近打开的任务。
- 只有用户要求新任务时才定位所属需求并调用 `awp_knowledge_create_node`，
  使用要求的任务类型；不因开始新会话就创建任务。
- 不需要绑定或解绑会话。首轮 Hook 已负责通过 MCP Prompt 获取通用规则；
  任务身份以用户确认的节点及 MCP 返回的数据为准，不假定客户端审批模式就是 AWP 业务模式。

## 任务文档

修改已有文档前按返回的 `content_id` 调用 `awp_knowledge_get_doc` 读取正文，
使用工具返回的本地路径编辑，再调用 `awp_knowledge_submit_doc`；缺失的任务文档
使用已确认的节点、kind、role 调用 `awp_knowledge_create_doc` 创建。
本地文件修改不等于 Platform 提交成功，保留 revision/冲突检查并报告失败。

Doc 执行要求需求已经绑定 Wiki 正文；没有权威目标时请用户先在 AWP 创建
或关联，不猜测目录和初始文件名。

Confluence 发布使用 AWP 发布界面确认选项，不伪造发布 Runtime。

## 上下文生命周期

Plugin 只在首次成功的 `SessionStart` 通过脚本请求 MCP Prompt；
普通消息、恢复已注入会话和 compact 不重复注入。后台修改通用规则后，
新会话读取新版本；项目或用户变化后也应开始新会话，旧上下文不会被撤回。

Hook 不自动选择任务，也不自动加载任务模式专属规则；需要 AWP 完整任务模式
或发布确认流程时使用 AWP 工作台，不把记忆中的模板当作后台当前规则。

## 连接问题

缺少 `awp` 时请用户启动 Daemon、连接 AWP 的正确项目，并从 MCP 配置帮助
取得实际端口，保留 TLS 校验。Hook 脚本需要 Python 3.11+，MCP 地址需配置在
用户级 `CODEX_HOME/config.toml` 的 `[mcp_servers.awp]`。
区分运行依赖缺失、Prompt 不可用、Platform 未连接和任务无权限；
不能因为 Plugin 已安装就声称 Hook 已注入规则。
