# CFturbo design control — DSH plugin

`@local/cfturbo-mcp-connection` 是 `cfturbo-mcp` 的本地连接插件，结构参考 `pumpvalve-kb/plugin`：

- Host `index.js` 固定 `ctx.mcpManager.register('cfturbo', {transport:'stdio',...})`，工具名因此稳定为 `mcp__cfturbo__*`。
- Client `client.js` 在插件行配置页编辑 Python、目录、应用路径和超时；保存后重登记连接。
- 不监听端口、不需要令牌、不复制业务代码到 JavaScript。

## 当前里程碑

当前已连接 17 个 MCP 工具，包括 CFturbo 更新/导出、Simerics 网格/单次运行/续算/工况与求解设置、曲线、NPSH 扫描、原始结果分析和作业管理。CFturbo 按需执行：提交作业后，在手动打开的 Windows Terminal 中运行工具结果给出的 `terminal_command`（PowerShell 7.2+，`terminal_worker.ps1 -Once -ExitHost`），完成后终端自动关闭。Simerics 作业按状态目录内的资源锁串行执行，显式取消会在 worker 的下一次控制检查生效。

## 配置与安装

`cordis.patch.yml` 不携带本机路径，安装后必须在插件配置页填写能导入 `cfturbo_mcp` 的 Python 解释器（或通过 `CFTURBO_MCP_PYTHON` 等环境变量提供）。Python 解释器留空时插件不登记 MCP Server，并给出明确诊断；其余应用路径留空时交给 Python 侧的环境变量/候选路径解析。状态目录会在 Host 侧一次解析为绝对路径，避免作为 `cwd` 与 `--state-dir` 被重复解析。发布时可打包为 `.tgz`。

验证：

```powershell
node --test dsh-plugin/test/*.test.mjs
```
