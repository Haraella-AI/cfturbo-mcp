# CFturbo 设计控制

这个插件把本机 Python MCP 服务器 `cfturbo-mcp` 登记到 DSH 的 MCP 管理器，传输方式是
**stdio**。插件形态参考 `@local/designcenter-mcp`：bundle 只插入本插件一行，插件自己持有
连接、插件页状态区和 `ctx.cfturbo` 公共接口。当前注册 **23 个** MCP 工具，工具名以
`mcp__cfturbo__*` 出现。插件本身不含 CFD 逻辑，也不访问网络或保存访问令牌。

## 当前可用工具

### 系统与只读观察

- `mcp__cfturbo__env_preflight`：检查 Python/MCP 运行时、SQLite、状态目录，以及 CFturbo、
  SimericsMP+、SimericsMP 路径；能力标志由实际探测推导，缺失应用或不可用终端对应的能力为
  `false`。
- `mcp__cfturbo__app_list_windows`：只读列出当前可见且带标题的 Windows 顶层窗口（窗口 id、
  标题、类名、进程/PID、边界、最小化/前台状态）；不激活、不移动窗口。
- `mcp__cfturbo__app_screenshot`：按 `window_id` 只读截取一个指定的可见窗口，保存不可变
  PNG 工件并返回窗口/尺寸/方法/哈希；`include_image=true` 时同时返回 MCP 图像内容。优先
  `PrintWindow`，不可用时报告可见屏幕回退（可能被遮挡）；最小化/不可见窗口只返回说明，不
  自动恢复、置前、点击或键入。
- `mcp__cfturbo__job_get`：按作业 ID 读取 SQLite 中的状态、阶段、最近事件、工件引用与建议
  轮询间隔。
- `mcp__cfturbo__job_cancel`：取消排队作业；运行中作业在 worker 的下一次控制检查终止外部
  进程并确认后转为 `cancelled`。

### 设计与 CFturbo

- `mcp__cfturbo__design_register`：把已有 `.cft` 原样复制到不可变工件库并登记为根 Design；
  不运行 CFturbo、不改源文件。
- `mcp__cfturbo__design_inspect`：只读查看已登记 Design 或未登记 `.cft`：单位明确的实际
  参数、叶轮几何、CFturbo 模式/只读系数/流体字段、项目组件、基于实际元素与已知模式的
  `batch_inputs` 可用性评估，以及哈希、版本、变更记录、父子谱系和显式关联的导出/手工网格/
  派生 case/仿真作业。
- `mcp__cfturbo__candidate_fork`：从已登记 Design 派生共享同一不可变 `.cft` 字节的子候选；
  不修改参数、不运行 CFturbo。
- `mcp__cfturbo__cft_parameters`：列出带单位的可更新设计点参数。
- `mcp__cfturbo__cft_apply_updates`：提交 CFturbo 设计点批处理更新作业，**立即返回
  `job_id` 与 `terminal_command`**；在手动打开的 Windows Terminal 中运行该命令，随后通过
  `job_get` 获取实际生效值、调整项和 `.cft` 工件。可传 `parent_design_id`（可省略
  `source_cft`）把成功结果登记为不可变子 Design。
- `mcp__cfturbo__cft_export_simerics`：提交 Simerics 导出作业，**立即返回 `job_id` 与
  `terminal_command`**；在手动打开的 Windows Terminal 中运行后，通过 `job_get` 获取结果。
  成功后校验完成日志与 `.spro/.sdsp/STL`；传 `design_id` 时把导出与来源 Design 关联。

### Simerics

- `mcp__cfturbo__sim_inspect_case`：只读检查 `.spro` 是待建网格导出物还是 GUI 保存的网格
  就绪项目；对 GUI-only 的首次建网格返回静态 `manual_guidance`，不创建 GUI 作业。
- `mcp__cfturbo__sim_prepare_case`：生成不可变隔离快照（fresh export 附带
  `.mesh-source.json` 与 STL 基线），返回路径、`mesh_ready`、哈希、STL 数等结构事实；不规定
  下一步。
