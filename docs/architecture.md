# CFturbo MCP + DSH 插件代码结构

状态：**当前实现说明**，对应仓库现有代码与 **23 个**已注册 MCP 工具。早期设计中的 24 工具清单、自动 GUI 建网格（`sim_mesh`）和优化工具均未作为当前实现保留；下文凡称为“当前”的能力均以 `src/cfturbo_mcp` 与 `tests/test_mcp_stdio.py` 为准。

## 1. 目标、背景与当前边界

项目交付两个相互独立、通过 MCP 协议连接的部件：

1. **`cfturbo-mcp` Python MCP Server**：操作 CFturbo、SimericsMP，管理不可变设计/工件、持久化作业和计算结果。
2. **`@local/cfturbo-mcp-connection` DSH 插件**：把本机 MCP Server 以 stdio 登记给 DSH，负责插件页连接状态、配置表单、固定工具命名空间与 `ctx.cfturbo` 公共服务，不在 JavaScript 里重写 CFD 业务。

当前可用的工程链路是：

**登记/分叉 Design → CFturbo 参数更新 → 导出 `.spro` + STL → 检查并准备隔离快照 → 用户在 SimericsMP+ GUI 中手工完成首次建网格并保存 → `sim_adopt_gui_mesh` 校验并登记 → 可选工况/求解设置 → SimericsMP+ 后台求解、显式续算或固定网格实验 → 读取原始结果与确定性统计。**是否继续、阈值、参考点和工程结论由模型决定。

由实测确定的约束仍然决定架构：

- **CFturbo 批处理必须在用户手动打开的 Windows Terminal 中由一次性 worker 执行**。Python/MCP 普通子进程或自动创建的终端会被本机 CFturbo 许可证拒绝（`Fatal license error (#3/-101): No handle supplied to call`）。因此不提供“自动弹终端”的能力，只返回可复制的 `terminal_command` 并等待用户执行。
- **Simerics 新导出项目的首次体积网格必须由用户在 GUI 中建立并保存**。新导出的 SPRO 直接后台 `-run` 会走无界面自动建网格路径并出现 MGI 诊断；已有有效 `.sgrd` 的项目才可由 `SimericsMP+.exe -run` 后台求解。
- **工具只执行请求、校验机械事实、返回测量与确定性统计**，不生成收敛、网格质量、稳定性、曲线可用性或工程性能 verdict。历史记录中的旧字段在对外输出时由 `domain/presentation.py` 过滤。
- 长任务（求解、续算、曲线、NPSH 扫描、CFturbo 批处理）不占住一次 MCP 调用，而是提交为持久化作业，由独立 worker 执行。

当前**不在**工具集中的早期设计项包括 `sim_mesh`（自动 GUI 建网格）、`pump_create`、`cft_set_simerics_export`、`cft_screen_performance`、`optimization_*`。自动 GUI 驱动代码 `adapters/simerics/mesh_gui.py` 已删除，旧的 `sim_mesh` 作业也不会由当前 worker 执行。

## 2. 运行时组成

```text
Windows 交互桌面
│
├─ DSH Desktop
│  ├─ DSH mcpManager
│  │    └─ stdio ── python -m cfturbo_mcp serve --stdio ...（每个 DSH 实例一个）
│  └─ DSH 插件 @local/cfturbo-mcp-connection
│       ├─ Host index.js：登记/撤销 MCP Server、连接状态区、ctx.cfturbo
│       └─ Client client.js：plugins.bundle.settings 连接设置
│
├─ MCP Server 进程（Python，stdio）
│  ├─ mcp_server/tools → application 服务（校验输入、返回 job_id/同步结果）
│  ├─ JobService + SQLite（mcp.sqlite3）+ ArtifactStore（content-addressed）
│  ├─ TerminalBroker ── 文件邮箱 ── 用户手动启动的 terminal_worker.ps1 ── CFturbo.exe
│  └─ JobLauncher ── 每个异步作业一个 detached Python worker
│
├─ 一次性 PowerShell Worker（仅用户为 CFturbo 作业手动启动）
│  └─ scripts/terminal_worker.ps1（安装包内映射为 cfturbo_mcp/resources/terminal_worker.ps1）
│
├─ detached Python worker：python -m cfturbo_mcp worker <job_id> ...
│  ├─ 更新 SQLite 作业状态、心跳租约、验证工件
│  ├─ CFturbo 作业：经 TerminalBroker 投递白名单请求并等待回执
│  └─ Simerics 作业：持有文件锁，后台运行 SimericsMP+.exe -run
│
└─ CFturbo.exe / SimericsMP+.exe（Simerics 首次 GUI 建网格由用户手工操作）
```

为什么不是全部在 stdio 调用内同步执行：

- DSH 通过 stdio 启动 MCP Server。一次工具调用有超时预算（插件默认 60 秒），不能等十几分钟的求解。
- CFturbo 需要交互终端上下文，不属于 MCP Server 的普通子进程。
- MCP Server 或 DSH 重连不应结束已提交的计算；作业、事件、工件和结果都在 `<stateDir>` 持久化，重启后可查询。

