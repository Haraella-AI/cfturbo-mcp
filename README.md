# cfturbo-mcp

CFturbo → SimericsMP 泵设计、仿真与优化闭环的 MCP Server 和 DSH 连接插件。

当前进度：**工程执行基础 + 设计参数/候选谱系 + 项目检查/手工网格登记/只读观察/结果检查/设计结果追溯/候选批量评估/手动化准备完成**。当前共 **25 个工具**。已提供：

- Python `cfturbo-mcp` MCP Server：stdio 传输，命名空间在 DSH 中为 `mcp__cfturbo__*`；
- `env_preflight`：运行环境、应用路径、存储、终端 worker 和能力标志诊断；
- `app_list_windows`：只读列出当前可见且带标题的 Windows 顶层窗口（id、标题、类名、进程/PID、边界、最小化/前台状态）；不激活、不移动窗口；
- `app_screenshot`：按 `window_id` 只读截取一个明确指定的可见窗口，保存不可变 PNG 工件并返回窗口/尺寸/方法/哈希；`include_image=true` 时同时返回 MCP 图像内容。优先 `PrintWindow`，不可用时报告 `visible_screen_region` 回退（可能被遮挡）；最小化/不可见窗口只返回说明，不自动恢复、置前、点击或键入；
- `job_get` / `job_cancel`：SQLite 持久化作业查询、原子领取/租约心跳与中断恢复；运行中作业会在 worker 的控制检查处终止外部进程并确认取消；
- content-addressed 工件库；
- DSH Host/Client 插件和图形配置页。
- `design_register`：把已有 `.cft` 原样复制到不可变工件库并登记为根 Design；
- `design_inspect`：只读的项目级信息入口。查看已登记 Design 或未登记 `.cft`：单位明确的实际参数、叶轮几何、CFturbo 模式/只读系数/流体字段、项目组件、基于实际元素、组件名可寻址性与已知模式的 `batch_inputs` 可用性评估（含 `target_component`），以及哈希、版本、变更记录、父子谱系和显式关联的导出/手工网格/派生 case/仿真作业；
- `candidate_fork`：从已登记 Design 派生共享同一不可变 `.cft` 字节的子候选，不修改参数、不运行 CFturbo；
- `cft_parameters`：带显式单位的可写 CFturbo 参数目录，覆盖设计流量、扬程、转速、入口总压、叶轮主要几何尺寸、叶片数、β₁/β₂ 叶片角（均匀参数 + 独立 hub/shroud 参数，deg→rad；更新时自动关闭对应 AutoUpdate1/2 并记录 `manual_unlock`）、蜗壳参数（`SwirlExp`、wrap angle、扩散段 `Diameter/GrowthRatio/HeightOffset`、隔舌 `PhiT0`）与进口段 `LossCoefficient`；这是服务器静态目录，具体工程当前可改什么以 `design_inspect.batch_inputs` 为准。真实 CFturbo 2026.2 验证：独立 hub/shroud 分布仅适用于 3D 叶片几何（`FreeForm`/`RuledSurface` 且 `BetaModeLE/TE=Linear` 或 `User`）；`Cylindrical`/`Radial`/`Curved`/`Straight` 叶片只有单一均匀 β，`batch_inputs` 将分点位参数标为 `blade_geometry_mode_has_no_spanwise_distribution` 并在提交时拒绝（均匀 β 参数仍可用）。真实 batch 测试还确认叶片厚度 `s1/s2`、`DraftAngleLE/TE`、效率预设 `EtaH/EtaV/EtaM/EtaMot/EtaS` 与蜗壳 `cu` 不在 CFturbo batch 可更新集合（`No match for batch parameter found`），因此未登记；更新任一 `volute.*` 参数会自动在独立工作副本中关闭 `SpiralCasing/AutoUpdate` 并记录 `manual_unlock`；
- `cft_apply_updates`：提交异步 CFturbo 批处理更新作业，立即返回 `job_id` 和需在手动打开的 Windows Terminal 中执行的 `terminal_command`；叶轮更新按源工程实际保存的组件 `Name` 寻址（例如 `[Impeller_1]`），不硬编码 `Impeller`；batch 中组件的 `Index="1"` 按 CFturbo 模板约定写入（源工程实际 `Index=0` 作为只读事实返回）。结果通过 `job_get` 获取，包含实际生效值、调整项、保存前后 `geometry_diff`、CFturbo 日志的 `INFO` 级 `cf_turbo_hints`、派生模式一致性诊断 `mode_consistency` 和 `.cft` 工件。可选 `include_performance_1d=True` 会在同一 batch 中导出 `PerformanceData` 并返回 `performance_1d`（曲线、设计点插值效率/扬程，`evidence_level="1D"`，`.cft-pp` 工件）；可选 `include_geometry_constraints=True` 返回 `.cft-res` `<Output>` 的 `geometry_constraints`（`MaxSphereRadius`、B2B LE/TE、H2S TE，单位 m）。可传 `parent_design_id`（可省略 `source_cft`）把成功结果记录为该 design 的不可变子 Design，保存 requested/realized/adjusted、几何差异、诊断、1D 摘要、job id 和谱系；
- `cft_evaluate_candidates`：提交一个批量评估作业，对同一源快照下的多个独立候选（最多 200 个，`label` + `updates`）逐点调用 CFturbo；默认开启 `include_performance_1d` 与 `include_geometry_constraints`。结果 `results` 每点包含状态/错误、requested/realized/adjusted、`geometry_diff`、`mode_consistency`、1D 设计点（`efficiency_pct`/`head_m`）与几何约束；完整曲线和工程文件按 `candidate.NNN.design.*` 归档，并写出 `candidates_results.json/.csv` 与 `candidates_checkpoint.json`。单点失败不会丢弃已完成点；取消时保留部分 checkpoint。传入 `parent_design_id` 时每个成功候选登记为该 Design 的不可变子节点（同一 job 可多个子 Design）；整个批量作业的 `evidence_level` 为 `"1D"`；
- `cft_prepare_manual_design`：同步创建手动模式的新不可变 Design 副本（不运行 CFturbo）；可关闭主尺寸自动更新并把 `d2Type/b2Type` 切为 `NONE`、关闭叶片角 `AutoUpdate1/2`、关闭效率 `ParaEffAutoUpdate`，逐字段记录 before/after 到 `changes.manualization`；源 Design 不变，建议重新评估 1D 性能后再使用。真实验证发现：后续 CFturbo 批处理保存会把 `d2Type/b2Type` 重新规范化为 `Psi/b2d2`（`AutoUpdate` 保持 False），该变化由更新结果的 `geometry_diff` 与 `mode_consistency` 警告如实报告；
- `cft_export_simerics`：提交异步 Simerics 导出作业，立即返回 `job_id` 和 `terminal_command`；通过 `job_get` 获取结果，成功后校验完成日志与 `.spro/.sdsp/STL` 并登记工件。结果包含由工程组件与 STL 文件名解析得到的 `exported_components`、`missing_components`、`is_full_machine` 与 `component_summary`（结构摘要，不是工程 verdict；仅叶轮工程会标为 `is_full_machine=false`）。可传 `design_id` 从该不可变 Design 导出，并把成功导出、来源哈希和下游 provenance sidecar 关联回 Design；同时传 `source_cft` 时必须字节哈希一致；只按路径、不传 design_id 的旧调用不产生关联；
- `sim_inspect_case`：只读识别待 GUI 首次建网格的导出物或已保存的 SGrd include-SPRO；对 GUI-only 的首次建网格/尚未绑定的手工网格返回静态 `manual_guidance`，不创建 GUI 作业；
- `sim_prepare_case`：生成不可变隔离快照，返回文件路径、`mesh_ready`、哈希、STL 数等结构事实，并附带与 `sim_inspect_case` 相同的静态 `manual_guidance`（GUI-only 首次建网格/手工 adopt 步骤）；不替模型规定下一步；
- `sim_set_solver`：固定网格副本白名单设置 flow 速度/压力松弛、数值格式、空化模型，并回读校验；
- `sim_adopt_gui_mesh`：同步验证并登记用户**手工在 Simerics GUI 建立并保存**的网格，不启动、置前、点击或自动保存 GUI。它用 `sim_prepare_case` 留下的 `.mesh-source.json`+原 STL 或显式 pristine `reference_spro` 校验来源和几何，复制 SPRO+SGrd 到新隔离 case，写 `.mesh-manifest.json` 供 `sim_run` 使用；只做文件验证/哈希绑定，不判断网格工程质量；
- `sim_run`：异步后台 `SimericsMP+.exe -run`，提交时固定输入文件哈希并在锁内验证隔离快照；要求网格带有有效绑定清单（手工 GUI 网格先经 `sim_adopt_gui_mesh` 登记，旧的已绑定清单继续兼容）；只设置显式给出的 `iterations` 和可选 `save_result_interval`；结果需通过 `job_get`/`sim_get_results` 获取；
- `sim_get_results`：只返回原始测量/机械事实/工件路径；旧数据库记录中的历史 verdict 字段在输出时也会被过滤。对成功的 run/continue 可按需传 `first_n`、`last_n`、`iteration_start/end` 获取有界逐迭代切片及来源日志摘要；不传切片选择器时保持原摘要响应。
- `sim_inspect_results`：按绝对路径只读解析已有的 Simerics `.out`、自动发现的 `<stem>_integrals.txt` 和可用的 stderr 日志，不需要 job id、不运行/修改求解器；返回迭代/连续性/完成标记、原始末步指标、质量不平衡、首末残差、有界诊断和尾段确定性统计；缺失或损坏的积分表以结构化 issues 返回，`mechanical_ok` 仅表示所列机械一致性检查。还支持 `first_n/last_n/iteration_start/end/max_rows` 返回有界原始逐迭代数据及来源文件哈希/诊断。
- `sim_set_operating_point`：从 GUI 网格项目派生不改源文件的工况副本，可改流量（m³/s 或 m³/h）、入口总压、转速，只改白名单表达式并复用原 SGrd；
- `sim_analyze`：只做确定性统计和机械/迭代连续性事实：末段均值、样本标准差、相对波动、范围、残差端点、原始界面质量不平衡。默认只分析给定 job；只有模型显式传 `history_job_ids` 才合并这些阶段。不输出 convergence/stability/quality/授权结论。
- `pump_curve_run`：在一个固定 GUI 网格上按模型给出的流量和迭代预算各运行一次；返回逐点原始指标、统计、网格哈希和工件。没有自动续算、自动曲线可用性标签或授权结论。
- `pump_npsh_run`：固定网格/流量的 NPSHa 点各运行一次，逐点仅改入口总压 `pt_in=p_vap+NPSHa*rho*g`；不自动续算、不自动选参考点/阈值/结论。只有模型显式给 `reference_npsha_m`（必须是所给点之一）才附带相对该实测点的 `head_drop_fraction` 算术结果。
- `sim_continue`：对已成功的 `sim_run`/`sim_continue` 从最终 `.sres` 续算；独立运行目录只复制 SPRO、SGrd 和重启结果，`total_iterations` 是希望达到的总迭代号；校验首个输出迭代等于父最后迭代+1。