- `mcp__cfturbo__sim_adopt_gui_mesh`：同步验证并登记用户**手工在 Simerics GUI 建立并保存**
  的网格。首次建网格不自动执行：用户需自行在 SimericsMP+ GUI 打开准备好的 case，等待首次
  体积网格完成并保存。本工具用 `sim_prepare_case` 留下的基线（保留原 STL）或显式 pristine
  `reference_spro` 校验来源和几何，复制 SPRO+SGrd 到新的隔离 case，写
  `.mesh-manifest.json` 供 `sim_run` 使用；不启动、置前、点击或自动保存 GUI，也不判断网格
  工程质量。
- `mcp__cfturbo__sim_set_operating_point`：在已绑定的网格副本上白名单修改流量/入口总压/
  转速并复用同一 SGrd，不改源项目。
- `mcp__cfturbo__sim_set_solver`：在相同网格的隔离副本上白名单设置速度/压力松弛、数值格式
  与空化模型，并回读校验写入后的设置。
- `mcp__cfturbo__sim_run`：提交异步 SimericsMP+ 后台求解，立即返回 `job_id`；要求网格带有
  有效绑定清单（手工 GUI 网格先经 `sim_adopt_gui_mesh` 登记，旧的已绑定清单继续兼容）。只
  设置显式给出的 `iterations` 与可选 `save_result_interval`；结果通过 `job_get`/
  `sim_get_results` 获取。
- `mcp__cfturbo__sim_continue`：对已成功的 `sim_run`/`sim_continue` 从父最终 `.sres` 继续到
  更大的总迭代号；隔离保存新阶段并验证从父末次迭代 +1 接续，不自动等于数值收敛认证。
- `mcp__cfturbo__sim_get_results`：读取已持久化的网格/求解/续算/实验作业的原始测量与机械
  事实、工件路径；按需支持有界逐迭代切片。读取旧记录时会过滤历史 verdict 字段。
- `mcp__cfturbo__sim_inspect_results`：按绝对路径只读解析已有 Simerics `.out`、自动发现的
  积分表与可用 stderr，不需要作业记录、不运行或修改求解器；返回迭代/完成事实、原始末步
  指标、质量不平衡、残差、诊断和有界逐迭代数据。缺失或损坏的积分表以结构化 `issues` 返回。
- `mcp__cfturbo__sim_analyze`：对成功的 run/continue 作业做确定性末段统计与机械/迭代连续性
  事实；只有显式传 `history_job_ids`（真实的父链，结束于该作业）才按迭代号合并阶段，否则只
  分析当前作业。不输出收敛、稳定、质量或工程授权结论。

### 固定网格实验

- `mcp__cfturbo__pump_curve_run`：在固定 SGrd 上按模型给定流量/迭代各运行一次，异步返回
  `job_id`；结果通过 `job_get`/`sim_get_results` 获取原始逐点指标和统计。不自动续算、不自动
  评价曲线。
- `mcp__cfturbo__pump_npsh_run`：按模型给定 NPSHa 压力点各运行一次，异步返回 `job_id`；
  结果仅给原始指标/统计。不自动续算、不选参考点、不给出 NPSH3 阈值结论。显式给
  `reference_npsha_m`（且属于给定点）时才附带相对该实测参考点的 `head_drop_fraction` 纯
  算术结果。

旧的自动 GUI 网格工具 `sim_mesh` 已从 MCP 工具注册中移除，当前 23 个工具不包含它；首次
GUI 建网格由用户手工完成，再通过 `sim_adopt_gui_mesh` 登记。当前工具**不产生**收敛、网格
质量、曲线可用性或工程性能 verdict；阈值、参考点、是否续算/停止、结果解释与工程结论全部
由模型决定。旧作业/旧报告中的 `convergence_status`、`engineering_performance_claim`、
`curve_status` 等字段只是历史文本，读取旧 job 时会被过滤。

## 连接与配置

Host Config 字段全部是 `volatile`，可在插件页前台直接编辑，也可写在 profile 的
`cordis.patch.yml` 中。保存后通过 `loader/volatile-update` 立即生效：连接字段改变会重建
插件自己的 MCP 注册（卸载旧连接并挂载新连接）。Config schema 只包含应用路径、超时与日志
级别；`pythonExe`、`serverRoot`、`stateDir` 与 `tools` 已移除，profile 中遗留的同名配置会
被忽略。