因此：**MCP 工具只做校验、提交或查询；长时间执行由 detached worker 完成；状态落 SQLite；求解器在后台运行。**

## 3. 当前代码目录

```text
cfturbo-mcp/
├─ pyproject.toml
├─ uv.lock
├─ README.md
├─ src/
│  └─ cfturbo_mcp/
│     ├─ __init__.py
│     ├─ __main__.py              # serve / preflight / worker / version 命令行
│     ├─ config.py                # ServerConfig、默认路径、环境变量回退、保留期
│     ├─ composition.py           # 组装 store/adapter/service 的唯一 wiring；build_runtime
│     ├─ logging.py               # 日志写 stderr/文件，stdio 模式不污染 stdout
│     ├─ version.py
│     │
│     ├─ domain/                  # 纯数据与错误模型
│     │  ├─ artifacts.py          # ArtifactRef
│     │  ├─ designs.py            # DesignRecord、DesignLinkRecord
│     │  ├─ jobs.py               # JobRecord、JobEvent、JobState
│     │  ├─ parameters.py         # 带单位的 CFturbo 参数规格
│     │  ├─ errors.py             # 配置/作业/参数/来源/产物/Simerics 等错误分类
│     │  ├─ limits.py             # MCP 与服务共用的迭代上限常量
│     │  ├─ simerics.py           # SproInfo、MeshBindingStatus、RunAssessment 类型契约
│     │  └─ presentation.py       # 过滤旧记录中的历史 verdict 字段
│     │
│     ├─ ports/                   # application 使用、adapters 实现的协议
│     │  ├─ cfturbo.py            # CfturboCodecPort
│     │  ├─ desktop.py            # TerminalPort、DesktopCapturePort
│     │  ├─ jobs.py               # JobSubmitterPort、JobRuntimePort
│     │  ├─ simerics.py           # 细分 Simerics 端口族、ResourceLockPort、SweepSimericsPort
│     │  └─ storage.py            # JobStore、ArtifactStorePort、DesignRepository、诊断接口
│     │
│     ├─ application/
│     │  ├─ preflight.py          # env_preflight
│     │  ├─ designs.py            # design_register / design_inspect / candidate_fork
│     │  ├─ cfturbo_design.py     # CFturbo 参数更新、导出、谱系记录
│     │  ├─ simerics.py           # SimericsService 兼容门面，组合下面三个服务并委托
│     │  ├─ simerics_cases.py     # 算例检查/准备、手工网格登记、工况/求解设置
│     │  ├─ simerics_runs.py      # run/continue 提交与执行，共享 solver stage 执行器
│     │  ├─ simerics_results.py   # 已存结果读取、路径式检查、有界历史序列
│     │  ├─ simerics_common.py    # Simerics 用例共用校验/响应辅助
│     │  ├─ sweep.py              # 曲线/NPSH 共用逐点求解、挂载工件与机械校验
│     │  ├─ experiments.py        # pump_curve_run 固定网格多流量实验
│     │  ├─ npsh.py               # pump_npsh_run NPSHa 压力点实验
│     │  └─ desktop_capture.py    # app_list_windows / app_screenshot
│     │
│     ├─ mcp_server/
│     │  ├─ server.py             # 创建 MCPServer、注册七个工具模块、诊断降级服务器
│     │  ├─ responses.py          # 统一提交回执、终端字段和 ToolError 映射
│     │  └─ tools/
│     │     ├─ system.py          # env_preflight、job_get、job_cancel
│     │     ├─ desktop.py         # app_list_windows、app_screenshot
│     │     ├─ designs.py         # design_register、design_inspect、candidate_fork
│     │     ├─ cfturbo.py         # cft_parameters、cft_apply_updates、cft_export_simerics
│     │     ├─ simerics.py        # 10 个 sim_* 工具
│     │     ├─ experiments.py     # pump_curve_run
│     │     └─ npsh.py            # pump_npsh_run
│     │
│     ├─ adapters/
│     │  ├─ cfturbo/
│     │  │  ├─ batch.py           # 生成批处理 XML、解析 .cft-res 与项目值
│     │  │  └─ codec.py           # CfturboCodecPort 的具体实现
│     │  ├─ simerics/
│     │  │  ├─ case.py            # .spro 只读检查、快照/绑定/来源清单辅助
│     │  │  ├─ controls.py        # 工况白名单表达式修改
│     │  │  ├─ solver_controls.py # 求解器设置白名单修改
│     │  │  ├─ platform.py        # SimericsPlatform 具体实现集合
│     │  │  ├─ results.py         # .out/积分表/stderr 解析与确定性统计、序列
│     │  │  └─ runner.py          # 后台 SimericsMP+ 启动、取消、尾段回读
│     │  ├─ windows/
│     │  │  ├─ terminal_broker.py # MCP/worker 侧文件邮箱与一次性终端命令
│     │  │  ├─ processes.py       # 进程启动时间/PID 识别辅助
│     │  │  ├─ resource_lock.py   # 跨进程独占文件锁
│     │  │  └─ screenshot.py      # 只读窗口枚举与 PrintWindow/屏幕区域截图
│     │  └─ storage/
│     │     ├─ jobs.py            # jobs/job_events/job_artifacts 的 SQLite 实现
│     │     ├─ designs.py         # designs/design_links 的 SQLite 实现
│     │     └─ artifacts.py       # <stateDir>/artifacts/sha256 内容寻址存储
│     │
│     └─ jobs/
│        ├─ service.py            # 作业提交/读取/取消与模型可见视图
│        ├─ launcher.py           # JobLauncher：启动 detached worker
│        └─ runner.py             # worker 入口、租约心跳、按 operation 分派
│
├─ scripts/terminal_worker.ps1    # 在用户手动打开的 Windows Terminal 中运行的一次性 worker
├─ dsh-plugin/
│  ├─ package.json / cordis.patch.yml
│  ├─ index.js                    # Host：Config、连接、状态区、ctx.cfturbo
│  ├─ src/
│  │  ├─ constants.js             # 包名、row/server/namespace 与 API 版本
│  │  ├─ connection-config.js     # 纯配置规整、pythonw 选择与 stdio 条目
│  │  ├─ runtime.js               # 插件 .venv/.dsh 状态目录布局与自动初始化
│  │  ├─ connection-account.js    # 官方 connector-account 状态源与重连
│  │  ├─ service.js               # ctx.cfturbo：status/listTools/callTool
│  │  └─ errors.js                # CfturboError
│  ├─ types/index.d.ts            # 自研工具类型与 Context.cfturbo 扩展
│  ├─ client.js                   # Client：plugins.bundle.settings + configForms
│  ├─ locale/zh.json / en.json
│  ├─ icon.svg / LICENSE
│  ├─ docs/DETAIL.md / README.md
│  └─ test/                       # run.mjs 与纯 Node 测试
├─ tests/                         # 扁平 pytest 文件：test_*.py（含 test_mcp_stdio.py）
├─ docs/
│  ├─ architecture.md             # 本文
│  ├─ design-objects.md / design-inspection.md / design-traceability.md
│  ├─ mesh-adoption.md / result-inspection.md / result-series.md / app-screenshots.md
│  ├─ model-boundary.md / assistive-design-plan.md
│  ├─ feasibility-validation.md / convergence-baseline.md
│  ├─ engineering-validation-flow015.md
│  └─ milestone-1.md … milestone-10.md   # 历史阶段记录（其中旧工具名/旧 verdict 仅为历史）
└─ validation/evidence/           # 真实验证保留的日志、指标、哈希与工件
```

