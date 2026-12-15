# CFturbo MCP + DSH 插件代码结构设计

状态：设计稿 v0.1（尚未开始写业务代码）

## 1. 目标与边界

本项目交付两个相互独立、通过 MCP 协议连接的部件：

1. **`cfturbo-mcp` Python MCP Server**：真正操作 CFturbo、SimericsMP 和管理设计/计算结果的应用。
2. **`@local/cfturbo-mcp-connection` DSH 插件**：只负责把本机 MCP Server 连接到 DSH、提供配置界面和稳定工具命名，不在 JavaScript 里重写 CFD 业务。

第一版围绕已验证的闭环：

**CFturbo 设计参数更新 → 导出 `.spro` + STL → Simerics GUI 首次建网格并保存 `.sgrd` → SimericsMP+ 后台求解 → 解析 `.out` / 积分量表 / `.sres` → 收敛与性能判断 → 后续优化。**

不把已经验证的限制藏在代码里：

- CFturbo 批处理经交互式 Windows Terminal 执行；SimericsMP 直接后台执行。
- 新导出的项目不能直接后台 `-run` 做生产计算，必须先完成 GUI 首次建网格并保存。
- 进程退出码不可靠，完成/成功必须由产物、日志和数值规则判定。
- 长任务（收敛基线约 17 分钟）不能占住一次 MCP 工具调用。

## 2. 运行时组成

```text
Windows 交互桌面
│
├─ DSH Desktop
│  ├─ DSH mcpManager
│  │    └─ stdio ── Python MCP Server（每个 DSH 实例一个）
│  └─ DSH 插件 cfturbo-mcp-connection
│       ├─ Host index.js：登记/撤销 MCP Server，传递启动配置
│       └─ Client client.js：插件配置表单
│
├─ MCP Server（Python）
│  ├─ MCP 工具层：校验输入、返回 job_id/结果
│  ├─ Application：用例与作业编排
│  ├─ Domain：模型、单位、收敛/结果判据
│  ├─ JobManager + SQLite + 工件库
│  ├─ CFturbo 适配器 ── 文件邮箱 ── Windows Terminal Worker ── CFturbo.exe
│  └─ Simerics 适配器 ── 后台进程 ── SimericsMP+.exe
│                       └─ GUI 建网格/保存驱动（首次新几何）
│
├─ Windows Terminal（可见、交互式；CFturbo 执行和许可证上下文）
│  └─ scripts/terminal_worker.ps1（顶层 PowerShell 进程）
│
└─ SimericsMP+.exe / CFturbo.exe
```

### 为什么不是全部 stdio 内同步执行

- DSH 通过 stdio 启动 MCP Server；工具调用有超时，默认只有 60 秒。
- CFturbo 需要交互式终端；它不属于 MCP Server 的普通子进程。
- 收敛计算可能跑十几分钟，MCP Server 或 DSH 重连不应把计算一起结束。

因此：**MCP 请求只负责提交/查询作业；长任务由独立 worker 进程执行；状态落 SQLite；求解器保持后台运行。**

## 3. 代码目录

