# Milestone 2：CFturbo 交互终端与首批真实工具

日期：2026-12-15

> 历史记录：本阶段用常驻终端 worker 完成首个真实验收。Milestone 3 已改成按需一次性 worker；当前使用方式见 `README.md` / `docs/milestone-3.md`。

## 已交付的纵向切片

本阶段把 Milestone 1 的持久化骨架接到了真实 CFturbo：

```text
DSH mcp__cfturbo__cft_apply_updates / cft_export_simerics
  → 写 SQLite(tool_call 立即返回 job_id)
  → JobLauncher 启动 detached Python worker
  → application.CfturboDesignService
      生成隔离作业目录、.cft-batch / 复制源 .cft
  → TerminalBroker 把白名单请求写入文件邮箱 runtime/terminal/requests
  → 顶层 PowerShell 进程中的 scripts/terminal_worker.ps1
      直接启动 CFturbo.exe 并保持交互控制台句柄
  → 写响应回执
  → detached worker 校验日志/结果/产物
  → job succeeded/failed + 不可变工件引用
```

## 新增工具与参数

- `cft_parameters`：列出单位显式、经 CFturbo 2026.2 实测的参数。
  - `design.flow_rate_m3s` → `DesignPoint_Pump/QFlow`（内部 m³/s）
  - `design.flow_rate_m3h` → 同一元素，API 单位 m³/h，自动除以 3600
  - `design.head_m` → `DesignPoint_Pump/Head`（m）
- `cft_apply_updates(source_cft, updates, timeout_s)`：
  - 只接受绝对路径的现有 `.cft`；复制到 `<stateDir>/jobs/<job_id>/work/input.cft`，不改原件。
  - 生成最小 `.cft-batch`，`.cft-res` 由 CFturbo 产生。
  - 以 `<BatchAction Name="Save"><State>success</State>` + 输出文件存在作为成功必要条件。
  - 返回 request 与实际 realized（按调用单位）；自动校正进入 `adjusted`；不把请求值冒充实际值。
- `cft_export_simerics(source_cft, timeout_s)`：
  - 通过官方 `CFturbo.exe -batch input.cft -export Simerics -verbose -log ...`。
  - 检查日志 `Export completed successfully!`，再检查非空 `.spro`、`.sdsp`、STL 集合。
  - 返回目录、文件数/大小，并把 `.spro/.sdsp/全部STL/源.cft` 登记为工件。
- 原有 `env_preflight` 增报 `terminal_bridge` 和 `powershell-windows-terminal` host；`cfturbo.batch=true` 仅在适配器已实现后为真（实际运行仍要求 terminal ready）。

## 重要发现：许可证要求顶层 PowerShell 直接启动

实测链路：

| 启动方式 | 结果 |
|---|---|
| harness 非交互 pwsh 直接启动 CFturbo | 失败/许可证上下文不可用 |
| 在 Windows Terminal 的 PowerShell 提示符直接 `& CFturbo.exe ...` | 成功 |
| 终端内 `python.exe -m terminal-worker` → `subprocess.Popen(CFturbo)`（即使继承控制台、不重定向） | CFturbo 弹 `Fatal license error (#3/-101): No handle supplied to call`，挂起 |
| 上述 Python → 新 `pwsh -EncodedCommand` → CFturbo | 同样许可证错误 |
| **终端顶层 PowerShell 执行 `scripts/terminal_worker.ps1`，脚本用 ProcessStartInfo 直接启动 CFturbo** | **成功完成真实更新与导出** |

因此最终 worker 是 **PowerShell 脚本**，不是 Python。它运行在终端本身的顶层 PowerShell 进程（`$PID` 即该进程）中，CFturbo 是它的直接子进程，且**不重定向 stdout/stderr**。CFturbo verbose 输出直接显示在终端里，审计信息同时由 `-log` / 默认 batch log 写入作业目录。此前删除的 Python `terminal_worker.py` 不再作为产品入口。

IPC 最终采用 `<stateDir>/runtime/terminal` 的原子文件邮箱（requests/responses/worker heartbeat），没有端口/网络/令牌。worker 校验：

- kind 只能是 `cfturbo.batch_update` 或 `cfturbo.export`；
- working_dir 必须位于 `<stateDir>/jobs` 下且存在；
- 文件名必须是无目录的纯文件名且后缀匹配；
- timeout 1–900 秒；超时杀死自己的 CFturbo 进程树。

worker 每约 0.1–0.25 秒写 heartbeat；读取者可能短暂占用 `worker.json`，已为心跳覆盖失败加容错重试，不再造成 worker 退出。