## 4. 依赖方向与职责

```text
mcp_server/tools ──▶ application ──▶ ports ◀── adapters（真实 IO）
                         │
                         ▼
                       domain

composition.build_runtime 是唯一组装具体 store/adapter/service 的地方。
```

- **MCP 工具函数很薄**：输入由 MCP schema 校验；工具只调用一个 `Runtime` 服务，或把结果转成 MCP 结构。工具层不拼 XML、不启动进程、不解析日志。
- **application 不导入 MCP SDK、`adapters/`、`jobs/` 或 `composition`**，只依赖 `ports/` 中的协议和 domain 类型；`tests/test_architecture.py` 会阻止依赖方向回退。
- `SimericsPlatformPort` 仅为适配器兼容组合；应用服务分别依赖检查、网格绑定、变换、求解、结果分析等窄协议，曲线/NPSH 只依赖 `SweepSimericsPort`。
- 设计仓储通过 `DesignRepository` 使用，作业读写/状态更新/工件挂载通过 `JobRuntimePort`/`JobService` 使用，应用层不再访问具体 SQLite store。
- **domain 只放纯数据、错误分类与规则辅助**，不依赖 MCP、lxml、psutil 或 Windows API。
- **adapters 实现真实 IO 与格式细节**：`adapters/storage` 用 SQLite/文件系统实现存储端口，`adapters/simerics/platform.py` 汇总 Simerics 文件与求解适配，`adapters/windows/terminal_broker.py` 只负责 CFturbo 交互终端的文件邮箱。
- `composition.Runtime` 汇总 `config`、`job_store`、`design_store`、`artifact_store`、`jobs`、`preflight`、`desktop_capture`、`terminal`、`launcher`、`designs`、`cfturbo`、`simerics`、`experiments`、`npsh`；MCP Server 与 worker 都通过 `build_runtime(config)` 获得同一套依赖。
- `jobs/runner.py` 是 worker 组合边界：接收 `__main__` 已构建的 `Runtime` 并按其服务协议分派作业，不自行构造依赖；`application` 不反向依赖该模块或 `jobs` 包。
- `mcp_server/tools/__init__.py` 只是包标记；注册入口是 `mcp_server/server.py` 的 `create_server`，依次注册 system/desktop/designs/cfturbo/simerics/experiments/npsh 七个模块。

