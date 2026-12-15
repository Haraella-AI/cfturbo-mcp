# Milestone 10：第一优先级正式工程能力补齐

日期：2026-12-15

当前 DSH 共 **17 个工具**，新增 `sim_prepare_case`、`sim_set_solver`、`pump_npsh_run`；并保留 Milestone9 的曲线逐点有界自动续算/完整历史门控。

## `sim_prepare_case`（同步、不可变快照）

- GUI 保存的 mesh-ready SPRO：复制 SPRO+SGrd 到 `<stateDir>/cases/<case_id>/`，验证文件、引用和哈希，返回 `mesh_ready=true`、`next_step=sim_run`。
- 新鲜 CFturbo 导出：校验 STL 引用安全/存在，复制 SPRO + 全部 STL + SDSP，返回 `next_step=sim_mesh`、geometry SHA、STL 数。
- 源文件不改；后续原始文件变化不影响已准备快照。
- 真实 DSH 验收：从 `job_ae389e2f1a683bf9/work/input.spro` 生成 `case_1797316275228522600_9846daa4`，SGrd SHA仍为 `6e81de0a…1b2f`，case SPRO SHA `e71834ec…b154`，返回 `next_step=sim_run`。

## `sim_set_solver`（派生配置项目）

- 只接受 GUI-saved mesh-ready SPRO；复制 SPRO+SGrd 到派生目录，不修改源。
- 白名单：
  - flow velocity/pressure relaxation，0–1（0保留软件自动/默认）；
  - flow velocity/pressure numeric scheme：`upwind`、`2ndorderupwind`；
  - cavitation model：`const_gas_mass_frac`、`var_gas_mass_frac`。
- 修改指定 module 属性后回读 `solver_settings_after`；`sim_inspect_case` 也展示当前 `solver_settings`。
- 设置写对/可跑不代表收敛必然改善，需要独立稳定性/守恒回归。
- 真实 DSH 验收：
  - 从准备快照派生 `case_1797316277782630700_de67bbcc`；
  - relaxation `"0 0"`→`"0.4 0.3"`，numeric `"upwind upwind"`→`"2ndorderupwind upwind"`，cavitation保持 `const_gas_mass_frac`；
  - SGrd hash不变；
  - 对该派生项目 `sim_run(iterations=2)`：job `job_17dff37dbe0404f9` succeeded，正常2步、stderr0。仅验证配置真实可运行，不是工程性能。

## `pump_npsh_run`

- 异步实验；输入 fixed GUI mesh SPRO、正 NPSHa 值(m)、初始迭代、每点超时、稳定窗口、可选 `max_continuations`/`continuation_increment`、可选固定流量覆盖。
- 仅改白名单入口总压表达式，绝对总压：

  `pt_in = p_vap + NPSHa * rho * g`

  `p_vap/rho/g` 从 SPRO 读取；可带流量覆盖；每个点独立派生并强制 SGrd hash与源一致。
- NPSHa 从高到低评估，最高 NPSHa 点的 H 为参考；每点记录 `head_drop_fraction=(H_ref-H)/H_ref`。
- 仅当所有点均机械有效、总迭代≥50、尾部稳定、质量守恒、稳定候选状态，才扫描3%低头。高NPSHa通过/低NPSHa≥3%下降给出 `npsh3_bracket_requires_engineering_review` 区间；不认证NPSH3。
- 任一点 smoke/不稳定/不守恒 → 整组 `not_authorized_smoke_or_unstable_points`，不给误导性NPSH3数值。
- 可选自动续算：机械有效但未稳定，从该点最新 `.sres` 按增量总目标继续；各阶段工件独立登记并合并判定。

### 真实 smoke 验收

调用 `pump_npsh_run(npsha_values_m=[20,15], iterations=10, recent_window=5)`，job `job_b14f5a6d854b22c0`：**succeeded**。

- 两点真实入口总压：NPSHa20 →198,186.84 Pa；NPSHa15 →149,225.13 Pa，符合上述换算。
- 两点实际 `userdef.v=0.15 m³/s`，正常完成10步，stderr0；SGrd hash一致。
- 末步仅作链路证据：
  - NPSHa20：H=58.417 m、Eff=0.246954、Power=347,457 W
  - NPSHa15：H=58.3489 m、Eff=0.259825、Power=329,860 W
- 均 smoke/不稳定/质量不平衡>1%，`npsh_point_status=not_assessed_not_engineering_stable`；
- 整组 `npsh_screening.status=not_authorized_smoke_or_unstable_points`，`engineering_performance_claim=not_authorized`。
- 本次仅验证压力换算、两点真实运行和门控，不是正式NPSH曲线。工程级NPSH需500+续算预算、覆盖足够低压点，预计多小时。

## 曲线正式工程能力

- Milestone9已有可选逐点有界自动续算与完整阶段合并门控。
- 单点0.15 m³/s正式工程候选（500→803步）已通过；多流量全曲线尚未完成多小时正式验证，不能外推已有 smoke 或单点结果。

## 测试与证据

- Python：**66 passed**（新增求解器白名单读写/越界拒绝、不可变快照、NPSH归一化/smoke拒绝/稳定候选区间）。
- Node插件：7 passed（未改JS逻辑）。
- 真实小型证据：`validation/evidence/milestone10-engineering-tools/`（NPSH两点 `.out`/积分表/空 stderr、live-summary）。
- 正式单点报告：`docs/engineering-validation-flow015.md`。

## 工具缺口

当前17个（含原计划外 `sim_continue`）。原24计划仍缺8个：`design_inspect`、`candidate_fork`、`pump_create`、`cft_set_simerics_export`、`cft_screen_performance`、`optimization_define`、`optimization_run`、`optimization_report`。正式多流量曲线/正式NPSH需要更多运行预算，不是接口缺失。
