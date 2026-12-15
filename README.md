# cfturbo-mcp

CFturbo → SimericsMP 泵设计、仿真与优化闭环的 MCP Server 和 DSH 连接插件。

当前进度：**Milestone 6（多流量性能曲线实验）**。已提供：

- Python `cfturbo-mcp` MCP Server：stdio 传输，命名空间在 DSH 中为 `mcp__cfturbo__*`；
- `env_preflight`：运行环境、应用路径、存储、终端 worker 和能力标志诊断；
- `job_get` / `job_cancel`：SQLite 持久化作业查询、原子领取/租约心跳与中断恢复；运行中作业会在 worker 的控制检查处终止外部进程并确认取消；
- content-addressed 工件库；
- DSH Host/Client 插件和图形配置页。
- `cft_parameters`：带显式单位的可写设计点参数目录；
- `cft_apply_updates`：异步 CFturbo 批处理更新，返回实际生效值、调整项和 `.cft` 工件；
- `cft_export_simerics`：异步 Simerics 导出，检查成功标记、`.spro/.sdsp/STL` 并登记工件。
- `sim_inspect_case`：只读识别待 GUI 首次建网格的导出物或已保存的 SGrd include-SPRO；
- `sim_mesh`：异步 SimericsMP+ GUI 首次自动建网格，自动保存并校验改写后的 include-SPRO + `.sgrd`，随后关闭 GUI；
- `sim_run`：异步后台 `SimericsMP+.exe -run`，隔离复制 GUI 网格、设置迭代并解析 `.out`/残差/积分量表；
- `sim_get_results`：返回网格来源或求解指标、残差和收敛/质量标志。
- `sim_set_operating_point`：从 GUI 网格项目派生不改源文件的工况副本，可改流量（m³/s 或 m³/h）、入口总压、转速，只改白名单表达式并复用原 SGrd；
- `sim_analyze`：对已成功的 `sim_run` 计算末段均值/样本标准差/相对波动、范围、残差端点与质量守恒，并输出受约束的收敛状态。
- `pump_curve_run`：在一个固定 GUI 网格上异步批量运行多流量点，逐点派生、求解、解析、尾部稳定分析并确认所有点 SGrd 哈希一致；结果由 `sim_get_results` 读取为汇总表和逐点记录。

Simerics 作业通过状态目录内的 OS 文件锁串行执行；CFturbo 文件邮箱使用单实例互斥量和原子请求认领。曲线作业会冻结源 SPRO/SGrd 快照，并在失败时保留已完成点的 checkpoint 与部分日志。终态作业、工作目录、无引用的旧工件和派生案例默认保留 30 天，可由 `--retention-days` 或 `CFTURBO_MCP_RETENTION_DAYS` 调整（设为 0 禁用）；派生目录还可用 `CFTURBO_MCP_DERIVED_RETENTION_DAYS` 单独覆盖。

**默认不需要常驻终端。** 没有 CFturbo 作业时没有 worker/终端；提交更新或导出后，工具返回值中的 `terminal_command` 就是本次要执行的命令。打开一个 Windows Terminal，粘贴并执行，worker 只处理这一个作业，完成后 PowerShell 退出、窗口自动关闭。`env_preflight` 在空闲时返回 `terminal_bridge.status=on_demand` 和同一条 `manual_command`。

```powershell
& 'D:\Documents\Workspace\cfturbo-mcp\scripts\terminal_worker.ps1' `
  -StateDir 'D:\Documents\Workspace\cfturbo-mcp\.runtime-dsh' `
  -Once -ExitHost `
  -CFTurboExe 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe'
```

该命令由顶层 PowerShell 直接启动 CFturbo；Python 子进程或后台程序自动创建的 Windows Terminal 都会被本机 CFturbo 许可证拒绝（`Fatal license error (#3/-101)`）。因此打开终端这一步仍需用户手动执行，但不必保持终端开启。MCP 提交后台 worker 后会等待这个一次性 worker 出现；更新默认等 120 秒、导出等 120 秒（可随命令的 `timeout_s` 调整）。超过等待期作业失败并提示命令。

Simerics 路径：`cft_export_simerics` → `sim_inspect_case` 确认 `needs_gui_first_mesh` → `sim_mesh`（新几何首次必须 GUI 建网格，避免 headless MGI 缺陷）→ 可选 `sim_set_operating_point` 派生工况 → `sim_run(iterations=10)` 冒烟或用默认 500 做工程计算 → `sim_get_results` / `sim_analyze`。10 次迭代结果只验证链路，不是收敛性能结论；`convergence_status`、`quality_flags` 和 `engineering_performance_claim` 会如实标记。全 672 步历史用单测验证：末 20 步尾部稳定且守恒候选会被标为 `stable_early_stop_candidate`，仍需工程复核，不自动认证。

多工况曲线用 `pump_curve_run(source_spro, flow_rates_m3s=[...], iterations=500)`；每点使用相同 SGrd 哈希，作业成功后 `sim_get_results(job_id)` 返回 `summary_table`、逐点指标、`curve_status` 和 `engineering_performance_claim`。任何点迭代过少/不稳定/守恒不足都会阻止把曲线用作工程性能结论。

## 开发

```powershell
uv sync
uv run pytest
uv run python -m cfturbo_mcp preflight
uv run python -m cfturbo_mcp serve --stdio
```

DSH 开发插件目录：`dsh-plugin/`。插件只负责将 Python MCP Server 登记为
`ctx.mcpManager.register('cfturbo', ...)`，业务操作全在 Python 侧。

架构：[docs/architecture.md](docs/architecture.md)。可行性、MGI 与收敛基线：
[docs/feasibility-validation.md](docs/feasibility-validation.md)、
[docs/convergence-baseline.md](docs/convergence-baseline.md)。
