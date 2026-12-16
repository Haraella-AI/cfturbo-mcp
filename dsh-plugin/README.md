# CFturbo design control — DSH plugin

`@local/cfturbo-mcp-connection` 是 `cfturbo-mcp` 的本地连接插件，结构参考 `pumpvalve-kb/plugin`：

- Host `index.js` 固定 `ctx.mcpManager.register('cfturbo', {transport:'stdio',...})`，工具名因此稳定为 `mcp__cfturbo__*`。
- Client `client.js` 在插件行配置页编辑 Python、目录、应用路径和超时；保存后重登记连接。
- 不监听端口、不需要令牌、不复制业务代码到 JavaScript。

## 当前能力

当前已连接 **23 个** MCP 工具：环境预检与只读窗口/截图、持久化作业查询与取消、不可变设计谱系与 CFturbo 参数更新/导出、Simerics 算例检查与手工 GUI 网格登记、工况/求解设置、后台求解/续算、结果读取/分析，以及固定网格多流量曲线和 NPSH 压力点实验。完整清单见 [docs/DETAIL.md](docs/DETAIL.md)。

- CFturbo 按需执行：提交更新或导出后工具立即返回 `job_id` 与 `terminal_command`，在手动打开的 Windows Terminal 中运行该命令（PowerShell 7.2+，`terminal_worker.ps1 -Once -ExitHost`），完成后终端自动关闭；结果通过 `job_get` 获取。
- Simerics 作业按状态目录内的资源锁串行执行，显式取消会在 worker 的下一次控制检查生效。长作业工具只返回提交回执，通过 `job_get` 轮询，再用 `sim_get_results` 获取结果。
- **首次 GUI 建网格需用户手工完成**：`sim_prepare_case` 留下来源基线后，用户在 SimericsMP+ GUI 中打开快照并手工建网格、保存；`sim_adopt_gui_mesh` 只验证文件、复制并登记哈希绑定，不启动或控制 GUI。旧的 `sim_mesh` 自动 GUI 工具已移除，不在当前 23 个工具中。
- 工具只返回执行、测量与确定性统计事实，**不产生收敛、网格质量、曲线可用性或工程性能 verdict**；阈值、参考点、是否续算和工程解释由模型决定。

## 配置与安装

`cordis.patch.yml` 不携带本机路径，安装后在插件配置页填写能导入 `cfturbo_mcp` 的 Python 解释器（或通过 `CFTURBO_MCP_PYTHON` 提供）。Windows 上配置 `python.exe` 即可：若同目录存在 `pythonw.exe`，插件会自动用它以无控制台方式启动 MCP Server，后台 worker 也使用同样的解释器选择；同目录没有 `pythonw.exe` 时回退到 `python.exe`。`pythonw.exe` 仍通过重定向的 stdin/stdout 传输 MCP stdio。Python 解释器留空时插件不登记 MCP Server，并给出明确诊断；其余应用路径留空时交给 Python 侧的环境变量/候选路径解析。

`stateDir` 默认与 Python `cfturbo_mcp.config` 一致：`CFTURBO_MCP_STATE_DIR` → Windows `%LOCALAPPDATA%\cfturbo-mcp` → `~/.cfturbo-mcp`。Host 侧会把配置值展开并一次解析为绝对路径，避免作为 `cwd` 与 `--state-dir` 被重复解析；空串或 `null` 回退到默认值。超时范围：启动 1000–600000 ms、工具调用 1000–3600000 ms；空串、`null` 或无效值使用默认值（30000 / 60000），有效数值夹到范围内，Config schema 与客户端表单一致。发布时可打包为 `.tgz`。

验证：

```powershell
node --test dsh-plugin/test/*.test.mjs
```

若该环境下测试运行器因 `spawn EPERM` 无法启动子进程，可直接运行等价断言：

```powershell
node dsh-plugin/test/entry.test.mjs
```