## 5. 核心对象、持久化与 worker

主要 domain 对象：

- `ArtifactRef`：role、相对路径、SHA-256、字节数、media type；文件内容寻址存放在 `<stateDir>/artifacts/sha256/<前两位>/<digest>`。
- `DesignRecord` / `DesignLinkRecord`：不可变 `.cft` 快照、`design_id`、`parent_design_id`、`origin`（register/fork/update）、标签、变更记录及显式关联的导出/手工网格/派生 case/仿真作业链接。
- `JobRecord` / `JobEvent`：持久化作业状态、阶段、进度、错误、结果摘要、worker PID 与启动时间；状态为 `queued → running → succeeded | failed | cancelled`，worker 消失/租约过期时由恢复逻辑标记为 `interrupted`。
- `CftParameterSpec`：语义 id、单位、CFturbo XML 路径、可写/约束规则。`design_inspect` 读取实际保存值；`cft_apply_updates` 成功后区分 requested/realized/adjusted。

磁盘布局（`<stateDir>` 默认见第 9 节）：

```text
<stateDir>/
├─ mcp.sqlite3                    # jobs、job_events、job_artifacts、designs、design_links
├─ artifacts/sha256/<2位>/<digest> # 不可变内容寻址工件
├─ jobs/<job_id>/
│  ├─ request.json
│  ├─ worker.log
│  └─ work/                      # 求解/实验/续算的运行副本和日志
├─ cases/<case_id>/              # sim_prepare_case / sim_adopt_gui_mesh 产生的隔离 case
├─ derived/<derived_id>/         # 工况/求解设置派生的隔离 case
├─ runtime/
│  ├─ terminal/{requests,responses}/
│  └─ locks/{simerics.lock,cfturbo-terminal.lock}
└─ logs/                         # MCP/worker 日志
```

### 作业提交与生命周期

- 异步工具调用 `JobLauncher.submit(operation, resource, payload)`：先落盘 `jobs/<job_id>/request.json` 并在同一创建步骤中提交 SQLite `queued` 作业；文件或数据库任一步失败都会回滚本次目录/行。随后用 `subprocess.Popen` 启动独立 `pythonw -m cfturbo_mcp worker <job_id> --state-dir ...`（Windows 上优先使用当前解释器同目录的 `pythonw.exe`，不存在时回退 `python.exe`；仍使用 `CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS`，cwd 为状态目录，stdout/stderr 写 `worker.log`），启动失败会把作业标为 interrupted。
- `jobs/runner.py` 的实际 operation 分派表为：`cft_apply_updates`、`cft_export_simerics`、`sim_run`、`sim_continue`、`pump_curve_run`、`pump_npsh_run`。其余操作（含旧 `sim_mesh`）不会被执行，作业失败。
- worker 以原子 `claim` 取得租约（30 秒）并定期心跳续租，因此重复 worker 不会重复执行同一作业；每次状态迁移写 `job_events`。
- 取消：`job_cancel` 标记取消请求；worker 在下一次控制检查点终止属于该作业的进程树，最终转为 `cancelled`。job 创建的 design/design_link 先写为 provisional（`active=0`），只有同一 SQLite 事务把作业提交为 `succeeded` 时才整体激活；失败、取消或恢复为 interrupted 时不会暴露这些效果。
- 启动恢复：MCP Server 启动时调用 `recover_stale_jobs()`，把租约丢失/worker 未启动的作业标记为 `interrupted`，并在同一事务隐藏其 provisional 设计效果。Windows 进程身份由创建时间时间戳核对，避免 PID 复用导致误判存活。
- 成功不由进程退出码单独决定：worker 在执行后校验随作业附加的所有 `ArtifactRef` 哈希，再把作业转为 `succeeded`。
- 保留期清理：`cleanup_expired_state` 默认保留终态作业/工作目录 30 天，清理无引用旧工件与过期派生 case；仍被续算子作业、历史链或有效设计关联引用的 job 不会被单独删除。清理在 serve 启动时执行一次，并由守护线程每小时重试；`--retention-days`/`CFTURBO_MCP_RETENTION_DAYS` 与 `--derived-retention-days`/`CFTURBO_MCP_DERIVED_RETENTION_DAYS` 可调，0 表示禁用。

## 6. 当前 MCP 工具映射（23 个）

命名空间由 DSH 固定为 `mcp__cfturbo__<tool>`。集合以 `tests/test_mcp_stdio.py` 的断言与 `mcp_server/server.py` 实际注册为准。

