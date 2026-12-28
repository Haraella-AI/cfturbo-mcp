# CFturbo MCP — DSH 插件

`@local/cfturbo-mcp-connection` 把本地 Python `cfturbo-mcp` stdio 服务接入 DSH，形态参考
`@local/designcenter-mcp`：

- bundle 的 `cordis.patch.yml` 只插入 `cfturbo-mcp` 一行，由插件自己在 Host 中调用
  `ctx.mcpManager.register('cfturbo', entry)` 持有连接，工具名稳定为 `mcp__cfturbo__*`。
- 插件用官方 `ctx.connectorAccounts` 在插件页显示实时连接状态与「重新连接」操作。
- 插件通过 `ctx.cfturbo` 向后续自研工具提供 `status()`、`listTools()`、`callTool()`。
- 插件运行时固定使用 `<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env`：首次安装/启用时自动用
  DSH 自带 Python 创建，并把父项目 `cfturbo-mcp` 安装进去；MCP 状态目录固定为
  `<DSH_HOME>/dsh-runtimes/cfturbo-mcp`（默认 `~/.dsh/dsh-runtimes/cfturbo-mcp`），
  首次启用时自动创建。
- Client 通过 `ctx.configForms.get('cfturbo-mcp')` 读取和保存 Host 配置，把连接设置渲染在
  插件页的 `plugins.bundle.settings` 区域；不注册逐工具开关，也不再注册旧的
  `plugins.row.config`。
- 不监听端口、不需要令牌、不复制 CFD 业务代码到 JavaScript；所有工程操作仍在 Python MCP
  Server 中执行。

## 当前能力

当前已连接并暴露 **23 个** MCP 工具：环境预检与只读窗口/截图、持久化作业查询与取消、不可变
设计谱系与 CFturbo 参数更新/导出、Simerics 算例检查与手工 GUI 网格登记、工况/求解设置、
后台求解/续算、结果读取/分析，以及固定网格多流量曲线和 NPSH 压力点实验。完整清单见
[docs/DETAIL.md](docs/DETAIL.md)。

## 连接与配置

Host Config 全部字段都是 `volatile`，由插件页通过 `configForms` 直接编辑，保存后经
`loader/volatile-update` 立即生效：

| 字段 | 默认值 | 说明 |
|---|---|---|
| `cfturboExe` | `CFTURBO_MCP_CFTURBO_EXE` 或 Program Files 候选 | CFturbo 可执行文件 |
| `simericsPlusExe` | `CFTURBO_MCP_SIMERICS_PLUS_EXE` 或 Program Files 候选 | SimericsMP+ 可执行文件 |
| `simericsMpExe` | `CFTURBO_MCP_SIMERICS_MP_EXE` 或 Program Files 候选 | 非 Plus 兼容性探测路径 |
| `startupTimeoutMs` | `30000` | 启动与初始工具发现超时，1000–600000 毫秒 |
| `toolCallTimeoutMs` | `60000` | 单次工具调用超时，1000–3600000 毫秒 |
| `logLevel` | `INFO` | `DEBUG`、`INFO`、`WARNING`、`ERROR` 或 `CRITICAL` |

`pythonExe`、`serverRoot`、`stateDir` 与旧的 `tools` 开关字段均已从 Host Config schema 删除；
旧 profile 中若还保留同名配置会被忽略。所有已注册的 `mcp__cfturbo__*` 工具直接暴露给模型
与 `ctx.cfturbo`。

运行时由 [src/runtime.js](src/runtime.js) 自动管理：

- Python 解释器：`<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env/Scripts/python.exe`（Windows）或
  `<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env/bin/python`；Windows 上若同目录存在 `pythonw.exe`，
  登记与后台 worker 会优先使用它，避免控制台窗口。
- 首次启用/安装时，使用 DSH 自带 `dsh-primary-runtime` 的 Python 创建 `env`；若 DSH
  Python 的 `ensurepip` 不可用，则回退为 `--without-pip --system-site-packages`。随后用
  `uv pip install -e <项目根>`（找不到 uv 时回退 pip）把 `cfturbo_mcp` 安装进 `env`，
  并验证 `import cfturbo_mcp`。Windows 上若该运行环境存在 Low 完整性标签，还会用 `icacls`
  把 `env` 递归提升到 Medium，确保 MCP Python 能写入 `.dsh` 状态目录。如果 `env`
  或依赖缺失，下次启用会再次补齐。
- 状态目录：`DSH_HOME`（未设置时 `~/.dsh`）下的 `dsh-runtimes/cfturbo-mcp`；Host 在加载时
  递归创建，并同时作为 MCP 的 `--state-dir` 与 `cwd`。SQLite、作业和工件保存在该目录。
- 插件必须从仓库的 `dsh-plugin/` 目录安装，以便自动定位父目录的 `pyproject.toml` 与
  Python 项目源码。

Config schema 使用 `@deepseek-ai/schemastery`（在 `dependencies` 中声明），只校验应用路径、
超时和日志级别；超时或日志级别的无效值在加载时被拒绝，不会静默改成另一种连接。应用路径
允许留空，由 Python 侧环境变量/默认值解析。

## 插件页

插件页「设置」标签页前台按顺序显示：

1. **连接状态区**：由 Host 通过 `ctx.connectorAccounts` 注册（与 Designcenter 插件同一套
   官方区域），显示已连接/连接中/未连接/不可用、已加载工具数量与失败原因。操作按钮通过
   `ctx.mcpManager.restart('cfturbo')` 重启同一个 managed server，不会创建第二条连接。