| 字段 | 默认值 | 说明 |
|---|---|---|
| `cfturboExe` | `CFTURBO_MCP_CFTURBO_EXE` 或 Program Files 候选 | CFturbo 可执行文件 |
| `simericsPlusExe` | `CFTURBO_MCP_SIMERICS_PLUS_EXE` 或 Program Files 候选 | SimericsMP+ 可执行文件 |
| `simericsMpExe` | `CFTURBO_MCP_SIMERICS_MP_EXE` 或 Program Files 候选 | 非 Plus 兼容性探测路径 |
| `startupTimeoutMs` | `30000` | 连接与初始工具发现的超时（1000–600000 ms） |
| `toolCallTimeoutMs` | `60000` | 单次工具调用超时（1000–3600000 ms） |
| `logLevel` | `INFO` | `DEBUG`、`INFO`、`WARNING`、`ERROR` 或 `CRITICAL` |

Config schema 直接 `import Schema from '@deepseek-ai/schemastery'`，依赖在 `package.json`
中声明，不再运行时探测 DSH 安装目录。超时与日志级别的无效值由 schema 直接拒绝，不会被静默
纠正；应用路径允许留空，回退到 Python 侧默认值/环境变量解析。

## 运行时与状态目录

插件不提供 Python 解释器、源码目录或 MCP 状态目录配置，而是固定使用插件自有的运行时：

- Python 解释器：`<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env/Scripts/python.exe`（Windows）或
  `<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env/bin/python`；Windows 上同目录存在 `pythonw.exe`
  时优先使用它，后台 worker 也使用同一解释器。
- 首次启用/安装时，Host 调用 `ensureRuntime()`：用 DSH `dsh-primary-runtime` 自带的 Python
  创建 `env`（`ensurepip` 不可用时回退为 `--without-pip --system-site-packages`），再用
  `uv pip install -e <项目根>`（找不到 uv 时回退 pip）安装 `cfturbo_mcp`，最后验证
  `import cfturbo_mcp`。Windows 上若工作区继承 Low 完整性标签，还会用 `icacls` 把
  `env` 递归提升到 Medium，避免 MCP Python 无法写入 `.dsh` 状态目录。`env` 或依赖
  缺失时，下次启用会补齐。
- MCP 状态目录：`<DSH_HOME>/dsh-runtimes/cfturbo-mcp`；未设置 `DSH_HOME` 时为
  `~/.dsh/dsh-runtimes/cfturbo-mcp`。Host 在加载时递归创建该目录，并同时用作
  `--state-dir` 与 `cwd`。
- 插件需要从仓库的 `dsh-plugin/` 目录安装，以便通过父目录的 `pyproject.toml` 定位
  `cfturbo-mcp` 项目源码。

## 插件页

插件页「设置」标签页前台按顺序显示：

1. **连接状态区**：Host 通过官方 `ctx.connectorAccounts` 注册，显示实时状态、已加载工具数量
   与失败原因，并提供「重新连接」「连接」「重试」。重连只通过
   `ctx.mcpManager.restart('cfturbo')` 重启同一个 managed server，不创建第二条连接。
2. **连接设置**：由 Client 渲染在 `plugins.bundle.settings`，读取
   `ctx.configForms.get('cfturbo-mcp')` 的 Host 表单。路径字段与日志级别各占一整行，两个超时
   字段并排；保存只写偏离继承值的 sparse override，字段被覆盖时显示「已覆盖」「恢复默认」。
   保存按钮与「未保存的修改」状态位于底部粘性操作栏。页面只提供三个应用路径、两个超时与
   日志级别，不提供工具开关区，也不提供 Python/源码/状态目录字段。

设置区使用插件自带的受控控件与 DSH 主题 token，不依赖宿主内部 Client UI 包；外观对齐内置
设置表单（左侧标签与信息图标，右侧覆盖徽标与重置按钮，34px 圆角输入框）。旧的
`plugins.row.config` 配置页已移除。