| 模块 | 工具 | 同步/异步 | 主要实现 |
|---|---|---|---|
| `tools/system.py` | `env_preflight`、`job_get`、`job_cancel` | 同步查询 | `application/preflight.py`、`jobs/service.py`、`terminal_broker.health/manual_command` |
| `tools/desktop.py` | `app_list_windows`、`app_screenshot` | 同步只读 | `application/desktop_capture.py`、`adapters/windows/screenshot.py`、工件库 |
| `tools/designs.py` | `design_register`、`design_inspect`、`candidate_fork` | 同步 | `application/designs.py`、`adapters/cfturbo/codec.py`、`adapters/storage/designs.py` |
| `tools/cfturbo.py` | `cft_parameters`、`cft_apply_updates`、`cft_export_simerics` | 参数目录同步；更新/导出提交 job | `application/cfturbo_design.py`、`adapters/cfturbo/batch.py`、`terminal_broker.py` |
| `tools/simerics.py` | `sim_inspect_case`、`sim_prepare_case`、`sim_adopt_gui_mesh`、`sim_set_operating_point`、`sim_set_solver`、`sim_run`、`sim_continue`、`sim_get_results`、`sim_inspect_results`、`sim_analyze` | 检查/准备/登记/派生/设置/查询同步；`sim_run`、`sim_continue` 提交 job | `application/simerics.py` 门面及其 `simerics_cases/runs/results.py`、`adapters/simerics/*`（`case/controls/solver_controls/platform/results/runner`） |
| `tools/experiments.py` | `pump_curve_run` | 提交 job | `application/experiments.py`、Simerics runner/results、工件库 |
| `tools/npsh.py` | `pump_npsh_run` | 提交 job | `application/npsh.py`、Simerics runner/results、工件库 |

合计 3 + 2 + 3 + 3 + 10 + 1 + 1 = **23**。没有 `sim_mesh`，也没有优化、自动策略或自动 GUI 工具。

### 异步工具约定

`cft_apply_updates`、`cft_export_simerics`、`sim_run`、`sim_continue`、`pump_curve_run`、`pump_npsh_run` 立即返回提交回执，例如：

```json
{
  "job_id": "job_01...",
  "state": "queued",
  "operation": "sim_run",
  "resource": "simerics",
  "status_tool": "job_get",
  "next_poll_ms": 1000
}
```

CFturbo 的回执还包含 `terminal_mode: "on_demand"` 与本次要手动执行的 `terminal_command`。之后用 `job_get(job_id)` 取阶段、事件、错误与 `result` 摘要，用 `sim_get_results`/`sim_inspect_results`/`sim_analyze` 取原始结果与统计。完整日志和大表保留为文件/工件引用，不塞进无界响应。

工具输出契约：

- 只返回机械/迭代/来源事实和确定性统计；`mechanical_ok`/`issues` 表示执行或产物自洽，不表示工程性能可用。
- 旧 job 的 `convergence_status`、`engineering_performance_claim`、`quality_flags`、`curve_status`、`npsh_screening` 等历史 verdict 在 `job_get`/结果读取输出中被递归过滤。
- `sim_analyze` 默认只分析单个 job；只有显式 `history_job_ids` 且构成真实父链时才按迭代号合并，缺口/重叠作为机械连续性事实返回。
- `sim_get_results`、`sim_analyze`、`sim_inspect_results` 可请求有界逐迭代切片（`first_n`/`last_n`/`iteration_start`/`iteration_end`/`max_rows`），并附来源文件哈希/诊断。

## 7. CFturbo 与 CFturbo / Windows Terminal 适配器

`adapters/windows/terminal_broker.py` 是文件邮箱桥；`adapters/cfturbo/batch.py` 负责批处理数据，`codec.py` 负责读取/生成项目与结果契约，两者不混合。

- 用户在需要时手动打开 Windows Terminal，运行工具返回的 `terminal_command`/`manual_command`（通常带 `-Once -ExitHost`）：只处理一个请求，随后 worker 退出、窗口关闭；空闲时不保留终端。
- broker 通过 `<stateDir>/runtime/terminal/requests` 与 `responses` 交换带 ID 的请求/回执，使用 `runtime/locks/cfturbo-terminal.lock` 单实例互斥，不监听端口；只接受 `cfturbo.batch_update`、`cfturbo.export` 白名单请求，不接受任意 shell 字符串。
- 提交后，broker 写请求并等待用户启动一次性 worker（CFturbo 更新默认最多等 120 秒，导出默认 240 秒，可由工具 `timeout_s` 调整，范围 5–900 秒）；worker 直接调用 `CFturbo.exe` 并写回执。
- `env_preflight.terminal_bridge.status` 可为 `on_demand|ready|busy|stale|missing`，空闲按需时给出 `manual_command`；提交回执也带同一条命令。
- MCP Server 或普通 worker 不会直接启动 CFturbo 生产任务，也不自动弹出/恢复终端；脚本路径由 `find_project_terminal_script()` 查找（仓库 `scripts/terminal_worker.ps1` 或安装包的 `cfturbo_mcp/resources/terminal_worker.ps1`）。
- 调用 `cft_apply_updates(updates, source_cft=...)` 或 `parent_design_id=...` 都只提交作业；成功结果由 worker 校验 `.cft-res`/项目实际值后写入作业结果，`parent_design_id` 场景同时登记不可变子 Design 与 requested/realized/adjusted 变更记录。
- `cft_export_simerics(source_cft=... | design_id=...)` 固定来源、校验成功日志与生成的 `.spro/.sdsp/STL`，记录导出及与 Design 的 provenance 关联；只按路径且不传 `design_id` 的调用不建立 Design 关联。

