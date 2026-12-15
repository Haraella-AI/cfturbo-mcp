# Milestone 3：按需、一次性、用后自动关闭的 CFturbo 终端

日期：2026-12-15

## 结论

已从“需要一直开着的 worker”改为**按需一次性 worker**：

- 空闲时没有常驻 PowerShell worker、没有 heartbeat、没有打开的终端。
- 提交 `cft_apply_updates` / `cft_export_simerics` 后，工具结果新增：
  - `terminal_mode: "on_demand"`
  - `terminal_command`：只处理当前待办请求的 PowerShell 命令
- 在**手动打开的 Windows Terminal** 中粘贴运行该命令，worker 只处理这一个作业，回执写回后调用 `[Environment]::Exit(0)`，PowerShell 退出、Windows Terminal 窗口自动关闭。
- `env_preflight.terminal_bridge.status` 空闲时为 `on_demand`（不再是 waiting for ready，也不要求常驻）；`manual_command` 与提交结果的命令一致。

一条实际返回的命令：

```powershell
& 'D:\Documents\Workspace\cfturbo-mcp\scripts\terminal_worker.ps1' -StateDir 'D:\Documents\Workspace\cfturbo-mcp\.runtime-dsh' -Once -ExitHost -CFTurboExe 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe'
```

## 为什么仍然需要用户打开终端，而不是 MCP 自动弹出

本轮专门测试了多种程序化打开临时终端的方案，均不能让本机 CFturbo 接受许可证上下文：

| 启动路径 | 结果 |
|---|---|
| 用户手动打开 Windows Terminal，提示符里执行脚本（包括一次性的 `-Once -ExitHost`） | **成功** |
| 之前已验证：Python worker 在终端内直接启动 CFturbo | `Fatal license error (#3/-101): No handle supplied to call` |
| MCP 后台 Python `Popen(wt.exe)` 新建可见 Windows Terminal，顶层 PowerShell 执行脚本 | 终端/PowerShell 可见并运行，但 CFturbo 报 #3/-101 |
| 上述自动窗口增加启动延迟并激活到前台再运行 | 仍报 #3/-101 |
| `wt.exe ... pwsh -NoExit -Command "& script ..."` 保持交互式 | 仍报 #3/-101 |
| `os.startfile(wt.exe, arguments=...)` / Windows ShellExecute 启动 | 仍报 #3/-101 |
| 生成 `.lnk` 经 Explorer 打开的方案 | 不能可靠启动目标进程，未作为产品路径 |

结论：许可证不只要求“有 PowerShell/有前台窗口”，还区分终端是由**用户交互操作打开**还是由后台 MCP 进程派生。继续用计划任务/注入键鼠等绕过既不可靠也不合适。因此产品把“打开终端并粘贴一条命令”保留为唯一人工步骤；不再错误宣传可全自动弹窗。该人工步骤只是执行期间需要，完成后窗口自动消失，没有常驻终端。

## 实现变化

- `scripts/terminal_worker.ps1`
  - 新增 `-Once`：从文件邮箱取一个待办请求（也可用 `-RequestId` 指定），处理后退出。
  - 新增 `-ExitHost`：一次性模式完成后调用 `[Environment]::Exit(0)`，让 Windows Terminal 自动关闭窗口。
  - 仍强制顶层 PowerShell 直接以 `ProcessStartInfo` 启动 CFturbo，继承终端控制台，不重定向 CFturbo stdout/stderr。
- `TerminalBroker`
  - 删除无效的自动启动器；空闲 `health()` 返回 `on_demand` 和 `manual_command`。
  - 提交时写请求，如果没有活 worker，最多等待用户启动一次性 worker；worker 出现后按其回执继续，超时或等待到期则作业失败并给出可执行命令。
  - 保留跨进程锁，同一时刻只允许一个 CFturbo 终端任务。
- `cft_apply_updates` / `cft_export_simerics` 的提交结果包含 `terminal_mode`、`terminal_command`。
- `env_preflight` 返回 on-demand 状态、命令和诚实的能力说明。
- README、插件提示/双语描述、架构文档都更新为先提交→复制命令→手动终端一次性执行→自动关闭。

## 真实 DSH 验收

测试前确认没有常驻 PowerShell worker、heartbeat 和 WindowsTerminal 窗口；`env_preflight.terminal_bridge.status == "on_demand"`。

### 1. 参数更新作业

- 调用 `cft_apply_updates`，得到 `job_de768dd1b81a99b2` 及 `terminal_command`。
- 用手动打开的 Windows Terminal 粘贴命令；终端日志显示 CFturbo 正常启动、不是许可证错误。
- 作业：queued → running → **succeeded/verified**。
- 请求 `design.flow_rate_m3h=540`；realized 同为 540.0，adjusted 为空，`cf_fturbo_batch_state=success`。
- terminal receipt duration 5,791 ms；created 03:07:05.208Z，finished 03:07:17.102Z（包含用户粘贴命令前的等待）。
- 输出 `updated.cft` 183,041 字节、`.cft-res` 680 字节，源文件不变；登记 5 个工件。
- 作业完成后 heartbeat 已删除、请求邮箱为空，Cua 的 WindowsTerminal 窗口列表为空（窗口自动关闭）。

### 2. Simerics 导出作业（确认不是只支持一次）

- 再次调用 `cft_export_simerics`（源是上一个作业的 `updated.cft`），得到 `job_a6e7b1fb428b7c77` 和新 `terminal_command`。
- 重新手动打开一个 Windows Terminal，粘贴第二条命令；没有启动任何常驻 worker。
- 作业 **succeeded/verified**；terminal duration 22,230 ms；created 03:07:26.568Z，finished 03:07:53.722Z。
- `.spro` 22,313 字节、`.sdsp` 1,151 字节、19 个 STL 共 23,573,496 字节，成功标记存在并登记全部工件。
- 完成后再次确认：无 heartbeat、无待办请求、无 WindowsTerminal 窗口、无 CFturbo 进程。

也就是说：每次需要 CFturbo 时才开终端，一个作业一次，完成自动关闭；更新和导出的连续两次独立按需执行均通过。

## 自动测试

- Python：**19 passed**（按需 health/manual_command、文件邮箱 receipt、整个 workflow 的 fake terminal 单元测试、stdio MCP 工具列表/调用、预检、SQLite/工件回归）。
- Node 插件：**7 passed**；PowerShell worker 语法检查通过（最终汇总前重新运行）。
- 真实手工验收：上述 DSH 两次 succeeded 作业与窗口自动关闭证据。

## 当前边界

- 用户需要在提交后（建议先提交再开终端）复制并粘贴 `terminal_command`。默认提交的作业最多等 120 秒让一次性 worker 出现；超过则失败为 `TERMINAL_UNAVAILABLE` 并提示命令。若终端先于作业打开，一次性 worker 最多等 20 秒请求，超时会自行退出。
- Simerics 自动适配器、曲线/NPSH、优化仍未实现。
- 运行中 `job_cancel` 仍只是协作请求，当前 worker 不中断在跑的 CFturbo；按需终端完成后自动退出是正常路径，提前关闭终端会导致作业失败而非假装成功。