```text
cfturbo-mcp/
├─ pyproject.toml
├─ uv.lock
├─ README.md
├─ src/
│  └─ cfturbo_mcp/
│     ├─ __init__.py
│     ├─ __main__.py              # python -m cfturbo_mcp serve / worker / preflight
│     ├─ config.py                # ServerConfig、路径、默认值、校验
│     ├─ composition.py           # 组装 adapter → service → MCP，唯一的 wiring 处
│     ├─ logging.py               # 日志只写 stderr/文件；stdio 模式绝不污染 stdout
│     │
│     ├─ domain/                  # 纯数据与规则，不导入 Windows、MCP、XML 库
│     │  ├─ models.py             # Design、Candidate、ExportBundle、SimCase、RunSpec、RunResult
│     │  ├─ jobs.py               # JobRecord、JobState、JobStage、取消/重试语义
│     │  ├─ artifacts.py          # ArtifactRef：role、路径、大小、SHA-256、media type
│     │  ├─ parameters.py         # 语义参数描述：id、单位、范围、读/写、约束
│     │  ├─ units.py              # 界面单位 ↔ CFturbo 内部单位
│     │  ├─ metrics.py            # 泵性能指标定义与有效性
│     │  ├─ convergence.py        # 残差趋势、末段稳定性、守恒检查
│     │  └─ errors.py             # 分类错误：配置/参数/环境/许可/产物/求解/未收敛
│     │
│     ├─ ports/                   # 由 application 使用、由 adapters 实现的接口
│     │  ├─ cfturbo.py            # CftProjectPort、CftBatchPort、CftExportPort
│     │  ├─ simerics.py           # MeshBuilderPort、SolverPort、SolverResultPort
│     │  ├─ desktop.py            # TerminalPort、GuiDriverPort、ProcessPort
│     │  └─ storage.py            # JobStore、ArtifactStore、DesignRepository
│     │
│     ├─ application/
│     │  ├─ preflight.py          # env_preflight：文件/版本/许可上下文/可写性
│     │  ├─ designs.py            # inspect、fork、参数目录
│     │  ├─ cfturbo_design.py     # 创建种子、批处理更新、导出配置
│     │  ├─ simerics_case.py      # 算例准备、工况/求解设置、网格、提交求解
│     │  ├─ results.py            # 解析后的性能/残差/收敛摘要
│     │  ├─ experiments.py        # 收敛基线、性能曲线、NPSH 扫掠
│     │  └─ optimization.py       # 变量/约束、候选生成、评价、排序
│     │
│     ├─ mcp_server/
│     │  ├─ server.py             # 创建 MCPServer，注册工具模块与说明
│     │  ├─ responses.py          # 统一的结果封装、错误转换、输出裁剪
│     │  └─ tools/
│     │     ├─ system.py          # env_preflight、job_get、job_cancel
│     │     ├─ designs.py         # design_inspect、candidate_fork、cft_parameters
│     │     ├─ cfturbo.py         # pump_create、cft_apply_updates、cft_set_simerics_export、cft_export_simerics、cft_screen_performance
│     │     ├─ simerics.py        # sim_prepare_case、sim_inspect_case、sim_set_operating_point、sim_set_solver、sim_mesh、sim_run、sim_get_results、sim_analyze
│     │     └─ experiments.py     # pump_curve_run、pump_npsh_run、optimization_define、optimization_run、optimization_report
│     │
│     ├─ adapters/
│     │  ├─ cfturbo/
│     │  │  ├─ project_xml.py     # 只读解析/复制 .cft；白名单元数据修改
│     │  │  ├─ batch.py           # 生成 .cft-batch、解析 .cft-res、日志判定
│     │  │  ├─ export.py          # 调用 -export Simerics，清点 .spro/.sdsp/STL
│     │  │  ├─ templates.py       # 与 CFturbo 版本匹配的参数契约和已知字段
│     │  │  └─ gui.py             # 新建向导等仅 GUI 可做的动作（隔离在此）
│     │  ├─ simerics/
│     │  │  ├─ project_xml.py     # 白名单解析/修改 .spro，绝不碰 .sres/.sgrd 内容
│     │  │  ├─ mesh_gui.py        # 首轮 GUI 建网格、保存、校验 .sgrd/include
│     │  │  ├─ runner.py          # 后台启动 MP+，环境、PID、超时、取消
│     │  │  ├─ results.py         # .out 残差、积分量表 TSV → 类型化数据
│     │  │  └─ diagnostics.py     # FATAL/ERROR/WARNING、停止原因、产物完整性
│     │  ├─ windows/
│     │  │  ├─ terminal_broker.py # MCP 侧：发现/投递/收回交互终端 worker
│     │  │  ├─ processes.py       # 进程树、取消、PID+启动时间识别、环境
│     │  │  ├─ gui_driver.py      # 窗口查找、等待、按键等最小桌面自动化
│     │  │  └─ paths.py           # Windows 路径、长路径、保留名、可执行文件定位
│     │  └─ storage/
│     │     ├─ sqlite.py          # schema/migrations，WAL、busy_timeout、事务
│     │     ├─ jobs.py            # jobs/events 持久化，租约与恢复
│     │     ├─ artifacts.py       # 原子写、哈希、清单、内容寻址
│     │     └─ workspaces.py      # 设计/导出/网格/运行目录布局与锁
│     │
│     ├─ jobs/
│     │  ├─ service.py            # submit/get/cancel，状态机与对外视图
│     │  ├─ executor.py           # 每个作业独立 detached worker 进程
│     │  └─ runner.py             # `python -m cfturbo_mcp worker <job_id>` 的实际入口
│     │
│     └─ version.py
│
├─ dsh-plugin/                    # 独立的 Node ESM 插件包，结构参考 pumpvalve-kb/plugin
│  ├─ package.json                # @local/cfturbo-mcp-connection
│  ├─ cordis.patch.yml            # 插入 Host 插件行，默认本地启动配置
│  ├─ index.js                    # Host：把 stdio MCP Server 登记给 ctx.mcpManager
│  ├─ client.js                   # Client：plugins.row.config 配置表单
│  ├─ locale/zh.json
│  ├─ locale/en.json
│  ├─ icon.svg
│  ├─ docs/DETAIL.md
│  └─ README.md
│
├─ tests/
│  ├─ unit/                       # 纯 Python：单位、残差解析、收敛判断、状态机
│  ├─ contract/                   # 版本化 golden：cft-batch、spro、out、integrals
│  ├─ integration/                # Windows 实机测试，默认跳过；显式开启
│  ├─ fixtures/
│  └─ plugin/                     # Node 内置测试：配置→登记条目、清单/打包
├─ scripts/
│  ├─ bootstrap-dev.ps1
│  ├─ terminal_worker.ps1         # 在 Windows Terminal 顶层 PowerShell 内运行的 worker
│  └─ pack-dsh-plugin.py          # 构建可安装 .tgz，并验证文件清单
├─ docs/
│  ├─ architecture.md             # 本文
│  ├─ feasibility-validation.md
│  └─ convergence-baseline.md
└─ validation/evidence/           # 已保留的实测日志、指标、哈希
```

