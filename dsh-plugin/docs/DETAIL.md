# CFturbo 设计控制

这个插件把本机 Python MCP 服务器 `cfturbo-mcp` 登记到 DSH 的 MCP 管理器，传输方式是 **stdio**。插件本身不含 CFD 逻辑，也不访问网络或保存访问令牌。

## 当前可用工具

- `mcp__cfturbo__env_preflight`：检查 Python/MCP 运行时、SQLite、状态目录，以及 CFturbo、SimericsMP+、SimericsMP 路径；能力标志由实际探测推导，缺失应用或不可用终端对应的能力为 `false`。
- `mcp__cfturbo__job_get`：按作业 ID 读取 SQLite 中的状态、阶段、最近事件、工件引用与建议轮询间隔。
- `mcp__cfturbo__job_cancel`：取消排队作业；运行中作业在 worker 的下一次控制检查终止外部进程并确认后转为 `cancelled`。
- `mcp__cfturbo__cft_parameters`：列出带单位的可更新设计点参数。
- `mcp__cfturbo__cft_apply_updates`：提交 CFturbo 设计点批处理更新作业；返回实际生效值、调整项和工件。
- `mcp__cfturbo__cft_export_simerics`：提交 Simerics 导出作业；校验成功日志与 `.spro/.sdsp/STL`。
- `mcp__cfturbo__sim_inspect_case`：检查 `.spro` 是待建网格导出物还是 GUI 保存的网格就绪项目。
- `mcp__cfturbo__sim_prepare_case`：复制为不可变隔离快照并指出下一可用操作，源文件不改。
- `mcp__cfturbo__sim_set_solver`：相同网格上白名单设置松弛/数值格式/空化模型并回读校验。
- `mcp__cfturbo__sim_mesh`：打开 Simerics GUI 首次自动建网格、保存并验证 `.sgrd` 与 include-SPRO。
- `mcp__cfturbo__sim_run`：在 GUI 网格上用 SimericsMP+ 后台求解并校验、解析结果。
- `mcp__cfturbo__sim_get_results`：读取网格或求解结果、残差与收敛/质量标志。
- `mcp__cfturbo__sim_set_operating_point`：在 GUI 网格副本上白名单修改流量/入口总压/转速并复用同一 SGrd，不改源项目。
- `mcp__cfturbo__sim_analyze`：对给定 job 做确定性统计；只有显式传 `history_job_ids` 才按真实迭代号合并这些阶段。只返回统计与机械/连续性事实，不输出收敛、稳定或授权 verdict。
- `mcp__cfturbo__pump_curve_run`：固定 SGrd 上按模型给定流量/迭代各运行一次，返回原始逐点指标和统计；不自动续算、不自动评价曲线。模型决定是否另行 `sim_continue`。
- `mcp__cfturbo__pump_npsh_run`：按模型给定 NPSHa 各运行一次、返回原始指标；不自动续算/选参考/给NPSH3阈值结论。显式给 `reference_npsha_m` 时才附带相对该实测参考点的低头算术值。
- `mcp__cfturbo__sim_continue`：从父求解最终 `.sres` 续算到更大的总迭代号，隔离保存新阶段并验证从父末次迭代+1接续；不自动等于数值收敛认证。

## 配置

在插件管理器中打开本插件的配置页，可以修改 Python 解释器、源码目录 `src`、MCP 状态目录、应用路径和超时。保存后 Host 撤销旧登记并重新登记，因此无需改 YAML，也无需重启 DSH。状态目录只由 MCP Server 写入；DSH 插件不读写其中的 SQLite。

默认路径针对当前开发机上的仓库和安装位置。移动仓库、换虚拟环境或换机器后请在表单中更新。

## CFturbo 执行前提

默认按需执行，不常驻终端。提交更新或导出后，从工具结果复制 `terminal_command`，在手动打开的 Windows Terminal 中运行；worker 处理完该作业后自动退出并关闭窗口：

```powershell
& '<repo>\scripts\terminal_worker.ps1' -StateDir '<stateDir>' -Once -ExitHost -CFTurboExe 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe'
```

空闲时 `env_preflight.terminal_bridge.status` 为 `on_demand`，`manual_command` 给出相同命令。该 PowerShell 进程直接调用 CFturbo；Python 子进程或 MCP 自动启动的 Windows Terminal 都会被许可证拒绝，因此不能全自动打开终端。提交的作业会等待你启动一次性 worker；默认最多等 120 秒。

## 尚未实现

工具只负责执行、测量和确定性计算；阈值、参考点、是否续算/停止、结果解释与性能结论全部由模型决定。旧阶段报告中的 `convergence_status`/`engineering_performance_claim`/`curve_status` 等是审计前的历史文本，当前工具不再生成，读取旧 job 时也会过滤这些字段。
