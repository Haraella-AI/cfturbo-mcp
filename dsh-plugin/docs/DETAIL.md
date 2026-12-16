# CFturbo 设计控制

这个插件把本机 Python MCP 服务器 `cfturbo-mcp` 登记到 DSH 的 MCP 管理器，传输方式是 **stdio**。插件本身不含 CFD 逻辑，也不访问网络或保存访问令牌。当前注册 **23 个** MCP 工具，工具名以 `mcp__cfturbo__*` 出现。

## 当前可用工具

### 系统与只读观察

- `mcp__cfturbo__env_preflight`：检查 Python/MCP 运行时、SQLite、状态目录，以及 CFturbo、SimericsMP+、SimericsMP 路径；能力标志由实际探测推导，缺失应用或不可用终端对应的能力为 `false`。
- `mcp__cfturbo__app_list_windows`：只读列出当前可见且带标题的 Windows 顶层窗口（窗口 id、标题、类名、进程/PID、边界、最小化/前台状态）；不激活、不移动窗口。
- `mcp__cfturbo__app_screenshot`：按 `window_id` 只读截取一个指定的可见窗口，保存不可变 PNG 工件并返回窗口/尺寸/方法/哈希；`include_image=true` 时同时返回 MCP 图像内容。优先 `PrintWindow`，不可用时报告可见屏幕回退（可能被遮挡）；最小化/不可见窗口只返回说明，不自动恢复、置前、点击或键入。
- `mcp__cfturbo__job_get`：按作业 ID 读取 SQLite 中的状态、阶段、最近事件、工件引用与建议轮询间隔。
- `mcp__cfturbo__job_cancel`：取消排队作业；运行中作业在 worker 的下一次控制检查终止外部进程并确认后转为 `cancelled`。

### 设计与 CFturbo

- `mcp__cfturbo__design_register`：把已有 `.cft` 原样复制到不可变工件库并登记为根 Design；不运行 CFturbo、不改源文件。
- `mcp__cfturbo__design_inspect`：只读查看已登记 Design 或未登记 `.cft`：单位明确的实际参数、叶轮几何、CFturbo 模式/只读系数/流体字段、项目组件、基于实际元素与已知模式的 `batch_inputs` 可用性评估，以及哈希、版本、变更记录、父子谱系和显式关联的导出/手工网格/派生 case/仿真作业。
- `mcp__cfturbo__candidate_fork`：从已登记 Design 派生共享同一不可变 `.cft` 字节的子候选；不修改参数、不运行 CFturbo。
- `mcp__cfturbo__cft_parameters`：列出带单位的可更新设计点参数。
- `mcp__cfturbo__cft_apply_updates`：提交 CFturbo 设计点批处理更新作业，**立即返回 `job_id` 与 `terminal_command`**；在手动打开的 Windows Terminal 中运行该命令，随后通过 `job_get` 获取实际生效值、调整项和 `.cft` 工件。可传 `parent_design_id`（可省略 `source_cft`）把成功结果登记为不可变子 Design。
- `mcp__cfturbo__cft_export_simerics`：提交 Simerics 导出作业，**立即返回 `job_id` 与 `terminal_command`**；在手动打开的 Windows Terminal 中运行后，通过 `job_get` 获取结果。成功后校验完成日志与 `.spro/.sdsp/STL`；传 `design_id` 时把导出与来源 Design 关联。

### Simerics

- `mcp__cfturbo__sim_inspect_case`：只读检查 `.spro` 是待建网格导出物还是 GUI 保存的网格就绪项目；对 GUI-only 的首次建网格返回静态 `manual_guidance`，不创建 GUI 作业。
- `mcp__cfturbo__sim_prepare_case`：生成不可变隔离快照（fresh export 附带 `.mesh-source.json` 与 STL 基线），返回路径、`mesh_ready`、哈希、STL 数等结构事实；不规定下一步。
- `mcp__cfturbo__sim_adopt_gui_mesh`：同步验证并登记用户**手工在 Simerics GUI 建立并保存**的网格。首次建网格不自动执行：用户需自行在 SimericsMP+ GUI 打开准备好的 case，等待首次体积网格完成并保存。本工具用 `sim_prepare_case` 留下的基线（保留原 STL）或显式 pristine `reference_spro` 校验来源和几何，复制 SPRO+SGrd 到新的隔离 case，写 `.mesh-manifest.json` 供 `sim_run` 使用；不启动、置前、点击或自动保存 GUI，也不判断网格工程质量。
- `mcp__cfturbo__sim_set_operating_point`：在已绑定的网格副本上白名单修改流量/入口总压/转速并复用同一 SGrd，不改源项目。
- `mcp__cfturbo__sim_set_solver`：在相同网格的隔离副本上白名单设置速度/压力松弛、数值格式与空化模型，并回读校验写入后的设置。
- `mcp__cfturbo__sim_run`：提交异步 SimericsMP+ 后台求解，立即返回 `job_id`；要求网格带有有效绑定清单（手工 GUI 网格先经 `sim_adopt_gui_mesh` 登记，旧的已绑定清单继续兼容）。只设置显式给出的 `iterations` 与可选 `save_result_interval`；结果通过 `job_get`/`sim_get_results` 获取。
- `mcp__cfturbo__sim_continue`：对已成功的 `sim_run`/`sim_continue` 从父最终 `.sres` 继续到更大的总迭代号；隔离保存新阶段并验证从父末次迭代 +1 接续，不自动等于数值收敛认证。
- `mcp__cfturbo__sim_get_results`：读取已持久化的网格/求解/续算/实验作业的原始测量与机械事实、工件路径；按需支持有界逐迭代切片。读取旧记录时会过滤历史 verdict 字段。
- `mcp__cfturbo__sim_inspect_results`：按绝对路径只读解析已有 Simerics `.out`、自动发现的积分表与可用 stderr，不需要作业记录、不运行或修改求解器；返回迭代/完成事实、原始末步指标、质量不平衡、残差、诊断和有界逐迭代数据。缺失或损坏的积分表以结构化 `issues` 返回。
- `mcp__cfturbo__sim_analyze`：对成功的 run/continue 作业做确定性末段统计与机械/迭代连续性事实；只有显式传 `history_job_ids`（真实的父链，结束于该作业）才按迭代号合并阶段，否则只分析当前作业。不输出收敛、稳定、质量或工程授权结论。