工程级验证（历史报告，含审计前输出标签）：更新到 0.15 m³/s 的 CP nq31 网格真实运行 1–500 步后尾稳/守恒数据未过模型预设门槛，模型决定续算 501–803 步并在803正常提前停止。合并803步的 H=158.702 m、总-总效率=0.865792、轴功率=269.245 kW、转矩=718.183 N·m，末20步四核心量相对波动均 <0.009%，最大 MGI 不平衡约0.419%。模型当时据此将其作为工程审查候选；工具现在只返回这些原始事实。详细证据与限制见 [正式工程验证报告](docs/engineering-validation-flow015.md)。

Simerics 作业通过状态目录内的 OS 文件锁串行执行；CFturbo 文件邮箱使用单实例互斥量和原子请求认领。`sim_run`、续算、派生工况、CFturbo 更新/导出、曲线和 NPSH 作业都会固定提交时的输入文件哈希，并在隔离副本上校验后运行；`sim_prepare_case` 的 fresh export 快照登记原始导出/STL 基线，`sim_adopt_gui_mesh` 以只读校验和复制完成手工网格绑定。终态作业、工作目录、无引用的旧工件和派生案例默认保留 30 天，可由 `--retention-days` 或 `CFTURBO_MCP_RETENTION_DAYS` 调整（设为 0 禁用）；派生目录可用 `--derived-retention-days` 或 `CFTURBO_MCP_DERIVED_RETENTION_DAYS` 单独覆盖。