## 8. Simerics：手工 GUI 网格与后台求解

当前有两条清晰分离的路径，**不存在自动 GUI 建网格路径**：

1. **手工 GUI 首次建网格（用户执行）与登记（工具只读验证）**：`sim_inspect_case` 识别 fresh export 与 GUI 保存的 include-SPRO，并对 GUI-only 步骤返回静态 `manual_guidance`；`sim_prepare_case` 复制隔离快照，fresh export 带 SPRO、引用的 STL、SDSP 与 `.mesh-source.json` 来源基线；用户在 SimericsMP+ GUI 中打开快照 SPRO，等待首次网格完成并保存；随后 `sim_adopt_gui_mesh(saved_spro=...)` 用基线（保留原 STL）或显式 pristine `reference_spro` 校验来源/几何与唯一现有 SGrd include，复制 SPRO+SGrd 到新的隔离 `cases/<case_id>`，写 `.mesh-manifest.json` 绑定哈希。它不启动、置前、点击、输入或自动保存 GUI，也不判断网格质量。
2. **后台求解（工具提交作业，worker 执行）**：`sim_run` 只接受带有效网格绑定清单的 SPRO（经 `sim_adopt_gui_mesh` 登记，或旧的有效绑定清单），在 `jobs/<job_id>/work` 中固定 SPRO/SGrd 哈希并隔离运行 `SimericsMP+.exe -run`；只设置显式 `iterations` 与可选 `save_result_interval`。`adapters/simerics/runner.py` 负责启动、超时与取消，结果解析只读 `.out`、积分表、stderr、`.sres` 等文件，不依赖 Simerics 界面文字。
3. **隔离派生与续算**：`sim_set_operating_point`（流量/入口总压/转速）与 `sim_set_solver`（速度/压力松弛、数值格式、空化模型）只改白名单表达式并复用同一 SGrd，写到 `derived/<derived_id>`，不改源项目；`sim_continue` 要求已成功的 `sim_run/sim_continue`，复制父 SPRO+SGrd+最终 `.sres` 到新目录，按 `total_iterations` 换算新增阶段迭代数，并校验首行迭代号为父末行 +1。
4. **实验与结果**：`pump_curve_run` 在固定 SGrd 上按给定流量逐点只改 `vflow_out` 各运行一次；`pump_npsh_run` 按给定 NPSHa 令 `pt_in = p_vap + NPSHa*rho*g`（可选固定流量覆盖）各运行一次；二者都异步提交、不自动续算、不评价结果。`sim_get_results` 读持久化结果/工件，`sim_inspect_results` 按路径只读解析已有结果文件，`sim_analyze` 做确定性末段统计和显式历史合并。

Simerics 作业由 `<stateDir>/runtime/locks/simerics.lock` 上的 OS 文件锁串行执行；派生/求解前固定输入哈希并在隔离副本上验证。几何哈希变化后旧网格不能复用。旧自动路径的实现文件已删除，旧 `sim_mesh` 不再注册为工具，也不再被 worker 自动执行。

## 9. DSH 插件结构（当前实现）

插件形态参考同级仓库 `@local/designcenter-mcp`：bundle 只插入本插件一行，插件自己用
`ctx.mcpManager.register('cfturbo', ...)` 持有连接，用官方 `ctx.connectorAccounts` 显示
实时状态，并通过 `ctx.cfturbo` 向自研工具暴露公开调用接口。插件不提供逐工具开关，
也不注册 Agent 工具限制或执行 guard。

### Host `index.js` / `src/*`

- `src/constants.js` 固定 `PLUGIN_NAME='cfturbo-mcp'`、`PACKAGE_NAME`、
  `SERVER_NAME='cfturbo'`、`TOOL_PREFIX='mcp__cfturbo__'` 与 `API_VERSION=1`。
- `src/connection-config.js` 是不依赖 DSH 的纯配置转换：`normalizeConfig` 读取普通值或
  `.get()` volatile ref；`buildRegistration` 生成传给 `ctx.mcpManager.register('cfturbo', ...)`
  的 stdio 条目。Python 与状态目录不再来自配置，而是来自 `src/runtime.js` 的运行时布局。