### 固定网格实验

- `mcp__cfturbo__pump_curve_run`：在固定 SGrd 上按模型给定流量/迭代各运行一次，异步返回 `job_id`；结果通过 `job_get`/`sim_get_results` 获取原始逐点指标和统计。不自动续算、不自动评价曲线。
- `mcp__cfturbo__pump_npsh_run`：按模型给定 NPSHa 压力点各运行一次，异步返回 `job_id`；结果仅给原始指标/统计。不自动续算、不选参考点、不给出 NPSH3 阈值结论。显式给 `reference_npsha_m`（且属于给定点）时才附带相对该实测参考点的 `head_drop_fraction` 纯算术结果。

旧的自动 GUI 网格工具 `sim_mesh` 已从 MCP 工具注册中移除，当前 23 个工具不包含它；首次 GUI 建网格由用户手工完成，再通过 `sim_adopt_gui_mesh` 登记。当前工具**不产生**收敛、网格质量、曲线可用性或工程性能 verdict；阈值、参考点、是否续算/停止、结果解释与工程结论全部由模型决定。旧作业/旧报告中的 `convergence_status`、`engineering_performance_claim`、`curve_status` 等字段只是历史文本，读取旧 job 时会被过滤。

## 配置

在插件管理器中打开本插件的配置页，可以修改 Python 解释器、源码目录 `src`、MCP 状态目录、应用路径和超时。保存后 Host 撤销旧登记并重新登记，因此无需改 YAML，也无需重启 DSH。状态目录只由 MCP Server 写入；DSH 插件不读写其中的 SQLite。

插件包不携带开发机绝对路径：

- Python 解释器默认留空（可由 `CFTURBO_MCP_PYTHON` 提供）；留空时插件不登记 MCP Server，安装后请在配置页填写能导入 `cfturbo_mcp` 的 Python 解释器。Windows 上可直接填写 `python.exe`：若同目录存在 `pythonw.exe`，插件和服务端启动的后台 worker 都会自动改用 `pythonw.exe`，通过重定向的 stdio 通信而不分配控制台窗口；缺少该文件时回退到原解释器。
- `stateDir` 默认与 Python `cfturbo_mcp.config` 一致：`CFTURBO_MCP_STATE_DIR` → Windows `%LOCALAPPDATA%\cfturbo-mcp` → `~/.cfturbo-mcp`；配置为空时回退到该默认值。
- CFturbo / SimericsMP+ / SimericsMP 路径可由对应环境变量或配置提供，留空时交给 Python 侧默认候选路径解析；源码目录 `serverRoot` 在已安装包时可留空。
- 启动超时范围 1000–600000 毫秒（默认 30000），工具调用超时范围 1000–3600000 毫秒（默认 60000）；空串、`null` 或无效值使用默认值，有效数值夹到范围内。配置表单与 Host schema 使用相同范围。

## CFturbo 执行前提

默认按需执行，不常驻终端。提交更新或导出后，从工具结果复制 `terminal_command`，在手动打开的 Windows Terminal 中运行；worker 处理完该作业后自动退出并关闭窗口：

```powershell
& '<repo>\scripts\terminal_worker.ps1' -StateDir '<stateDir>' -Once -ExitHost -CFTurboExe '<CFturbo install>\CFturbo.exe'
```

空闲时 `env_preflight.terminal_bridge.status` 为 `on_demand`，`manual_command` 给出相同命令。该 PowerShell 进程直接调用 CFturbo；Python 子进程或 MCP 自动启动的 Windows Terminal 都会被许可证拒绝，因此不能全自动打开终端。提交的作业会等待你启动一次性 worker；默认最多等 120 秒。

## 手工 GUI 网格流程

`cft_export_simerics` → `sim_inspect_case` → `sim_prepare_case` → **用户在 SimericsMP+ GUI 中打开快照的 `case_spro`，让首次体积网格完成并手工保存** → `sim_adopt_gui_mesh(saved_spro=...)` 验证并绑定为新的隔离 case → 可选 `sim_set_operating_point` / `sim_set_solver` → `sim_run` → `job_get` / `sim_get_results` / `sim_analyze`。

MCP 不会自动打开或操作 Simerics GUI，也不会替用户确认 GUI 内网格是否真正完成；`sim_adopt_gui_mesh` 只做文件来源、哈希与 include-SGrd 的机械验证。网格质量、是否继续迭代、是否可用于工程结论由模型或用户判断。
