# Milestone 7：从 `.sres` 续算

日期：2026-12-15

## 新增 `sim_continue`（DSH 共 14 个工具）

- 异步作业，parent 必须是已成功的 `sim_run` 或 `sim_continue`。
- 输入 `parent_job_id`、`total_iterations`（希望达到的总迭代号）、本轮超时。
- 必须 `total_iterations > max(父末次迭代, 父旧 requested limit)`，防止空续算/倒退。
- 新 job 通过 `parent_job_id` 关联，worker 使用同一共享 Simerics 资源锁、取消检查、solver PID 和工件登记。
- 隔离复制父的最终 SPRO、SGrd 和 `.sres`；不复制旧 `.out`/积分表，所以本阶段输出只包含新增迭代。
- 关键命令不是 `-run input.spro`，而是 `SimericsMP+.exe -run input.sres`；同目录必须有同 stem 的 SPRO/SGrd。
- 重要语义：Simerics 续算 SPRO 的 `iteration` 属性是本轮**新增迭代上限**。API `total_iterations` 是总迭代号，因此底层配置 `additional = total - parent.last_iteration`，保证输出到目标总步数而不超跑。
- 校验首个输出迭代号 = 父末次 + 1；校验完成标记、空 stderr、新增积分行数、迭代不超目标、数值指标可解析。
- 返回 `restart_from_iteration`、重启 `.sres` SHA、目标总步数、本轮新增上限、首末迭代、真实指标、稳定性状态。
- `sim_get_results` 与 `sim_analyze` 已支持 `sim_continue` job。

## 真实 DSH 验收

父：真实 `job_862d0c0e856acb9e`（0.15 m³/s，10步，最终 `.sres` 约59.6MB）。

调用 `sim_continue(parent_job_id=job_862…, total_iterations=20, timeout_s=180)` → 新 job **`job_a9ba57bee4dab566`：succeeded**。

- 输出首个 `=== Iteration #11`，最后 `#20`；中间11..20共10条，积分表10数据行；
- 父末次10，新增上限配置10；stderr **0字节**；正常结束 `Steady simulation total time 14.643sec x10.6`；
- 后台作业总墙钟32.56秒（含启动/回执/复制/工件）；无残留 Simerics；
- 输出新 `.sres`、`.out`、积分表、points 均登记，并保留 `continue.restart.sres`（父状态）工件；
- 末次20状态仍是 `smoke_only_not_converged`、`engineering_performance_claim=not_authorized`，质量不平衡约7.33%未解决。

## 短续算的数值连续性警告

本测试只证明**迭代编号与 .sres 文件接续机制**：父最后一步 H=56.8155 m、Eff=0.240721；续算首步 H=52.1036 m、Eff=0.223109。重启后 MGI 面重建/插值造成初始瞬态偏移（面数也与父运行略异），并没有呈现此前长跑基线那种完全平滑的首步连续。因而：

- 不把“从第11步开始”宣传为数值已连续或已收敛；
- 短10→20步仅作接口/文件/解析回归；
- 工程续算必须更长、检查重启前后积分量/残差走势、质量守恒和尾部稳定性；`sim_analyze` 当前只分析单个阶段历史，跨父子合并稳定性审查仍可继续完善。

## 调试过程记录（非验收）

- 初次误用 `-run input.spro`：求解器从第1步重新开始，被检查拒绝，job失败，不冒充续算。
- 随后正确 `-run input.sres`，但误把 total=20 直接当阶段 iteration：求解器实际额外跑20到第30步，被“不得超过目标”检查拒绝。
- 最终改为阶段新增=total-parent_last，真实 job 11→20 成功。运行库中被拒绝的尝试保留为 failed，不作为验收结果。

## 测试与证据

- Python：**56 passed**（工作区后续已有更多并发/取消/安全测试；本次全量通过）。
- Node 插件：7 passed（此前最终检查；本次未改插件JS逻辑）。
- 小型证据：`validation/evidence/milestone7-continuation/`（续算 `.out`、积分表、points、空 stderr、live-summary含父末/续首/续末对比）。

## 下一步建议

- 跨阶段合并 `parent + continuation` 的尾稳/残差/质量守恒报告，并据此门控正式曲线；
- 将续算接入曲线各点（例如默认500后不够稳定自动续算），而不是对每个 smoke 点续算；
- NPSH 扫描、优化定义/运行/报告仍未开始。
