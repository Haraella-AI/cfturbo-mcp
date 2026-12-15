# CFturbo design control — DSH plugin

`@local/cfturbo-mcp-connection` 是 `cfturbo-mcp` 的本地连接插件，结构参考 `pumpvalve-kb/plugin`：

- Host `index.js` 固定 `ctx.mcpManager.register('cfturbo', {transport:'stdio',...})`，工具名因此稳定为 `mcp__cfturbo__*`。
- Client `client.js` 在插件行配置页编辑 Python、目录、应用路径和超时；保存后重登记连接。
- 不监听端口、不需要令牌、不复制业务代码到 JavaScript。

## 当前里程碑

当前为 Milestone 6：已实现 `env_preflight`、`job_get`、`job_cancel`，CFturbo 的 `cft_parameters`、`cft_apply_updates`、`cft_export_simerics`，以及 Simerics 的 `sim_inspect_case`、`sim_mesh`、`sim_set_operating_point`、`sim_run`、`sim_get_results`、`sim_analyze` 和 `pump_curve_run`。CFturbo 按需执行：提交作业后，在手动打开的 Windows Terminal 中运行工具结果给出的 `terminal_command`（`terminal_worker.ps1 -Once -ExitHost`），完成后终端自动关闭。Simerics 作业按状态目录内的资源锁串行执行，运行中取消会在 worker 的下一次控制检查生效。

## 配置与安装

开发期的默认路径在 `cordis.patch.yml`，当前机器可直接通过 DSH 插件管理安装本目录。发布时应打包为 `.tgz`，不要把本机路径当作可移植默认。

验证：

```powershell
node --test dsh-plugin/test/*.test.mjs
```