**默认不需要常驻终端。** 没有 CFturbo 作业时没有 worker/终端；提交更新或导出后，工具返回值中的 `terminal_command` 就是本次要执行的命令。打开一个 Windows Terminal，粘贴并执行，worker 只处理这一个作业，完成后 PowerShell 退出、窗口自动关闭。`env_preflight` 在空闲时返回 `terminal_bridge.status=on_demand` 和同一条 `manual_command`。

```powershell
& '<repo>\scripts\terminal_worker.ps1' `
  -StateDir '<stateDir>' `
  -CFTurboExe '<CFturbo install>\CFturbo.exe' `
  -Once -ExitHost
```

该命令由顶层 PowerShell 直接启动 CFturbo；Python 子进程或后台程序自动创建的 Windows Terminal 都会被本机 CFturbo 许可证拒绝（`Fatal license error (#3/-101)`）。因此打开终端这一步仍需用户手动执行，但不必保持终端开启。MCP 提交后台 worker 后会等待这个一次性 worker 出现；更新默认等 120 秒、导出等 120 秒（可随命令的 `timeout_s` 调整）。超过等待期作业失败并提示命令。

需要连续处理多个作业时，可以在手动打开的 Windows Terminal 中启动常驻模式：使用 `env_preflight` 返回的 `terminal_bridge.persistent_command`（同一脚本不带 `-Once -ExitHost`）。它保持窗口打开并依次处理排队作业，直到用户关闭窗口；工具仍不会自动启动终端。一次性 `manual_command` 仍是默认方式。

Simerics 路径：`cft_export_simerics` → `sim_inspect_case` 查看状态 → `sim_prepare_case` 得到隔离 fresh-export 快照和 `.mesh-source.json` 基线 → **用户手工在 SimericsMP+ GUI 打开 `case_spro`，让首次体积网格完成并保存** → `sim_adopt_gui_mesh(saved_spro=该快照的 case_spro)` 验证/绑定为新的 `case_spro` → 可选 `sim_set_operating_point` 派生工况 → `sim_run(iterations=..., save_result_interval=...)` → `sim_get_results` / `sim_analyze`。MCP 不再自动打开 GUI、发送保存按键或关闭 Simerics；`sim_inspect_case` 的 `manual_guidance` 只给出手工步骤建议。工具返回迭代数、指标、尾段统计、质量不平衡和残差；是否足够稳定、是否继续、是否可用于工程结论由模型判断。历史工程审查记录中的旧状态标签仅为历史文本；当前工具输出已移除 verdict 字段。

多工况曲线用 `pump_curve_run(source_spro, flow_rates_m3s=[...], iterations=500)`；每点使用相同 SGrd 哈希，作业成功后 `sim_get_results(job_id)` 返回 `summary_table` 和逐点原始指标/统计，不给曲线判定。

续算必须由模型决策：模型看原始统计后，若决定继续，显式调用 `sim_continue(parent_job_id, total_iterations, save_result_interval=...)`，随后对模型指定的 `history_job_ids` 调 `sim_analyze` 查看合并统计。工具不会自行对曲线或 NPSH 点触发续算。

设计参数与候选谱系的使用方式、完整参数表、CFturbo 自动调整语义和真实验证记录见 [设计对象与候选谱系](docs/design-objects.md)。新增参数只在 CFturbo 2026.2 实际 batch 验证可写后才登记；当前开放设计点 4 个实际元素（另有 3 个单位别名）、叶轮 `d2/b2/dS/dH/nBl`、β₁/β₂ 均匀/独立 hub/shroud 叶片角、蜗壳 6 个参数（`SwirlExp`、wrap angle、扩散段 `Diameter/GrowthRatio/HeightOffset`、隔舌 `PhiT0`）以及进口段 `LossCoefficient`，不是任意 XML 编辑器。

辅助设计方向调整、现有工具取舍和后续工作计划见 [辅助设计工作计划](docs/assistive-design-plan.md)。

手工 GUI 网格的验证、来源证明与登记方式见 [人工 GUI 网格的验证与登记](docs/mesh-adoption.md)。

`design_inspect` 的项目级字段、模式判断口径和限制见 [CFturbo 项目级设计检查](docs/design-inspection.md)。

只读窗口枚举/截图工具的范围、图片返回和隐私边界见 [只读应用截图](docs/app-screenshots.md)。

按路径读取已有 Simerics 结果的输入发现、字段和限制见 [路径式 Simerics 结果检查](docs/result-inspection.md)。

首段/尾段/迭代区间有界切片、逐迭代指标/残差和来源诊断见 [有界原始历史序列](docs/result-series.md)。

Design→导出→手工网格→派生工况→run/continue 的显式追溯规则和真实验证见 [设计到仿真结果的显式追溯](docs/design-traceability.md)。

续算用 `sim_continue(parent_job_id, total_iterations)`：读取父最终 `.sres`，新目录保留父 SPRO+SGrd+结果文件，后台调用 `SimericsMP+.exe -run <result>.sres`。`total_iterations` 必须大于父已完成迭代与旧上限；实现会只给本轮配置“新增迭代数 = total - 父末次迭代”。续算仅证明迭代接续与结果可解析，不自动证明数值连续或收敛。

分析续算链时模型对最新 job 显式传 `history_job_ids=[root_job_id, latest_job_id]`；不传就只分析单阶段。阶段间迭代号不连续（缺口/重叠）只作为 `mechanical_ok=false` 的机械事实返回，不会被静默拼接，也不生成语义化 verdict。

## 开发

```powershell
uv sync
uv run pytest
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy src
uv run python -m cfturbo_mcp preflight
uv run python -m cfturbo_mcp serve --stdio
```

DSH 开发插件目录：`dsh-plugin/`。插件形态参考 `@local/designcenter-mcp`：Host 自己通过
`ctx.mcpManager.register('cfturbo', ...)` 持有本地 stdio 连接，在插件页用官方连接器区域
显示实时状态，并通过 `ctx.cfturbo` 暴露
`status/listTools/callTool` 供自研工具复用；Client 通过 `configForms` 在
`plugins.bundle.settings` 渲染应用路径、超时与日志级别，保存时写稀疏覆盖。插件不使用
Python/源码/状态目录配置：首次安装或启用时自动在
`<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env`（默认 `~/.dsh/dsh-runtimes/cfturbo-mcp/env`）创建
运行时并安装 `cfturbo_mcp`，MCP 状态保存在同一 runtime 目录的其余子目录。Windows 上若该
运行时的解释器同目录存在 `pythonw.exe`，插件和后台 worker 会自动使用它，避免弹出 Python
控制台窗口；没有 `pythonw.exe` 时回退到 `env` 中的 `python.exe`。业务操作仍在 Python 侧。

架构：[docs/architecture.md](docs/architecture.md)。可行性、MGI 与收敛基线：
[docs/feasibility-validation.md](docs/feasibility-validation.md)、
[docs/convergence-baseline.md](docs/convergence-baseline.md)。
