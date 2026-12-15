# CFturbo 设计控制

这个插件把本机 Python MCP 服务器 `cfturbo-mcp` 登记到 DSH 的 MCP 管理器，传输方式是 **stdio**。插件本身不含 CFD 逻辑，也不访问网络或保存访问令牌。

## 当前可用工具

- `mcp__cfturbo__env_preflight`：检查 Python/MCP 运行时、SQLite、状态目录，以及 CFturbo、SimericsMP+、SimericsMP 路径；同时返回能力标志。已实现的基础设施为 `true`，尚未实现的自动化适配器为 `false`。
- `mcp__cfturbo__job_get`：按作业 ID 读取 SQLite 中的状态、阶段、最近事件、工件引用与建议轮询间隔。
- `mcp__cfturbo__job_cancel`：取消排队作业；对运行中作业写入取消请求，由后续 worker 执行。
- `mcp__cfturbo__cft_parameters`：列出带单位的可更新设计点参数。
- `mcp__cfturbo__cft_apply_updates`：提交 CFturbo 设计点批处理更新作业；返回实际生效值、调整项和工件。
- `mcp__cfturbo__cft_export_simerics`：提交 Simerics 导出作业；校验成功日志与 `.spro/.sdsp/STL`。
- `mcp__cfturbo__sim_inspect_case`：检查 `.spro` 是待建网格导出物还是 GUI 保存的网格就绪项目。
- `mcp__cfturbo__sim_mesh`：打开 Simerics GUI 首次自动建网格、保存并验证 `.sgrd` 与 include-SPRO。
- `mcp__cfturbo__sim_run`：在 GUI 网格上用 SimericsMP+ 后台求解并校验、解析结果。
- `mcp__cfturbo__sim_get_results`：读取网格或求解结果、残差与收敛/质量标志。
- `mcp__cfturbo__sim_set_operating_point`：在 GUI 网格副本上白名单修改流量/入口总压/转速并复用同一 SGrd，不改源项目。
- `mcp__cfturbo__sim_analyze`：末段稳定性统计、残差趋势与质量守恒候选评估；不会将 smoke 自动宣称为工程收敛。
- `mcp__cfturbo__pump_curve_run`：同一固定 SGrd 上的多流量性能曲线实验；异步逐点运行并由 `sim_get_results` 返回汇总表/质量门控结果。

## 配置

在插件管理器中打开本插件的配置页，可以修改 Python 解释器、源码目录 `src`、MCP 状态目录，以及两个 Simerics 程序路径、线程数和超时。保存后 Host 撤销旧登记并重新登记，因此无需改 YAML，也无需重启 DSH。状态目录只由 MCP Server 写入；DSH 插件不读写其中的 SQLite。

默认路径针对当前开发机上的仓库和安装位置。移动仓库、换虚拟环境或换机器后请在表单中更新。

## CFturbo 执行前提

默认按需执行，不常驻终端。提交更新或导出后，从工具结果复制 `terminal_command`，在手动打开的 Windows Terminal 中运行；worker 处理完该作业后自动退出并关闭窗口：

```powershell
& '<repo>\scripts\terminal_worker.ps1' -StateDir '<stateDir>' -Once -ExitHost -CFTurboExe 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe'
```

空闲时 `env_preflight.terminal_bridge.status` 为 `on_demand`，`manual_command` 给出相同命令。该 PowerShell 进程直接调用 CFturbo；Python 子进程或 MCP 自动启动的 Windows Terminal 都会被许可证拒绝，因此不能全自动打开终端。提交的作业会等待你启动一次性 worker；默认最多等 120 秒。

## 尚未实现

曲线/NPSH、基线认证和优化循环属于后续里程碑。小迭代数运行会明确标为 smoke，不是工程性能结论。
