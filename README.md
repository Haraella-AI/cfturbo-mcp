# cfturbo-mcp

CFturbo → SimericsMP 泵设计、仿真与优化闭环的 MCP Server 和 DSH 连接插件。

当前进度：**Milestone 10 第一优先级工程能力完成 + 正式工程级候选验证完成**。当前共 **17 个工具**。已提供：

- Python `cfturbo-mcp` MCP Server：stdio 传输，命名空间在 DSH 中为 `mcp__cfturbo__*`；
- `env_preflight`：运行环境、应用路径、存储、终端 worker 和能力标志诊断；
- `job_get` / `job_cancel`：SQLite 持久化作业查询、原子领取/租约心跳与中断恢复；运行中作业会在 worker 的控制检查处终止外部进程并确认取消；
- content-addressed 工件库；
- DSH Host/Client 插件和图形配置页。
- `cft_parameters`：带显式单位的可写设计点参数目录；
- `cft_apply_updates`：异步 CFturbo 批处理更新，返回实际生效值、调整项和 `.cft` 工件；
- `cft_export_simerics`：异步 Simerics 导出，检查成功标记、`.spro/.sdsp/STL` 并登记工件。
- `sim_inspect_case`：只读识别待 GUI 首次建网格的导出物或已保存的 SGrd include-SPRO；
- `sim_prepare_case`：生成不可变隔离快照，返回文件路径、`mesh_ready`、哈希、STL 数等结构事实；不替模型规定下一步；
- `sim_set_solver`：固定网格副本白名单设置 flow 速度/压力松弛、数值格式、空化模型，并回读校验；
- `sim_mesh`：异步 SimericsMP+ GUI 首次自动建网格，自动保存并校验改写后的 include-SPRO + `.sgrd`，同时写出绑定导出哈希、几何摘要、SPRO 与 SGrd 哈希的 `.mesh-manifest.json`，随后关闭 GUI；
- `sim_run`：异步后台 `SimericsMP+.exe -run`，提交时固定输入文件哈希并在锁内验证隔离快照；要求 GUI 网格带有有效绑定清单（旧的无清单网格需重新 `sim_mesh`）；只设置显式给出的 `iterations` 和可选 `save_result_interval`；结果需通过 `job_get`/`sim_get_results` 获取；
- `sim_get_results`：只返回原始测量/机械事实/工件路径；旧数据库记录中的历史 verdict 字段在输出时也会被过滤。
- `sim_set_operating_point`：从 GUI 网格项目派生不改源文件的工况副本，可改流量（m³/s 或 m³/h）、入口总压、转速，只改白名单表达式并复用原 SGrd；
- `sim_analyze`：只做确定性统计和机械/迭代连续性事实：末段均值、样本标准差、相对波动、范围、残差端点、原始界面质量不平衡。默认只分析给定 job；只有模型显式传 `history_job_ids` 才合并这些阶段。不输出 convergence/stability/quality/授权结论。
- `pump_curve_run`：在一个固定 GUI 网格上按模型给出的流量和迭代预算各运行一次；返回逐点原始指标、统计、网格哈希和工件。没有自动续算、自动曲线可用性标签或授权结论。
- `pump_npsh_run`：固定网格/流量的 NPSHa 点各运行一次，逐点仅改入口总压 `pt_in=p_vap+NPSHa*rho*g`；不自动续算、不自动选参考点/阈值/结论。只有模型显式给 `reference_npsha_m`（必须是所给点之一）才附带相对该实测点的 `head_drop_fraction` 算术结果。
- `sim_continue`：对已成功的 `sim_run`/`sim_continue` 从最终 `.sres` 续算；独立运行目录只复制 SPRO、SGrd 和重启结果，`total_iterations` 是希望达到的总迭代号；校验首个输出迭代等于父最后迭代+1。