## 4. 依赖方向和职责

```text
mcp_server/tools ──▶ application ──▶ ports ◀── adapters（真实 IO）
                         │
                         ▼
                       domain

composition.py 是唯一知道所有具体类的地方。
```

- **MCP 工具函数必须很薄**：输入已经由 schema 校验；只调用一个应用服务并把结果转成 MCP 结构。工具层不拼 XML、不启动进程、不读日志。
- **application 不依赖 MCP SDK、lxml、psutil、Windows API**，因此可直接单元测试。
- **domain 只处理纯规则**：例如 `162.775 m` 来自结构化 `userdef.H`，停止判断来自残差历史和守恒量，而不是在工具函数里散落字符串比较。
- **adapter 不决定业务流程**，只把一个能力做可靠：例如 `SimericsRunner` 负责执行和回收进程，是否“成功”由结果/收敛模块判定。
- 一个 adapter 文件只做一种格式或一种资源；不要把 `.cft`、`.spro`、TSV 和进程控制写进同一个模块。

## 5. 核心数据对象

| 对象 | 主要字段 | 用途 |
|---|---|---|
| `Design` | id、parent_id、cft 工件、输入/实际生效参数、阶段 | 单个 CFD 候选设计 |
| `CftParameter` | semantic_id、group、unit、constraint、writable、raw_path | 对 Agent 暴露的语义参数 |
| `ExportBundle` | id、design_id、spro、sdsp、STL 清单、版本/哈希 | 不可变 CFturbo 导出包 |
| `SimCase` | id、bundle_id、spro 工件、网格工件/哈希、物理/工况设置 | 可运行算例 |
| `RunSpec` | case_id、iterations、threads、restart_from、tags | 一次求解请求 |
| `RunResult` | job_id、日志/结果工件、最终指标、残差、收敛报告、诊断 | 一次求解产物 |
| `ConvergenceReport` | stopped_early、iterations、last_window_std、residual_trend、mass_imbalance、verdict | 工程可用性结论 |
| `JobRecord` | id、operation、resource、state、stage、pid、目录、error、timestamps | 长任务可查询、可恢复 |
| `ArtifactRef` | role、path、sha256、bytes、media_type | 所有输入输出的可追溯引用 |

不直接用字典在层间传递。对外 Pydantic 模型与内部 domain dataclass 可以分开，但字段语义共用一种命名。

## 6. 工具与模块映射

沿用已分析的 24 个公开工具粒度，命名空间由 DSH 固定成为 `mcp__cfturbo__<tool>`。

| 模块 | 工具 | 同步/异步 | 主要实现 |
|---|---|---|---|
| `tools/system.py` | `env_preflight`、`job_get`、`job_cancel` | 快/查询/快 | 预检、作业服务 |
| `tools/designs.py` | `design_inspect`、`candidate_fork`、`cft_parameters` | 快 | CFturbo XML、文件复制、参数契约 |
| `tools/cfturbo.py` | `pump_create`、`cft_apply_updates`、`cft_set_simerics_export`、`cft_export_simerics`、`cft_screen_performance` | 提交 job | 终端 broker、CFturbo 适配器 |
| `tools/simerics.py` | `sim_prepare_case`、`sim_inspect_case`、`sim_set_operating_point`、`sim_set_solver`、`sim_mesh`、`sim_run`、`sim_get_results`、`sim_analyze` | 修改快；mesh/run 提交 job | `.spro` 白名单、GUI 网格、后台求解、解析 |
| `tools/experiments.py` | `pump_curve_run`、`pump_npsh_run`、`optimization_define`、`optimization_run`、`optimization_report` | 定义/查询快；运行提交 job | 组合多个 sim run 的 experiment service |

