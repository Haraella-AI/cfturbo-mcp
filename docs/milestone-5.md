# Milestone 5：工况派生、稳定性分析与流量变更真实回归

日期：2026-12-15

## 新增 2 个工具（DSH 共 12 个）

### `sim_set_operating_point`（同步、快速）

- 输入必须是 GUI 保存且 SGrd 存在的 `mesh_ready_gui_saved` SPRO。
- 白名单 API：
  - `flow_rate_m3s` → `vflow_out`
  - `flow_rate_m3h` → 同一表达式，自动 ÷3600；两个流量别名同时给会拒绝
  - `inlet_total_pressure_pa` → `pt_in`
  - `rotational_speed_rpm` → `Omega2`
- 仅替换 `expressions` 中独占一行的简单赋值，不碰 `plot.*` 或复杂公式；验证每个表达式恰好命中一次。
- 输出到独立 `<stateDir>/derived/<derived_id>/`，复制 SPRO + SGrd；不修改源 SPRO/SGrd，不重跑 CFturbo，不重建网格。
- 返回派生 `case_spro`、请求/实际表达式值、SGrd SHA-256、SPRO SHA-256，可直接交给 `sim_run`。
- 边界：只用于几何/网格不变的工况变化；若改几何必须重新 CFturbo 设计 + 导出 + GUI `sim_mesh`，不能复用这个 SGrd。

### `sim_analyze`（同步、读取历史）

- 输入必须是已成功的 `sim_run` job；`recent_window` 默认 20（2–500）。
- 用积分量表末 N 行计算真实历史统计：均值、**样本标准差**、相对标准差百分比、最小/最大。
- 核心稳定性列：扬程、总-总效率、转矩、轴功率；相对标准差上限当前均设 0.05%（这是审查门槛，不是求解器认证）。
- 返回首/末残差、最后界面质量不平衡、警告/错误和质量标志。
- 状态是保守的证据分类：
  - 机械无效 → `mechanically_invalid`
  - <50 步 → `smoke_only_not_converged`，`engineering_performance_claim=not_authorized`
  - 尾段波动超阈值 → `unstable_tail`
  - 尾部稳定 + 质量守恒 + 提前停止 → `stable_early_stop_candidate`，仅 `requires_engineering_review`
  - 达迭代上限但尾稳守恒 → `stable_at_iteration_limit`，仍需审查
- 不会自动宣告工程收敛或性能保证；网格无关性/试验标定仍不在工具能力内。

## 真实 DSH 回归

### 已有 10 步求解的稳定性分析

对 Milestone 4 的真实 `job_862d0c0e856acb9e` 调用 `sim_analyze(recent_window=10)`：

- `mechanical_ok=true`、`issues=[]`；
- H 末10步均值39.0302 m、样本标准差18.19 m、相对波动46.6%；
- 效率均值甚至超过1且波动巨大、转矩/功率波动约37%；
- `stability_ok=false`、`mass_balance_ok=false`、`convergence_status=smoke_only_not_converged`、`engineering_performance_claim=not_authorized`。
- 这证明分析工具不会把“正常完成10步”误报成稳定。

### 真实改工况并复用同一网格求解

1. 源：Milestone 4 的 GUI 网格 `job_ae389e2f1a683bf9/work/input.spro`（vflow_out=0.15 m³/s，SGrd SHA `6e81de0a…1b2f`）。
2. 调用 `sim_set_operating_point(source, flow_rate_m3h=504)`：
   - 派生 `case_1797306063694920200_bcd6997f`；
   - 表达式只改 `vflow_out = 0.15 → 0.14`（504/3600），`Omega2`/`pt_in` 等不变；
   - 派生 case 的 SGrd SHA 与源完全一致（网格复用），源 SPRO 哈希未变。
3. 对该派生 `case_spro` 调用 `sim_run(iterations=10, timeout_s=180)`，job **`job_8970d9be53c0d7da`：succeeded**。
   - 后台约27.94秒；`.out` 正常完成10次迭代，stderr **0 字节**，无 MGI/turbopost 错误；
   - 同一 SGrd hash；746,555 cells、2,616,977 faces；
   - 最后迭代 `userdef.v=0.14 m³/s`，证明工作量确实进入并影响了该派生求解；
   - H=62.9998 m、Eff_tt=0.247472、Torque=930.928 N·m、PC2=349,002 W、m=139.527 kg/s、mImbalance2=0.210833；
   - `convergence_status=smoke_only_not_converged`，`quality_flags` 仍含迭代过少/质量不平衡超1%，`engineering_performance_claim=not_authorized`。
   - 这是真实链路/表达式传播回归，流量改变后10步的 H 不能用于性能曲线或效率比较。

## 黄金收敛历史回归

单测对原 CP nq31 完整历史（`baseline/continuation.out` 172行 + integrals）运行 `analyze_history(..., requested_iterations=1000, recent_window=20)`：

- `iterations=672`（总迭代号）、`stage_iteration_count=172`、首501/末672；
- H 末20步 mean=162.75795 m、std=0.013382923 m、相对 std≈0.00822%，与既有 `baseline_statistics.json` 一致（用样本标准差）；
- 四核心量尾部 `stability_ok=true`，末界面质量不平衡约0.002366≤1%，`mass_balance_ok=true`；
- 提前停止（672<1000）→ `stable_early_stop_candidate`，`engineering_performance_claim=requires_engineering_review`。
- 仍不会自动授予 “engineering convergence certified”。

## 测试

- Python：**27 passed**（新增别名互斥/转换/仅替换白名单表达式、黄金尾稳统计、真实10步 smoke 不得自动认证）。
- Node：7 passed。
- 小型真实证据：`validation/evidence/milestone5-controls/`（派生 SPRO、真实10步 `.out`/积分表/空 stderr、含完整分析结果的 live-summary）。

## 当前缺口 / 下一步

- 工作点只支持流量/入口总压/转速三个白名单表达式；改别的必须显式扩展并回归。
- 尚未实现：`pump_curve_run`（多流量自动队列与 H-Q/效率/功率曲线）、`pump_npsh_run`、续算（从 `.sres` restart）与多设计优化。
- 最自然的下一步是构造多派生工况批量运行并汇总性能曲线；但工程结论必须使用足够迭代并经过 `sim_analyze`/守恒审查，不能直接拿10步 smoke 作图。
