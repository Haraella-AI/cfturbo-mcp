# Milestone 4：Simerics 最小真实纵向闭环

日期：2026-12-15

## 已打通的链路

```text
CFturbo 更新（0.15 m³/s）→ CFturbo 导出 Simerics（22 个工件）
  → sim_inspect_case：needs_gui_first_mesh，3 个 general mesh，19 STL
  → sim_mesh（detached job）：隔离复制 .spro + .sdsp + 19 STL
       → SimericsMP+.exe GUI 打开，自动建立 Impeller/PipeIn/Volute 首个体网格
       → CPU 空闲窗口后程序发送 Ctrl+S
       → 验证 SPRO 改写为 <include file="input.sgrd"/>，SGrd > 10 MB
       → 关闭 GUI
  → sim_run（detached job）：新运行目录只复制 GUI 保存的 SPRO + SGrd，不放 STL
       → 只改 share 模块 iteration/save_result_interval=10
       → SimericsMP+.exe -run input.spro，后台求解
       → 联合校验 .out、空 stderr、10 行积分量表、残差/指标解析
  → sim_get_results：返回真实机械完成结果与明确的 smoke/非收敛标记
```

新增 4 个 MCP 工具，DSH 共 10 个：`sim_inspect_case`、`sim_mesh`、`sim_run`、`sim_get_results`。

## 真实 DSH 验收

### 输入与首次 GUI 网格

- 输入：`job_a6e7b1fb428b7c77/work/input.spro`（由更新后的流量 0.15 m³/s CFturbo 项目导出）。
- 原始导出 SHA-256 `97a4fece…2d1f`，22,313 字节，`vflow_out=0.15`、`pt_in=200000`、`Omega2=3580`、`rho=998.2`、`mu=0.0009982`。
- `sim_inspect_case`：`needs_gui_first_mesh=true`、`general_mesh_builds=3`、`stl_count=19`、无缺失 STL、含 MGI 定义。
- 产品作业 `job_ae389e2f1a683bf9`：**succeeded**。
  - worker 启动真实 SimericsMP+ GUI，自动建网格约 57 秒；程序等待标题进入项目窗口且 CPU 连续静默后发送 Ctrl+S。
  - 改写后的 include-SPRO `e71834ec…b154`，14,049 字节；新 SGrd 34,619,140 字节，SHA-256 `6e81de0a…1b2f`。
  - 关键验收是随后后台 `-run` 的 **stderr 0 字节**；没有把 GUI 自动执行时的瞬态日志当成最终求解成功。
  - GUI 自身 stderr 确实记录了建网格内部尝试的 MGI01/MGI02 FATAL（332 字节，工件保留），但保存的 SGrd 被 CLI 干净加载。`gui_diagnostics` 字段会返回这些行并注明最终判据。
  - `geometry_sha256=8f66a570…a0e`，由 19 个 STL 名称+内容哈希计算；保存了 SGrd、改写 SPRO、GUI 日志工件。
  - 完成后 GUI 进程被优雅关闭，无残留 Simerics 进程。

### 后台真实求解

- 产品作业 `job_862d0c0e856acb9e`：**succeeded/verified**。
- 输入是上一步 GUI 保存的 `case_spro`；后台实际运行 `SimericsMP+.exe -run input.spro` 27.45 秒（脚本阻塞墙钟，含启动/写结果）；求解器自报稳态计算 13.841 s × 11.6 CPU。
- `.out` 确认 `Simerics MP+ 6.1.2`、746,555 cells、2,615,514 faces、10 次迭代且 `Steady simulation total time …` 正常结束。
- `.sres` 约 59.6 MB、积分量表 89 列 ×10 行、`input_points.txt` 已生成；全部登记为工件。
- **stderr 0 字节，无 MGI/turbopost FATAL/ERROR**。唯一 WARNING 是 `Not enought cores available, thread pinning is disabled.`（线程亲和性提示，不是物理/网格错误；原样保存在 warnings）。
- 最后迭代（10）真实返回值：

| 指标 | 值 |
|---|---:|
| `userdef.H` | 56.8155 m |
| `userdef.Eff_tt` | 0.240721 |
| `userdef.Torque2` | 924.738 N·m |
| `userdef.PC2` | 346,681 W |
| `userdef.v` | 0.15 m³/s |
| `userdef.m` | 149.444 kg/s |
| `userdef.mImbalance2` | 0.213442（约 21.3%） |

这些是**真实但仅 10 次迭代的 smoke 数值，不是设计性能结论**：效率远未稳定、质量不平衡大、残差仍高。工具返回 `convergence_status="smoke_only_not_converged"`、`quality_flags=["too_few_iterations_for_performance","mass_imbalance_above_one_percent"]`、`engineering_performance_claim="not_authorized"`。这防止把机械跑通误用为收敛结果。

该新算例流量 0.15 m³/s 与原 0.145 m³/s 收敛基线不同，因此不要求末端数值等于旧基线。旧基线用来回归解析器：单测验证原第 672 步最终 H=162.775 m、Eff_tt=0.870594、Torque=708.133 N·m、PC2=265477 W、q=0.145 全部精确读出；续算首迭代 501/末 672、172 行积分表、提前停止状态也能识别。

## 实现摘要

- `adapters/simerics/case.py`：SPRO 只读检查，区分 `needs_gui_first_mesh` / `mesh_ready_gui_saved`，检查 STL/include 是否存在、模块/迭代、设计表达式与几何 SHA-256。
- `adapters/simerics/mesh_gui.py`：通过 Win32 启动可见 GUI、定位项目窗口、采样进程 CPU 至建网格空闲、发送 Ctrl+S、等待改写 SPRO+SGrd 稳定、优雅关闭；仅允许 fresh export 状态，不手写/修复网格。
- `adapters/simerics/runner.py`：仅允许网格就绪项目；复制隔离由应用层做，后台 CLI `CREATE_NO_WINDOW`，超时终止；设置迭代/保存间隔。
- `adapters/simerics/results.py`：解析 `.out` 版本、cell/face、迭代区间、各残差、完成标记与错误/警告，解析积分量表并联合判据；不信任退出码或“有结果文件”。
- `application/simerics.py` + `mcp_server/tools/simerics.py`：4 个工具、持久化 job、工件登记与结果读取。
- `env_preflight.capabilities`：`simerics.gui_mesh=true`、`simerics.run=true`；`baseline`/`optimization` 仍为 false，所以 overall 仍为 degraded。CFturbo 按需手动终端方式不变。

## 测试与证据

- Python：**24 passed**（在原 19 项上增加 fresh export、include/control rewrite、baseline/continuation 黄金结果、非空 MGI stderr 拒绝）。
- Node 插件：7 passed（最终检查）。
- 小型证据：`validation/evidence/milestone4-simerics/`（真实 `.out`、积分量表、points、空 stderr、GUI stderr、保存后的 SPRO、机器可读 live-summary）。
- 大型 SGrd/SRes 留在被忽略的 `.runtime-dsh/jobs/.../work` 并已登记内容寻址工件；不复制进仓库证据目录。

## 下一步边界

- 本次最小闭环只验证单工况、单网格、后台真实求解与结果解析，不包含收敛认证。正式工程筛选应使用默认 `iterations=500`，必要时续算并用稳定性/守恒判据复核；不能把本次 10 步数值用于设计比较。
- 下一步可做 `sim_set_operating_point`/`sim_set_solver`（修改边界/迭代/松弛等白名单）、续算、质量/收敛报告，再进入多工况曲线/NPSH 和优化。