首批实现不要一次做 24 个。按纵向切片：

1. `env_preflight`、`design_inspect`、`job_get`；
2. `cft_apply_updates`、`cft_export_simerics`；
3. `sim_mesh`、`sim_run`、`sim_get_results`（用 CP nq31 收敛基线回归）；
4. 再补 `sim_prepare_case` 等拆分工具、曲线/NPSH、优化。

### 异步工具约定

长操作立即返回：

```json
{
  "job_id": "job_01...",
  "state": "queued",
  "operation": "sim_run",
  "resource": "simerics",
  "status_tool": "job_get"
}
```

`job_get` 返回阶段、已用时间、有限长度的日志/错误摘要、可用时的进度与 `next_poll_ms`。完整日志/大表留在文件，按 `ArtifactRef` 读取。工具返回值不使用无限累积的日志文本。

成功条件不是 `exit_code == 0`：

- CFturbo：日志成功标记 + `.cft-res` 状态/实际值 + 期望文件存在。
- Simerics 网格：`.sgrd` 存在 + `.spro` 已为 `include` 形式 + 无 MGI/turbopost 诊断。
- 求解：正常结束标记 + 目标迭代/提前收敛 + 无 stderr 诊断 + `.sres`/积分量表有效；工程收敛另见 `ConvergenceReport`。

## 7. 作业、持久化与恢复

### 状态机

`queued → running → succeeded | failed | cancelled`，另有 `interrupted` 用于 worker 消失后的启动恢复。

作业内部有阶段，不把阶段硬塞进 state：

- CFturbo update：`render_batch → dispatch_terminal → parse_result → verify`。
- Simerics mesh：`validate_export → launch_gui → wait_built → save → verify_sgrd`。
- Simerics run：`validate_case → launch_solver → solve → parse_outputs → evaluate_convergence`。

每次状态迁移写 SQLite `job_events`。工具只读投影，不参与状态机。

### 进程拓扑

- MCP Tool 调用 `JobService.submit(operation, payload)`，只写队列并启动 detached `cfturbo_mcp worker <job_id>`，随后立刻返回。
- worker 是真正执行者，更新 SQLite；MCP Server 重启后仍可从数据库看到运行中作业并读取日志。
- 每个 Simerics 求解记录实际 solver PID、启动时间和命令行；取消时只杀属于该作业的进程树。
- CFturbo 作业不在 worker 里直接启动 exe，而是向交互式 Terminal Worker 提交有 ID 的命令；worker 等待 receipt 并解析结果。
- 资源锁：CFturbo 全局串行（单实例 + 单终端）；Simerics 默认一作业并行度可配，避免多个大网格同时占满内存。锁带所有者/作业 ID/过期时间。

### 磁盘布局

```text
<stateDir>/
├─ mcp.sqlite3
├─ runtime/
│  ├─ terminal.json              # worker endpoint、pid、协议版本、心跳
│  └─ locks/
├─ jobs/<job_id>/
│  ├─ request.json
│  ├─ events.ndjson
│  ├─ stdout.log / stderr.log
│  └─ result.json
├─ designs/<design_id>/
│  ├─ source.cft
│  ├─ manifest.json
│  └─ candidates/<candidate_id>/...
├─ exports/<export_id>/{source.spro,source.sdsp,*.stl,manifest.json}
├─ cases/<case_id>/
│  ├─ case.spro
│  ├─ mesh.sgrd
│  └─ mesh-manifest.json         # 网格与导出的哈希绑定
└─ runs/<run_id>/{case.spro,mesh.sgrd,results...}
```

所有新产物先写临时名再原子重命名，记录 SHA-256。候选设计/导出/运行不原地覆盖；续算产生新的 run 目录并引用父 run。

## 8. 两个最关键的适配器

### 8.1 CFturbo / Windows Terminal