## 实时 DSH 验收

通过 DSH 已安装插件，真实工具调用结果：

1. **成功更新 A：按 m³/h**
   - `cft_apply_updates(source_cp31, {"design.flow_rate_m3h": 540})`
   - job `job_cd6a89dcaedc8c5c`：queued → running → **succeeded/verified**
   - 源 SHA-256 `fa171010…59cd`，源文件保持不变。
   - 输出 `updated.cft` SHA-256 `b02697d5…77c59`，大小 183,041 字节。
   - 原始 `.cft` 中 `QFlow` 由 `0.145` 变 `0.15`，`nRot` 不变 `59.6666…`，`Head` 不变 152。
   - `.cft-res` 有 `State=success`；realized `design.flow_rate_m3h=540.0`，adjusted 为空。
   - CFturbo 进程耗时（worker receipt）约 6.2 秒；总 job 约 6.9 秒。
   - 工件：source.cft、updated.cft、.cft-res、cf-turbo-cli.log、update.log。
2. **成功更新 B：按 m³/s 并同时给 head**
   - `cft_apply_updates(source_cp31, {"design.flow_rate_m3s":0.15,"design.head_m":152})`
   - job `job_cdf26ad8af8eb2e2` succeeded；realized 两个值精确等于请求值。
3. **成功从更新后的 CFturbo 项目导出 Simerics**
   - `cft_export_simerics(job_cd6…/work/updated.cft)`
   - job `job_faca8c62fef32996`：succeeded/verified。
   - Terminal receipt 22,050 ms；输出 `.spro` 22,313 字节、`.sdsp` 1,151 字节、**19 个 STL 共 23,573,496 字节**。
   - 日志包含 `Export completed successfully!`；已读取导出的 `.spro`，表达式为 `vflow_out = 0.15`、`pt_in = 200000`、`Omega2 = 3580`，确认更新后的设计已传入 Simerics 配置。
   - 22 个工件全部复制到内容寻址库并记录哈希。
4. `env_preflight` 在 worker 存活时返回 `terminal_bridge.status=ready`、`capabilities.cfturbo.batch=true`、主机 `powershell-windows-terminal`；DSH 工具 list 已更新为 6 个。

真实运行证据（小型文本/哈希摘要）保留在 `validation/evidence/milestone2-live/`：两次 `.cft-res`、导出 CLI 日志、导出 `.spro`、`live-summary.json`。完整 `*.sgrd/*.sres/*.stl` 等大文件不复制进 evidence。

## 失败尝试的保留

`.runtime-dsh/mcp.sqlite3` 中还保留了早期 deliberately failed 实验：

- `job_eb601…`、`job_bfba…`、`job_bc7cb…`：Python worker 启动 CFturbo 触发许可证弹窗，进程无法完成，作业按校验规则失败（不会误报成功）。

它们不是验收结果，只用于说明失败可追踪。失败记录会保持 `failed` 且 `next_poll_ms=null`。真正验收使用上述 succeeded 作业。

## 测试

- Python：**18 passed**。
  - 单位别名/冲突/非正数/未知参数；
  - batch XML 的内部 m³/s、`.cft-res` 实际值解析；
- 文件邮箱缺失/stale worker、请求/回执、退出码异常仅作为诊断；
  - fake worker 端到端：更新、实际值调整、原始文件保护、导出成功与缺少成功标记失败；
  - 真实 MCP stdio 子进程 initialize/list tools/call；
  - SQLite/工件库回归。
- DSH 插件 Node：**7 passed**，PowerShell worker 通过 Parser 语法检查；真实 DSH/terminal 验收见上。

## 当前边界与下一步

- 参数目前仅 3 个设计点语义项（对应 2 个 CFturbo 元素），没有叶轮角度、直径、蜗壳等几何参数；后续按 golden 参数契约逐步加，工具 schema 不需要变（`cft_parameters` 会列出）。
- `cft_export_simerics` 已验证生成物完整，但尚未由 Simerics 读取/建网格；属于下一阶段。
- start terminal worker 目前需用户在可见 Windows Terminal 中运行脚本；MCP 不会也不应绕过交互终端上下文自行启动 CFturbo。
- running job 的 `job_cancel` 仍只是设置协作取消请求；当前 CFturbo PowerShell worker 尚未在运行中检查取消文件。要用于可取消长任务前需实现。
- 下一步进入 Simerics 适配器：解析/校验 `.spro`、GUI 首次建网格（MGI 修复）、后台 `SimericsMP+.exe -run`、收敛/积分解析，并把能力标志逐项从 false 改为实测 true。
