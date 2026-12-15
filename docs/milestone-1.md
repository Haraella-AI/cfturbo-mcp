# Milestone 1：MCP 连接与基础设施骨架

日期：2026-12-15

## 本阶段完成

### Python MCP Server

- 新建可安装的 `cfturbo-mcp` Python 3.12 包（`src/` 布局、`uv.lock`）。
- `cfturbo_mcp serve --stdio`：官方 MCP SDK `mcp==2.3.0`，stdout 只输出 MCP 协议帧；日志与 SDK 工具错误只走 stderr/文件。
- `cfturbo_mcp preflight`：独立命令行诊断。
- 配置：状态目录、CFturbo、SimericsMP+、可选 SimericsMP、线程数、日志级别；支持命令行和环境变量覆盖。
- 分层落地：`domain`、`ports`、`application`、`adapters/storage`、`jobs`、`mcp_server`、`composition`。

### 作业与工件库

- SQLite WAL 数据库 `mcp.sqlite3`：`jobs`、`job_events`、`job_artifacts`。
- 作业 ID 形如 `job_<16 hex>`；状态机为 `queued → running → succeeded | failed | cancelled | interrupted`，每次迁移写事件。
- `JobService`：提交、查询视图、取消。queued 作业直接取消为 terminal；running 作业写 `cancel_requested` 和事件，等待未来 worker 强制执行。
- `ArtifactStore`：按 SHA-256 内容寻址写入 `artifacts/sha256/<前2位>/<完整哈希>`，原子替换、去重、大小/哈希校验；可把 `ArtifactRef` 附到作业。
- 作业目录 `<stateDir>/jobs/<job_id>/request.json` 与工件清单已经可用。

### 首批 MCP 工具

| 工具（DSH 中） | 行为 |
|---|---|
| `mcp__cfturbo__env_preflight` | 返回服务版本、Python/mcp、状态目录、应用路径是否存在及大小、各检查项、能力标志 |
| `mcp__cfturbo__job_get` | 返回作业记录（隐藏内部 payload）、最近事件、工件引用、`terminal`、`next_poll_ms`；未知 ID 为可见工具错误 `JOB_NOT_FOUND` |
| `mcp__cfturbo__job_cancel` | queued 立即取消；running 设置取消请求；返回更新后的作业视图 |

`env_preflight` 当前返回 `overall: degraded`，因为自动化适配器尚未实现；其 `capabilities` 明确为：

```text
mcp.core=true, job_store=true, artifact_store=true,
cfturbo.batch=false, simerics.gui_mesh=false, simerics.run=false,
baseline=false, optimization=false
```

同时实测找到：CFturbo 72,420,792 字节、SimericsMP+ 61,872,640 字节、SimericsMP 55,659,008 字节。

### DSH 插件

- 包 `@local/cfturbo-mcp-connection@0.1.0`，位置 `dsh-plugin/`，参考 `pumpvalve-kb/plugin` 的 Host + Client 结构。
- `entry.js`：纯函数把 Config 变成 stdio 登记；固定 server name `cfturbo`。
- `index.js`：`inject=['mcpManager']`，调用 `ctx.mcpManager.register('cfturbo', entry)`；volatile 配置变化时先释放旧登记再重登记；空解释器不登记。
- `client.js`：注册 `plugins.row.config` 的 `@local/cfturbo-mcp-connection#cfturbo-mcp` 页，编辑 Python、源码目录、状态目录、应用路径、线程、超时、日志级别；无令牌。
- `package.json`、`cordis.patch.yml`、双语 locale、原创 SVG 图标、README、插件详情文档。
- 使用 `plugin_manager.install_bundle` 安装到当前 desktop profile：返回 `application: applied`、`enabled: true`、无警告。
- `cordis_inspect Config` 显示该行 schema 状态，10 个字段全部投影为 volatile；Client `Slots.listSubTree` 显示此配置页 key 的 occupant `active: true`。

## 实测验收

1. **Python 单测 + 真实 stdio 握手：10 passed**。
   - 配置/单位边界、作业状态迁移/事件、取消、无此作业错误、SQLite 重开持久化；
   - 工件内容寻址、去重、文件摄取、作业关联；
   - 预检正常/缺应用分支；
   - 启动真实 `python -m cfturbo_mcp serve --stdio` 子进程：initialize、tools/list 精确为 3 个工具、调用 env_preflight、未知 job_get 返回工具错误；stdout 仅 JSON-RPC。
2. **Node 插件测试：7 passed**。固定命名空间、stdio 登记参数、volatile getter、路径归一、空解释器禁用、超时边界、配置变化 dispose→register、effect 清理、客户端无凭据。
3. **实时 DSH 端到端**：
   - 安装后新工具自动出现在当前会话：`mcp__cfturbo__env_preflight`、`job_get`、`job_cancel`；
   - 通过真实 DSH MCP 通道调用 `env_preflight`，返回上述真实路径与能力；
   - 从共享 SQLite 创建作业 `job_ba00ed40ecfef1ee`，经真实 DSH 工具 `job_get` 读到 queued；
   - 经真实 DSH 工具 `job_cancel` 取消，再 `job_get` 读到 terminal cancelled 及两条事件。

## 本阶段没有实现

- CFturbo 适配器、terminal broker/worker、`.cft-batch` 生成/解析、导出：尚未实现，能力标志为 false。
- Simerics `.spro` 检查、GUI 建网格驱动、后台 runner、结果/收敛解析：尚未实现，能力标志为 false。
- 真实 detached worker 执行器：尚未实现。目前 JobService 只提供持久化/查询/取消契约；后续有真实异步工具时才提交并由 worker 执行。当前没有对外提交任意作业的 MCP 工具。
- 性能曲线、NPSH、优化：后续。
- 插件 `.tgz` 发布打包和实际页面视觉验收：本阶段用本地目录安装完成功能验收；配置 schema 与 Client slot 已确认 active，未把“slot active”当作人工视觉检查。

## 下一步

先实现 CFturbo 侧最小真实纵向切片：

1. 基于持久化作业契约做真实 worker（先只跑白名单 CFturbo 操作）。
2. 交互式 Windows Terminal worker + broker 心跳/请求/回收。
3. `cft_parameters`/`cft_apply_updates`/`cft_export_simerics`：用已保留的 CP nq31、CP nq37 golden 做回归。
4. 完成后把 `capabilities.cfturbo.batch` 从 false 改为实测 true，并扩展工具列表；DSH 插件本身无需硬编码这些工具名。