工程级验证（历史报告，含审计前输出标签）：更新到 0.15 m³/s 的 CP nq31 网格真实运行 1–500 步后尾稳/守恒数据未过模型预设门槛，模型决定续算 501–803 步并在803正常提前停止。合并803步的 H=158.702 m、总-总效率=0.865792、轴功率=269.245 kW、转矩=718.183 N·m，末20步四核心量相对波动均 <0.009%，最大 MGI 不平衡约0.419%。模型当时据此将其作为工程审查候选；工具现在只返回这些原始事实。详细证据与限制见 [正式工程验证报告](docs/engineering-validation-flow015.md)。

Simerics 作业通过状态目录内的 OS 文件锁串行执行；CFturbo 文件邮箱使用单实例互斥量和原子请求认领。`sim_mesh`、`sim_run`、续算、派生工况、CFturbo 更新/导出、曲线和 NPSH 作业都会固定提交时的输入文件哈希，并在隔离副本上校验后运行。终态作业、工作目录、无引用的旧工件和派生案例默认保留 30 天，可由 `--retention-days` 或 `CFTURBO_MCP_RETENTION_DAYS` 调整（设为 0 禁用）；派生目录可用 `--derived-retention-days` 或 `CFTURBO_MCP_DERIVED_RETENTION_DAYS` 单独覆盖。

**默认不需要常驻终端。** 没有 CFturbo 作业时没有 worker/终端；提交更新或导出后，工具返回值中的 `terminal_command` 就是本次要执行的命令。打开一个 Windows Terminal，粘贴并执行，worker 只处理这一个作业，完成后 PowerShell 退出、窗口自动关闭。`env_preflight` 在空闲时返回 `terminal_bridge.status=on_demand` 和同一条 `manual_command`。

```powershell
& '<repo>\scripts\terminal_worker.ps1' `
  -StateDir '<stateDir>' `
  -CFTurboExe '<CFturbo install>\CFturbo.exe' `
  -Once -ExitHost
```

该命令由顶层 PowerShell 直接启动 CFturbo；Python 子进程或后台程序自动创建的 Windows Terminal 都会被本机 CFturbo 许可证拒绝（`Fatal license error (#3/-101)`）。因此打开终端这一步仍需用户手动执行，但不必保持终端开启。MCP 提交后台 worker 后会等待这个一次性 worker 出现；更新默认等 120 秒、导出等 120 秒（可随命令的 `timeout_s` 调整）。超过等待期作业失败并提示命令。

Simerics 路径：`cft_export_simerics` → `sim_inspect_case` 查看状态 → `sim_mesh`（新几何首次必须 GUI 建网格，避免 headless MGI 缺陷）→ 可选 `sim_set_operating_point` 派生工况 → `sim_run(iterations=..., save_result_interval=...)` → `sim_get_results` / `sim_analyze`。工具返回迭代数、指标、尾段统计、质量不平衡和残差；是否足够稳定、是否继续、是否可用于工程结论由模型判断。历史工程审查记录中的旧状态标签仅为历史文本；当前工具输出已移除这些 verdict 字段。

多工况曲线用 `pump_curve_run(source_spro, flow_rates_m3s=[...], iterations=500)`；每点使用相同 SGrd 哈希，作业成功后 `sim_get_results(job_id)` 返回 `summary_table` 和逐点原始指标/统计，不给曲线判定。

续算必须由模型决策：模型看原始统计后，若决定继续，显式调用 `sim_continue(parent_job_id, total_iterations, save_result_interval=...)`，随后对模型指定的 `history_job_ids` 调 `sim_analyze` 查看合并统计。工具不会自行对曲线或 NPSH 点触发续算。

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

DSH 开发插件目录：`dsh-plugin/`。插件只负责将 Python MCP Server 登记为
`ctx.mcpManager.register('cfturbo', ...)`，业务操作全在 Python 侧。插件包不再携带
本机开发者绝对路径；安装后在插件配置页填入能导入 `cfturbo_mcp` 的 Python 解释器。

架构：[docs/architecture.md](docs/architecture.md)。可行性、MGI 与收敛基线：
[docs/feasibility-validation.md](docs/feasibility-validation.md)、
[docs/convergence-baseline.md](docs/convergence-baseline.md)。