`terminal_worker.ps1` 由用户在需要时手动打开 Windows Terminal 并启动，推荐 `-Once -ExitHost`：只处理一个待办请求，完成后退出 PowerShell 并自动关闭窗口，空闲时不保留终端。**必须由用户手动打开的顶层交互 PowerShell 直接创建 CFturbo 子进程**：实测 MCP/Python 子进程直接启动、Python → 嵌套 pwsh、以及后台程序通过 `wt.exe`/ShellExecute/Explorer 快捷方式新建的可见 Windows Terminal 都触发本机许可证 `Fatal license error (#3/-101): No handle supplied to call`；即使用 `-NoExit -Command` 让自动终端保持交互式也失败。只有用户界面打开的 Windows Terminal 提示符所在 PowerShell 成功。因此不提供“自动弹终端”的虚假能力，而是由 broker 返回可复制的一次性命令并等待用户执行。worker 是 PowerShell 脚本而非 Python 进程，通过 `<state_dir>/runtime/terminal` 的文件邮箱收发请求/回执，不监听端口。worker：

- 只接受白名单命令类型（`cfturbo.batch_update`、`cfturbo.export`），不接受任意 shell 字符串。
- 把每项执行成 `CFturbo.exe -batch ...`，将 stdout/stderr/退出码/结束时间写入作业目录，并用请求 ID 发 receipt。
- broker 串行化 CFturbo 操作、写请求、在无 worker 时等待用户启动一次性 worker（默认按 timeout_s 最多等 120 秒）、处理心跳/超时/版本不匹配。不自动重启或自动弹出终端。`env_preflight` 报告 `terminal_bridge.status: on_demand|ready|busy|stale|missing`，空闲按需时提供 `manual_command`；提交工具结果也带同一条 `terminal_command`。
- MCP/worker 的普通子进程路径永远不直接启动 CFturbo 生产任务；测试或开发也不绕过该契约。

`cfturbo/batch.py` 负责数据，`windows/terminal_broker.py` 只负责把命令送到交互上下文，两者不要混合。

### 8.2 Simerics / GUI 网格与后台求解

验证表明存在两个完全不同的路径，代码也分开：

1. `MeshBuilderPort` → `adapters/simerics/mesh_gui.py`：新导出包第一次使用，打开 GUI，等待自动建网格，保存并验证 `.sgrd`、`include`、无 MGI 日志。可对同一导出哈希缓存成功网格。
2. `SolverPort` → `adapters/simerics/runner.py`：只对已有有效 `.sgrd` 的算例后台 `-run`；默认程序是 `SimericsMP+.exe`。`SimericsMP.exe` 仅保留为显式兼容选项。

`sim_mesh` 与新导出绑定；若候选几何导出哈希变了，旧网格不能复用。`sim_run` 提交前验证这个绑定。结果解析不依赖进程文字 UI，只读 `.out`、stderr、TSV、`.sres` 元数据。

## 9. DSH 插件结构

参考 `pumpvalve-kb/plugin` 的 Host+Client 形态，而不是直接在 YAML 固定一个 `@deepseek-ai/dsh-mcp-client` 条目。已在本机 DSH 查到 `ctx.mcpManager.register(name, entry)` 返回 disposer，stdio 条目支持 `command/args/env/cwd/startupTimeoutMs/toolCallTimeoutMs`。这使地址、解释器、超时成为本插件可编辑的 Config，更新后可重登记重建连接。

### Host `index.js`

- 固定 `SERVER = 'cfturbo'`，因此工具名始终是 `mcp__cfturbo__*`。
- `inject = ['mcpManager']`。
- 从 Config 生成 stdio 条目并登记；配置变化时先调用旧 disposer，再登记新条目。
- 默认本地传输，不监听端口、不发 token、无远程认证；安全边界是本机 Windows 用户。
- 若 Python 路径/服务目录未配置，不登记并给出明确日志；不影响 DSH 启动。
- 插件卸载/禁用时撤销登记并等待 mcp-manager 关闭子进程。

登记的条目形状：

```js
ctx.mcpManager.register('cfturbo', {
  transport: 'stdio',
  command: config.pythonExe,
  args: ['-m', 'cfturbo_mcp', 'serve', '--stdio', ...renderServerArgs(config)],
  cwd: config.workspaceDir,
  env: config.serverRoot ? { PYTHONPATH: config.serverRoot } : {},
  startupTimeoutMs: config.startupTimeoutMs,
  toolCallTimeoutMs: config.toolCallTimeoutMs,
})
```