### 连接状态映射

| MCP 管理器状态 | 展示 | 操作 |
|---|---|---|
| `connected` | 已连接，显示工具数量 | 重新连接 |
| `connecting` / `reconnecting` | 连接中 | 无 |
| `closed`、`failed`（`gave-up` / `reconnect-disabled`） | 未连接 | 连接 |
| `failed`（`load`）、`waiting-authorization` | 不可用，附失败原因 | 按需显示重试 |
| `waiting-credentials` | 不可用，附失败原因 | 无按钮 |
| `failed`（`cleanup` / `unclosed-generation`）、`disabled` | 不可用，需要重启 DSH 或已停用 | 无 |

## 自研工具接口

核心插件激活后，其他插件可声明 `inject: ['cfturbo']`：

```js
const result = await ctx.cfturbo.callTool(
  'env_preflight',
  {},
  { agent: exec.agent, signal: exec.signal },
)
```

- `status()`：连接状态、是否可用与工具数量；
- `listTools(scope?)`：列出当前可见的 `mcp__cfturbo__*` 工具及输入结构；
- `callTool(name, args?, options?)`：通过 `ctx.tools.execute()` 调用，复用 DSH 的策略、审批、
  取消与 guard，而不是再开 MCP 连接。

该调用是独立的程序化 root 调用，不是嵌套工具调用：不会以嵌套 `tool/call`/`tool/result`
写入 Session，结果由外层原生工具返回。完整类型见 `types/index.d.ts`。

## 运行态验证

2026-12-28 在 DSH `0.4.0-rc.1` 上重新安装本插件后：Host Config schema 只投影应用路径、
超时与日志级别，不再包含 `pythonExe`、`serverRoot`、`stateDir` 或 `tools`；
`plugins.bundle.settings` 中 `cfturbo-mcp-settings` 为 active，
`plugins.bundle.config` 中 `@local/cfturbo-mcp-connection` 为 active；插件页显示已连接与
上游 23 个工具，工具列表出现全部 23 个 `mcp__cfturbo__*`，`env_preflight` 返回 ready。
删除运行时 `env` 与状态目录后重新安装，插件自动重建 `env`、安装 `cfturbo_mcp` 并创建
`~/.dsh/dsh-runtimes/cfturbo-mcp`。
已检查浅色主题页面；深色主题未单独截图，仅确认样式使用主题 token。`ctx.cfturbo` 调用链由
单元测试覆盖，未做独立原生工具插件的运行态调用。

## CFturbo 执行前提

默认按需执行，不常驻终端。提交更新或导出后，从工具结果复制 `terminal_command`，在手动打开
的 Windows Terminal 中运行；worker 处理完该作业后自动退出并关闭窗口：

```powershell
& '<repo>\scripts\terminal_worker.ps1' -StateDir '<stateDir>' -Once -ExitHost -CFTurboExe '<CFturbo install>\CFturbo.exe'
```

空闲时 `env_preflight.terminal_bridge.status` 为 `on_demand`，`manual_command` 给出相同
命令。该 PowerShell 进程直接调用 CFturbo；Python 子进程或 MCP 自动启动的 Windows Terminal
都会被许可证拒绝，因此不能全自动打开终端。提交的作业会等待你启动一次性 worker；默认最多等
120 秒。

## 手工 GUI 网格流程

`cft_export_simerics` → `sim_inspect_case` → `sim_prepare_case` → **用户在 SimericsMP+ GUI
中打开快照的 `case_spro`，让首次体积网格完成并手工保存** → `sim_adopt_gui_mesh(saved_spro=...)`
验证并绑定为新的隔离 case → 可选 `sim_set_operating_point` / `sim_set_solver` → `sim_run`
→ `job_get` / `sim_get_results` / `sim_analyze`。

MCP 不会自动打开或操作 Simerics GUI，也不会替用户确认 GUI 内网格是否真正完成；
`sim_adopt_gui_mesh` 只做文件来源、哈希与 include-SGrd 的机械验证。网格质量、是否继续迭代、
是否可用于工程结论由模型或用户判断。