- `src/runtime.js` 固定插件根目录下的 `.venv` 与 `<DSH_HOME>/dsh-runtimes/cfturbo-mcp`：
  `runtimeLayout()` 推导 `pythonExe`、`stateDir` 并向上定位包含 `pyproject.toml` 的
  `cfturbo-mcp` 项目根；`ensureRuntime()` 在插件首次启用/安装时创建 `.venv` 和状态目录。
  创建 venv 优先使用 DSH `dsh-primary-runtime` 自带 Python；正常 venv 失败时回退
  `--without-pip --system-site-packages`。随后优先调用 `uv pip install -e <项目根>`，找不到
  uv 或失败时回退 pip，最后验证 `import cfturbo_mcp`。`uv` 缓存位于项目根 `.uv-cache` 时
  传给安装命令，避免依赖用户缓存权限。Windows 上工作区可能继承 Low 完整性标签；若
  `.venv` 的 Python 不是 Medium，`ensureRuntime()` 用 `icacls` 将 `.venv` 递归设为
  Medium，确保子进程能写入 `.dsh/dsh-runtimes/cfturbo-mcp`。
- 实际登记条目形状：

```js
{
  transport: 'stdio',
  command: pluginVenvPython,             // Windows 上优先使用 .venv 同目录 pythonw.exe
  args: [
    '-m', 'cfturbo_mcp', 'serve', '--stdio',
    '--state-dir', stateDir,          // <DSH_HOME>/dsh-runtimes/cfturbo-mcp
    '--log-level', logLevel,
    // 仅在非空时追加：'--cfturbo-exe', '--simerics-plus-exe', '--simerics-mp-exe'
  ],
  cwd: stateDir,                       // 与 --state-dir 同一个目录
  env: {
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
  },
  startupTimeoutMs,
  toolCallTimeoutMs,
}
```

- 插件 `.venv` 的 Windows 解释器为 `.venv/Scripts/python.exe`，同目录存在 `pythonw.exe` 时
  `preferBackgroundPython` 自动把登记命令改为 `pythonw.exe`，避免 MCP Server 弹出控制台
  窗口。stdio 仍通过重定向标准流工作；找不到 sibling 时保持原命令。后台 worker 在
  [launcher.py](../src/cfturbo_mcp/jobs/launcher.py) 使用相同规则。
- 状态目录固定为 `<DSH_HOME>/dsh-runtimes/cfturbo-mcp`（未设置 `DSH_HOME` 时
  `~/.dsh/dsh-runtimes/cfturbo-mcp`），由 `ensureRuntime()` 递归创建，并同时作为 `cwd` 与
  `--state-dir`。旧 `.runtime-dsh` 与旧 profile 的 `stateDir` 配置不再被插件读取。
- Host Config schema 直接 `import Schema from '@deepseek-ai/schemastery'` 并声明依赖；
  只有三个应用路径、两个超时与日志级别，全部 `volatile`；`pythonExe`、`serverRoot`、
  `stateDir` 已从 schema 删除。
  两个超时由 schema 严格限制在 1000–600000 / 1000–3600000 ms；`logLevel` 由
  schema 枚举限制为五个大写级别，无效配置在加载时失败而不是静默改写。`normalizeConfig`
  仍保留对空值/非法值的安全回退和夹取，供绕过 schema 的直接调用使用。
- `apply(ctx, config)` 在加载时登记；监听 `loader/volatile-update` 重新规整配置，仅当条目
  快照变化时先撤销旧登记再 `register`。登记失败会尝试恢复上一份成功登记，避免热更新失败
  留下空连接。`apply` 先调用 `ensureRuntime()` 创建/补齐 `.venv` 与状态目录，再把运行时
  布局交给登记逻辑；`applyWithRuntime()` 接受已解析布局供测试注入。插件卸载时撤销登记与
  其 disposer。
- 默认本地 stdio 传输：不监听端口、不发 token、无远程认证；安全边界是本机 Windows 用户。不读写 MCP SQLite。

### 连接状态区与 `ctx.cfturbo`

- `src/connection-account.js` 用 `ctx.mcpManager.list()` 与 `mcp-manager/status` 生成官方
  connector-account 视图，映射 `connected`、`connecting`/`reconnecting`、`closed`、各类
  `failed`、`waiting-credentials` 等状态；`retry` 操作调用
  `ctx.mcpManager.restart('cfturbo')`，不创建第二条连接；未登记时页面显示检查中。
- `src/service.js` 创建冻结的 `ctx.cfturbo`：`status()` 汇总本插件 server 状态；
  `listTools(scope?)` 只返回前缀匹配的 DSH 工具；`callTool(name,args,options)` 校验
  命名空间与 JSON 参数，并通过
  `ctx.tools.execute()` 发起单个 `tool-call`（带可选 `agent`/`signal`，不带 nested log），
  复用 DSH 策略、审批、取消与 guard。错误码包括 `INVALID_ARGUMENT`、`INVALID_RESULT`、
  `UPSTREAM_ERROR`。