`renderServerArgs` 只生成白名单参数（stateDir、CFturbo/Simerics 路径、线程数、日志级别），不拼 shell 字符串。Python 包正常安装后 `serverRoot` 留空；仓库开发期指向 `src/`。

### Client `client.js`

- 通过 `ctx.slots.inject('plugins.row.config', ...)` 注册现有插件配置页原生表单（与 pumpvalve 一致）。
- 字典放 `locale/zh.json`、`locale/en.json`；`icon.svg`、`docs/DETAIL.md` 提供插件管理器展示。
- v1 字段：Python 解释器路径、MCP 工作目录/`stateDir`、服务源码目录（开发期可空）、CFturbo 路径、SimericsMP+ 路径、线程数、启动超时、工具调用超时、日志级别。路径均可由预检给出诊断，不把本机用户名写死进包。
- 不需要访问令牌表单；CFturbo 许可问题通过交互终端解决，不在插件里存许可证。凭据仅当后续引入远程/令牌传输时再走 `ctx.remote.credentials`。
- UI 尽量只做配置，不嵌入工作流仪表盘。任务进度通过 `job_get` 和日志文件返回；避免把 DSH Client 变成另一个任务数据库。

### 打包

- 与 pumpvalve 一样打成可安装 `.tgz`；DSH 通过插件管理安装并保留包文件。开发时可用本地目录，但发布验收使用 `.tgz`。
- `scripts/pack-dsh-plugin.py` 校验 `package.json.files`、locale、icon、detail 文档及必需 JS 文件。
- Python 侧独立 `uv build` wheel；两者版本独立，MCP 协议是边界。`env_preflight` 返回两者版本用于兼容性诊断。

## 10. 配置的唯一来源

- Python 服务本身可用 `python -m cfturbo_mcp serve --stdio --state-dir ... --cfturbo-exe ... --simerics-plus-exe ...` 独立运行和测试。
- DSH 插件只是把这些同样的参数从配置表单传给 stdio 子进程。
- MCP Server 不从 DSH 的 profile/YAML 中读配置；DSH 插件不读写 MCP 的 SQLite。二者只通过协议和显式启动参数交互。
- 应用默认安装路径可作为 `config.py` 的候选发现，但最终解析结果在 `env_preflight` 中可见，用户覆盖优先。

## 11. 测试组织与验收

| 层 | 例子 | 是否需要 Windows 实机 |
|---|---|---|
| unit | 单位换算；`.cft-res` 实际值提取；残差正则；末段稳定性；状态迁移 | 否 |
| contract | 用 `validation/evidence` 的真实日志/TSV/SPRO 固化解析输出 | 否 |
| plugin | Node fake ctx：配置空→不登记，配置变化→dispose 后重登记，命名空间固定 | 否 |
| integration fast | 后台启动一个短迭代 Simerics；CFturbo 批处理通过终端 | 是，显式开关 |
| integration slow | GUI 建网格；收敛基线；性能曲线；优化 | 是，默认不随单测运行 |

必须成为回归测试的已验证事实：

- CFturbo 普通子进程失败、交互终端成功；接口实现必须走 terminal broker。
- `.cft-res` 的实际文件名来自输入 basename；`State=success`、实际 Q。
- 新导出 SPRO 直接 `-run` 会 MGI；经 GUI 建好的 `.spro+.sgrd` 单独复制后 stderr 为空。
- Simerics 退出码/空值不能决定成功，必须检查 stderr、`.out` 结束与产物。
- CP nq31 基线最终：672 次迭代，`H=162.775`、`Eff_tt=0.870594`、`PC2=265477`；用这些数值做解析/收敛回归基准。

## 12. 第一步实现顺序

1. 搭 Python 包骨架、配置、domain 模型、SQLite/工件库、JobService 和 MCP `env_preflight/job_get`。
2. 做 DSH 插件 Host/Client 最小版，先用一个只回显的 MCP 工具验证 `mcp__cfturbo__*` 在 DSH 中出现，再接入真实服务。
3. 实现 CFturbo terminal worker、批处理更新和导出；用 `CP nq31` 做回放测试。
4. 实现 `.spro` 检查、GUI 网格保存的适配层、后台求解与结果/收敛解析；用已验证的 672 步基线对照。
5. 再围绕稳定接口增加曲线/NPSH、优化和更多 UI 状态；不在第一版提前铺满优化算法。

这份结构把两项交付的主线固定下来：**Python 负责可靠的工程能力，DSH 插件负责发现、配置、命名空间和生命周期，二者只通过 MCP 相接。**
