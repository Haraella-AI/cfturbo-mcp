# 路径式 Simerics 结果检查：`sim_inspect_results`（B1）

日期：2026-12-16

`sim_inspect_results` 让 MCP 直接读取用户已有或手工 GUI 求解得到的 Simerics 结果文件，不需要该结果由本服务作业产生，不要求 job id，不启动/继续/修改求解器，也不写作业库。它是辅助设计方向中“读取已有结果”的信息入口。

## 1. 输入与伴随文件发现

```text
sim_inspect_results(
  result_path,
  integrals_path=None,
  stderr_path=None,
  requested_iterations=None,
  recent_window=20
)
```

- `result_path`：必须是存在的绝对路径 `.out` 文件。
- 积分表默认是同级 `<stem>_integrals.txt`（例如 `input.out` → `input_integrals.txt`）；显式 `integrals_path` 必须是已存在的绝对文件，找不到时报输入错误；默认文件不存在时不报工具错误，而是返回结构化 `issues: ["integrals table not found"]`。
- stderr 默认只查同级 `sim.stderr.log`，其次 `<stem>.stderr.log`；显式 `stderr_path` 必须存在。未发现时 `stderr.checked=false`、`bytes=null`，不会伪称“stderr为空/通过”。
- `.sres` 不解析二进制，只在 `companion_files.sres` 报告同 stem 的 `.sres` 是否存在、路径和字节数。
- `requested_iterations` 是可选已知请求上限，仅用于事实比较 `stopped_before_limit` 和“是否超过上限”；不知道时为 `null`。
- `recent_window` 仅用于对核心 H/效率/转矩/功率做确定性尾段统计；结果实际用到的窗口在 `recent_window` 返回。

不自动选择其它名字的日志，不猜缺失伴随文件；调用者明确提供正确的路径覆盖。

## 2. 返回内容

- `inputs`：实际读取的 `out`、`integrals`、`stderr` 的路径/存在/字节数/SHA-256（不存在的伴随为 null），以及 `requested_iterations`；
- `mechanical_ok`、`issues`：只反映本次观察到的文件解析/产物机械一致性。检查包括：
  - `.out` 中 FATAL/ERROR 行；
  - 已检查的 stderr 是否非空；
  - 正常稳态完成标记；
  - 是否有迭代记录；
  - 迭代号是否连续无重号；
  - `.out` 迭代计数与积分表数据行是否一致；
  - 可选的给定请求上限比较；
  - 积分表缺失或无法解析。
  缺少 stderr 时不把它算作“空”，也不据此宣称 stderr 通过；
- `completed_marker`、`iteration_count`、`first_iteration`、`last_iteration`、`iterations_contiguous`；
- `integrals_rows`、`integrals_columns`；
- `metrics_last`：末步原始 H、总-总效率、转矩、轴功率、流量、出口质量流量、三个质量不平衡、总压升，列不存在/无法解析为 null；
- `mass_imbalances`、`residuals_first`、`residuals_last`；
- `solver`、`cells`、`faces`、`wall_seconds_reported`、`cpu_seconds_reported`；
- `warnings`（最多前100条）、`warning_count`、`warnings_truncated`；`solver_errors` 同理有 `solver_error_count`；
- `stderr`：是否实际检查、字节、非空、行数、最多前100原始行及 truncated 标记；
- `stability`：核心性能量的 mean、样本 std、relative_std_percent、min、max；积分表不可用则为 null；
- `companion_files.sres`：二进制重启结果的路径/大小/存在性，不解析、不启动续算；
- 无任何阈值判定、稳定性 verdict、最佳工况或工程使用授权。

## 3. 真实验证

对真实作业 `job_650d3accbeffbbe2` 的已有文件直接按路径检查（不传 job id）：

- `result_path = ...\\.runtime-dsh\\jobs\\job_650d3accbeffbbe2\\work\\input.out`
- 自动发现 `input_integrals.txt` 与 `sim.stderr.log`；
- `.out` SHA-256 `585df94c…0b440ad`，173,914 字节；积分表 SHA-256 `dda22b55…ef4d2b0`，393,650 字节；
- `mechanical_ok=true`、`completed_marker=true`、迭代 1–500 连续、`iteration_count=500`、`integrals_rows=500`；
- 传入 `requested_iterations=500` 时 `stopped_before_limit=false`；
- 末步 H=159.555 m、Eff_tt=0.85915、Torque=727.624 N·m、Power=272,784 W、质量不平衡等与既有直接解析一致；
- 末20步 H 的 mean=159.8437、std=0.184338…、相对std=0.115324…%，全部为原始确定性统计，不给 verdict；
- `sim.stderr.log` 0 字节，stderr checked=true/nonempty=false；companion `.sres` 存在 59,220,664 字节；
- 调用前后 `job_store.count_jobs()` 都是 36，证明不创建/修改 job。

真实证据 `validation/evidence/milestone4-simerics/run-input.out` 10 步结果用路径读取的指标和尾段统计与既有 `analyze_history` 一致；`validation/evidence/baseline/continuation.out` 自动发现 `continuation_integrals.txt` 且标记 stderr 未检查，不误报“stderr为空通过”。

## 4. 失败/不完整文件与限制

- `.out` 路径不存在、相对路径、非 `.out`、显式伴随路径不存在：结构化工具错误，不创建结果。
- 默认积分表缺失、积分表被截断/列数错误、没有迭代、正常完成标记缺失、迭代不连续：返回报告和明确 issues，不编造最终指标或统计；能读取的首末残差仍从 `.out` 返回。
- 只读解析，不生成工件副本、不改文件 mtime/内容；路径可以是任意本机绝对路径，不要求位于状态目录。
- 不是 job 历史链分析：不自动追踪父 job，也不自动合并多个结果文件。只分析传入这一组结果文件；后续显式多阶段/切片属于 B2 范围。
- `.sres` 仅报告元数据是否存在，不解析其中二进制重启状态。
