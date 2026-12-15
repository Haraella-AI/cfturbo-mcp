# Milestone 8：跨根求解与续算阶段的历史合并分析

日期：2026-12-15

## 改进

此前 `sim_analyze(job_id)` 只看传入 job 的那一阶段输出。对于一次 10→20 的续算，最新 job 自身只有10行，无法评估完整轨迹；父末步与续算首步的偏移也不在同一个稳定性窗口里。

现在 `sim_analyze`：

- 默认 `include_parents=true`，从当前 succeeded `sim_run`/`sim_continue` 沿 `parent_job_id` 回溯到根；
- 合并所有阶段的积分表行，并附上 `.out` 中的真实迭代号；
- 检查阶段间连续性：下一阶段首迭代必须恰好等于上一阶段末迭代+1；有缺口/重叠/机械错误则 `mechanical_ok=false`、`mechanically_invalid`；
- 合并后按最后 N 行做均值、样本标准差、相对波动、min/max；残差首值取根、末值取最新阶段；
- 质量不平衡取最新阶段真实值；状态依据**总迭代号**与最新阶段请求上限判断；
- 返回 `history_job_ids`、`stage_count`、`stages`（每阶段 job_id、操作、首末迭代、行数、机械状态）、`stage_rows_merged`、`include_parents`；
- `include_parents=false` 可只分析当前阶段，便于诊断单阶段；
- 适合对最新 `sim_continue` 调用；根 job 在没有传最新子阶段时仍只分析根自身，不做隐式后代选择。

## 真实 DSH 验证

对 Milestone 7 的真实续算 job `job_a9ba57bee4dab566` 调用：

```text
sim_analyze(job_id=job_a9ba..., recent_window=10, include_parents=true)
```

真实结果：

- `history_job_ids = [job_862d0c0e856acb9e, job_a9ba57bee4dab566]`
- `stage_count=2`、`stage_rows_merged=20`、首迭代1/末迭代20；
- 阶段1：`sim_run` 1→10共10行，requested=10；阶段2：`sim_continue` 11→20共10行，requested=20；均 mechanical_ok；
- `mechanical_ok=true`、`issues=[]`，无缺口；
- 末10步（第11–20步）：
  - H 均值43.97619 m、相对标准差8.746%；
  - Eff 均值0.2026839、相对标准差7.528%；
  - Torque 均值850.7982 N·m、相对标准差5.987%；
  - Power 均值318,961.4 W、相对标准差5.987%；
- `stability_ok=false`、`mass_balance_ok=false`；末阶段 mImbalance1=0.002055、mImbalance2=0.073325、mImbalance3=0.099831，后两者超1%；
- `convergence_status=smoke_only_not_converged`、`engineering_performance_claim=not_authorized`；质量标志包括迭代过少和质量不平衡超1%。
- 首残差取父第1步，末残差取续算第20步；工具没有因为20行合并而把 smoke 升格。

这同时确认了短续算瞬态（父末 H=56.8155、续算首 H=52.1036）在合并轨迹里仍会被稳定性分析识别为不稳定尾段，而不会被掩盖。

## 黄金基线回归

单测构造两阶段真实证据：

- 根：`baseline/baseline.out` + integrals，1..500，requested500；
- 续算：`continuation.out` + integrals，501..672，requested1000；
- `analyze_history_chain(..., recent_window=20)`：
  - `mechanical_ok=true`、`issues=[]`、`stage_rows_merged=672`；
  - H末20均值162.75795、样本std0.013382923，与基线统计一致；
  - 最后 H=162.775、Eff_tt=0.870594；
  - 稳尾且质量守恒 → `stable_early_stop_candidate`、`requires_engineering_review`，不自动认证。

还增加了缺口回归：从续算阶段删掉第11步后，工具识别期望首迭代11但实际12并返回 `mechanically_invalid`。

## 测试与证据

- Python：**59 passed**（新增合并真实1..20、黄金1..672、缺口拒绝；并调整 pytest 排除沙箱受限的 `_tmp` 目录以防误收集）。
- Node：7 passed（之前最终检查，本次未改插件JS逻辑）。
- 小型真实证据：`validation/evidence/milestone8-merged-history/live-summary.json`。

## 下一步

- 曲线作业可考虑在默认500步达到上限仍不稳定时生成/建议续算计划，并合并各点完整父子历史后重新计算曲线门控；
- NPSH 扫描、优化定义/运行/报告仍未开始。
