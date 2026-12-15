# Milestone 9：曲线点有界自动续算与完整历史门控

日期：2026-12-15

## `pump_curve_run` 新策略参数

- `max_continuations`：每点最多自动续算次数，0–5，默认0（关闭）。
- `continuation_increment`：每次续算建议增加的**总迭代号**，1–2000，默认250。
- 触发条件：该点机械有效、但合并历史后的状态不是 `stable_early_stop_candidate`/`stable_at_iteration_limit`。即 smoke、不稳定尾部、质量不平衡未解决等继续尝试；机械错误直接失败不续算。
- 每次续算从该点最新阶段的 SPRO+SGrd+最终 `.sres` 复制到新阶段目录；下一目标总迭代号=max(旧总上限+增量, 当前末次+增量)，新增迭代数=下一总目标-当前末次。与单次 `sim_continue` 的“总迭代号/新增迭代数”区别一致。
- 每个续算阶段校验：首迭代=之前末次+1、正常结束、空 stderr、积分行数=新增迭代数、真实流量 `userdef.v` 仍等于目标流量；不满足即曲线 job 失败，不混合坏数据。
- 阶段工件分别登记 `curve.point.XX.continue.YY.*`；每点最终返回：
  - `initial_iterations`
  - `iterations`（合并最终总迭代号）
  - `requested_iterations`、`continuations_used`、`stage_count`
  - `stage_runner_infos`、`history_stage_summaries`
  - root/最新阶段输出路径
  - 合并尾段稳定性与最终状态/质量标志。
- 续算耗尽仍不稳定/迭代不足 → 点保留真实状态并把 `curve_status` 门控为 `smoke_only_not_for_engineering` 或 `contains_unstable_or_unresolved_points`，不授权工程性能曲线。

## 真实 DSH 验收

源：同一 GUI 网格（SHA `6e81de0a…1b2f`）。

调用：

```text
pump_curve_run(source_spro=..., flow_rates_m3s=[0.15],
               iterations=10, max_continuations=1, continuation_increment=10,
               recent_window=5, per_point_timeout_s=180)
```

真实 job **`job_1ca568c846241991`**：**succeeded**。

- initial 10 iterations：根阶段1→10，stderr0，正常结束；
- 合并历史发现迭代过少仍 smoke，于是自动续算一次；
- 目标总20，新增10：从根最终 `.sres` 以 `-run input.sres` 启动，输出11→20，stderr0；
- 点最终：
  - `initial_iterations=10`、`iterations=20`、`requested_iterations=20`
  - `continuations_used=1`、`stage_count=2`
  - 阶段摘要 `[1..10 requested10], [11..20 requested20]`
  - 总墙钟两阶段 runner duration 31.61+32.625=64.235秒（另有工件/收尾开销）
  - SGrd hash全程一致；实际 `userdef.v=0.15`
- 末段（最近5个合并行）相对波动：H 5.44%、Eff 9.19%、Torque/Power 3.83%；仍 `stability_ok=false`；MGI不平衡约7.27%/9.83%超1%，`mass_balance_ok=false`；
- 末次第20步：H=44.8779 m、Eff_tt=0.226272、Torque=777.085 N·m、Power=291,327 W；
- `convergence_status=smoke_only_not_converged`、`engineering_performance_claim=not_authorized`；
- 曲线因点仍 smoke → `curve_status=smoke_only_not_for_engineering`、`performance_claim=not_authorized`。

这是自动续算策略、阶段工件、流量绑定和合并门控的真实回归，不是工程曲线；有限续算次数耗尽后如实保留 smoke。

## 测试

- Python：**60 passed**（新增自动续算触发策略单测：机械无效不续算、稳定候选不续算、smoke/unstable/质量未解会续算）。
- Node 插件：7 passed（未改 JS 逻辑）。
- 小型证据：`validation/evidence/milestone9-curve-continuation/`，含根/续算 `.out`、积分表、空 stderr、live-summary。

## 下一步

- 若需要真正工程曲线，使用默认500步 + 足够续算预算并等待明显更长墙钟；当前没有宣称已有正式稳定曲线。
- 后续优先做 NPSH/汽蚀扫描，或对更长基线做跨阶段工程审查；再进入优化。