- `types/index.d.ts` 给自研工具作者提供类型并从 `@deepseek-ai/cordis` 扩展
  `Context.cfturbo`。

### Client `client.js` 与 locale

- 通过 `ctx.slots.inject('plugins.bundle.settings', ...)` 注册 `cfturbo-mcp-settings`（id、
  order 10），用 `ctx.configForms.get('cfturbo-mcp')` 读取/保存 Host 表单的同一 revision；
  不再注册 `plugins.row.config`。连接状态由 Host 的 connector-account 注册自动渲染在设置区
  上方。`ctx.locale.register` 注册中英文字典（`locale/zh.json`、`locale/en.json` 为插件
  管理器 meta 文案）。
- 页面字段：CFturbo、SimericsMP+、SimericsMP（可选）、启动超时、工具调用超时、日志级别；
  三个路径字段与日志级别整行，两个超时并排。应用路径允许留空并走 Python 侧默认；数值必须
  是范围内整数，日志级别限制为五个大写值（输入小写时保存为大写）。无效值禁用保存，不发
  mutate。页面不提供 Python、源码、状态目录或工具开关字段。
- 保存只写 sparse override：偏离继承值的字段写 `set`，变回继承值时写 `unset`；字段
  「恢复默认」只改草稿，仍需统一保存。页面不提供工具开关区。
- 无凭据表单；不读写 `ctx.remote.credentials`。插件包不包含本机
  开发者绝对路径，`cordis.patch.yml` 的 `config: {}` 为空；应用路径可在设置页修改，Python
  与状态目录由运行时自动管理。

### Python 侧配置对应

Python `ServerConfig.from_values` 支持 `--state-dir`、`--cfturbo-exe`、`--simerics-plus-exe`、`--simerics-mp-exe`、`--log-level`、`--retention-days`、`--derived-retention-days`，对应环境变量 `CFTURBO_MCP_STATE_DIR`、`CFTURBO_MCP_CFTURBO_EXE`、`CFTURBO_MCP_SIMERICS_PLUS_EXE`、`CFTURBO_MCP_SIMERICS_MP_EXE`、`CFTURBO_MCP_RETENTION_DAYS`、`CFTURBO_MCP_DERIVED_RETENTION_DAYS`；应用默认是 `C:\Program Files\CFturbo 2026.2.2\CFturbo.exe`、`C:\Program Files\Simerics\SimericsMP+.exe`、`C:\Program Files\Simerics\SimericsMP.exe`。DSH 插件只是把同样的参数从配置表单传给 stdio 子进程；MCP Server 不读 DSH profile/YAML，二者只通过协议和显式启动参数交互。

## 10. 测试、验证与历史设计取舍

- Python 测试是 `tests/test_*.py` 的扁平 pytest 集合，覆盖配置、参数/批处理、设计与溯源、作业/锁/终端 broker、手工网格登记、求解器设置、曲线、NPSH、结果解析/序列、模型边界与 `test_mcp_stdio.py` 的 23 工具 stdio 契约；`validation/evidence/` 保存真实 CFturbo/Simerics 运行日志与基线，供解析回归与历史审计。
- Node 插件测试位于 `dsh-plugin/test/`（`run.mjs` 顺序导入全部测试，避免 `node --test`
  在受限环境因 `spawn EPERM` 失败）。50 项测试覆盖：配置默认值/规整/pythonw 选择/超时夹取、
  `.venv` 与 `.dsh/dsh-runtimes/cfturbo-mcp` 路径推导、旧配置字段忽略、
  Config schema 的 volatile 与拒绝无效值、包清单/row/server 命名空间、登记与卸载、冲突
  回滚、`ctx.cfturbo` 的状态/列表/调用/错误、connector-account 状态映射/重连，
  以及 Client 的 slot/configForms 注册、字段渲染、校验、稀疏保存、恢复默认、Host 刷新合并、
  摘要视图与无工具开关断言。运行命令：

```powershell
cd dsh-plugin
$env:ELECTRON_RUN_AS_NODE = '1'
& $env:DSH_NODE_EXECUTABLE test/run.mjs
```
- 历史阶段文档（`docs/milestone-*.md`、`docs/engineering-validation-flow015.md`）记录当时的工具集合、自动 GUI 实验或旧 verdict 文案；它们不代表当前契约。当前契约以本文第 6 节、`mcp_server/server.py` 注册结果和 `tests/test_mcp_stdio.py` 的集合断言为准。
- 保留下来的设计背景：CFturbo 许可证要求交互式终端上下文，Simerics 无界面首次建网格存在 MGI 风险，所以选择“人工执行 GUI/终端关键步骤 + 脚本化校验/哈希绑定 + 异步 worker/持久化”的架构；不再尝试维护自动 GUI 点击或自动弹终端。

这份结构把两项交付的主线固定下来：**Python 负责可靠的工程能力、持久化与测量，DSH 插件负责发现、配置、命名空间和生命周期，二者只通过 MCP 相接。**