2. **连接设置**：CFturbo、SimericsMP+、SimericsMP 三个应用路径、两个超时与日志级别。
   路径字段与日志级别各占一整行，两个超时字段并排。保存后 Host 用新参数重建 MCP 注册；
   保存按钮与「未保存的修改」状态位于底部粘性操作栏。

页面使用插件自带的受控控件与 DSH 主题 token；字段左对齐标签与圆形信息图标，覆盖时显示
「已覆盖」徽标与重置按钮。页面只读写 Host 投影的配置表单，不直接触碰连接细节或执行 Python。

### 连接状态映射

状态来自 `ctx.mcpManager.list()` 中的 `cfturbo` 条目，并订阅 `mcp-manager/status`：

| MCP 管理器状态 | 区域展示 | 可用操作 |
|---|---|---|
| `connected` | 已连接，显示已加载工具数量 | 重新连接 |
| `connecting` / `reconnecting` | 连接中 | 无 |
| `closed`、`failed`（`gave-up` / `reconnect-disabled`） | 未连接 | 连接 |
| `failed`（`load`）、`waiting-authorization` | 不可用，附失败原因 | 按状态显示重试 |
| `waiting-credentials` | 不可用，附失败原因 | 无按钮 |
| `failed`（`cleanup` / `unclosed-generation`）、`disabled` | 不可用，提示重启 DSH 或已停用 | 无 |

## 自研工具接口

其他插件可声明 `inject: ['cfturbo']`，通过 `ctx.cfturbo.callTool()` 复用已经登记的
`mcp__cfturbo__*` 工具和 DSH 的策略/审批/取消链路：

```js
const result = await ctx.cfturbo.callTool(
  'env_preflight',
  {},
  { agent: exec.agent, signal: exec.signal },
)
```

`listTools(scope?)` 返回当前可见的 `mcp__cfturbo__*` 工具及输入结构；`callTool()` 通过
`ctx.tools.execute()` 发起独立的程序化 root 调用，不是嵌套工具调用，不会以嵌套
`tool/call`/`tool/result` 写入 Session；结果由外层原生工具返回。接口约定见
[types/index.d.ts](types/index.d.ts)。

## 本地校验

在插件目录安装依赖后测试。此机器没有在 PATH 中提供 `node`，可直接使用运行中的 Electron Node；
测试不启动子进程，避免当前 DSH 沙箱对测试运行器 `spawn` 的限制：

```powershell
pnpm install
$env:ELECTRON_RUN_AS_NODE = '1'
& $env:DSH_NODE_EXECUTABLE test/run.mjs
```

50 项 Node 测试覆盖配置与默认值、运行时路径布局（
`.dsh/dsh-runtimes/cfturbo-mcp/env` 与状态目录）、`mcpManager.register` 入参、volatile 热更新与失败回滚、
`ctx.cfturbo` 服务、连接状态映射与重连、包清单与 locale 文案，以及 Client 的
`plugins.bundle.settings` 注册、`configForms` 读写、字段布局、校验、稀疏覆盖保存和恢复默认。

## 运行态验证结果

2026-12-28 在本机 DSH `0.4.0-rc.1`、`desktop` profile 上复核：

- `@local/cfturbo-mcp-connection` `0.4.0` 重新安装后返回 `application: applied`，无警告。
- 卸载插件后删除 `~/.dsh/dsh-runtimes/cfturbo-mcp/env` 与
  `~/.dsh/dsh-runtimes/cfturbo-mcp` 状态目录，重新安装时插件自动重新创建 `env`、安装
  `cfturbo_mcp` 并创建状态目录；无需填写 Python 或目录配置。
- Host Config schema 只投影应用路径、超时与日志级别，不再包含 `pythonExe`、`serverRoot`、
  `stateDir` 或 `tools`；字段均为 `x-cordis.volatile: true`。
- Client slot：`plugins.bundle.settings` 中 `cfturbo-mcp-settings` 为 active；
  `plugins.bundle.config` 中 `@local/cfturbo-mcp-connection`（官方连接器状态区）为 active；
  旧 `plugins.row.config` 已无本插件占用项。
- 插件页实际显示 `v0.4.0`、已连接徽标、上游 23 个工具与连接设置，不显示工具开关区；
  模型工具列表出现 23 个 `mcp__cfturbo__*` 工具，`mcp__cfturbo__env_preflight` 返回
  `overall: ready`。
- 已在浅色主题下检查设置区、连接状态区和字段布局；页面仅使用 DSH 主题 token。深色主题
  未单独截图验收。
- `ctx.cfturbo` 的 `status/listTools/callTool` 调用链与错误映射由 Node 测试覆盖；未另装一个
  原生工具插件做运行态调用。

## 安装与兼容性

- 包名保持 `@local/cfturbo-mcp-connection`，row id 保持 `cfturbo-mcp`，server name 保持
  `cfturbo`；因此已有 profile 的插件行和模型工具名不需要改。profile 中若还留有旧的
  `pythonExe`、`serverRoot`、`stateDir` 或 `tools` 配置项会被忽略，可手动清理。
- DSH 兼容范围声明为 `^0.4.0-rc.1`；使用 `ctx.mcpManager`、`ctx.tools`、
  `ctx.connectorAccounts`（可选注入）、`ctx.provide`、`plugins.bundle.settings`、
  `ctx.configForms`、`ctx.locale` 与 `loader/volatile-update`。
- 在 **Plugins** 中安装或更新时，目标是本目录 `dsh-plugin/`，不是仓库根目录。
- 保存连接参数会重建 MCP 注册，短暂撤回并重新挂载工具。
