# cfturbo-mcp

CFturbo → SimericsMP 泵设计、仿真与优化闭环的 MCP Server 和 DSH 连接插件。

当前进度：**Milestone 3（按需一次性 CFturbo 终端）**。已提供：

- Python `cfturbo-mcp` MCP Server：stdio 传输，命名空间在 DSH 中为 `mcp__cfturbo__*`；
- `env_preflight`：运行环境、应用路径、存储、终端 worker 和能力标志诊断；
- `job_get` / `job_cancel`：SQLite 持久化作业查询与取消请求；
- content-addressed 工件库；
- DSH Host/Client 插件和图形配置页。
- `cft_parameters`：带显式单位的可写设计点参数目录；
- `cft_apply_updates`：异步 CFturbo 批处理更新，返回实际生效值、调整项和 `.cft` 工件；
- `cft_export_simerics`：异步 Simerics 导出，检查成功标记、`.spro/.sdsp/STL` 并登记工件。

**默认不需要常驻终端。** 没有 CFturbo 作业时没有 worker/终端；提交更新或导出后，工具返回值中的 `terminal_command` 就是本次要执行的命令。打开一个 Windows Terminal，粘贴并执行，worker 只处理这一个作业，完成后 PowerShell 退出、窗口自动关闭。`env_preflight` 在空闲时返回 `terminal_bridge.status=on_demand` 和同一条 `manual_command`。

```powershell
& 'D:\Documents\Workspace\cfturbo-mcp\scripts\terminal_worker.ps1' `
  -StateDir 'D:\Documents\Workspace\cfturbo-mcp\.runtime-dsh' `
  -Once -ExitHost `
  -CFTurboExe 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe'
```

该命令由顶层 PowerShell 直接启动 CFturbo；Python 子进程或后台程序自动创建的 Windows Terminal 都会被本机 CFturbo 许可证拒绝（`Fatal license error (#3/-101)`）。因此打开终端这一步仍需用户手动执行，但不必保持终端开启。MCP 提交后台 worker 后会等待这个一次性 worker 出现；更新默认等 120 秒、导出等 120 秒（可随命令的 `timeout_s` 调整）。超过等待期作业失败并提示命令。Simerics 自动化适配器尚未实现，相关能力返回 `false`。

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
