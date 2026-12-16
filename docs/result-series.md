# 有界原始历史序列（B2）

日期：2026-12-16

B2 扩展现有 `sim_get_results`、`sim_analyze`，并让路径式 `sim_inspect_results` 共用同一逐迭代读取能力。目标是从已保存的 `.out`+积分表按需读取原始随迭代变化的数据，同时严格限制响应大小、保留来源，不做阈值或稳定性 verdict。

## 1. 共通查询参数

以下三个工具共用：

- `sim_get_results(job_id, first_n=0, last_n=0, iteration_start=None, iteration_end=None, max_rows=100)`
  - 仅成功的 `sim_run`/`sim_continue` 支持序列；不传任何切片选择器时，返回保持原来的摘要结构，不附加 series；
- `sim_analyze(..., first_n=0, last_n=0, iteration_start=None, iteration_end=None, max_rows=100)`
  - 单阶段或显式 `history_job_ids=[root,...,latest]` 合并后的完整迭代序列都可切片；series 始终含可用元数据；
- `sim_inspect_results(..., first_n=0, last_n=0, iteration_start=None, iteration_end=None, max_rows=100)`
  - 对已有路径结果，不依赖 job；积分表缺失/损坏时 `series.available=false` 和 reason，而普通报告仍返回结构化 issues。

选择语义：

- `first_n`：合并/单阶段序列按真实迭代号排序后的前 N 行；
- `last_n`：排序后的后 N 行；
- `iteration_start` / `iteration_end`：包含端点的真实迭代号范围；可只给一端；
- 多个选择器同时给出时取**并集**，重复迭代行只返回一次，最终按迭代号升序；
- `max_rows`：1–500，默认100，硬上限；若并集超过上限，只返回排序后的前 `max_rows` 条，并明确：
  - `selected_count` 并集原本选中数；
  - `returned_count` 实际返回数；
  - `truncated_by_max_rows=true`。
  此时尾段可能被截掉，应缩小 `iteration_start/end` 或减少 `last_n`，而不是假定返回了全部尾段；
- 不传任何选择器时 `rows=[]`、`selection.requested=false`，但 `available` 元数据（总行数、首末迭代）仍可用于后续查询；当前没有游标分页，使用显式迭代区间分批读取。

## 2. `series` 结构与来源

```text
series:
  available: {row_count, first_iteration, last_iteration, duplicate_iterations, integrals_columns}
  columns: {metrics: {语义名: 原积分表列}, residuals: {语义名: 原始残差标记}}
  selection: {first_n,last_n,iteration_start,iteration_end,max_rows,requested}
  selected_count, returned_count, truncated_by_max_rows
  rows: [{iteration, metrics, residuals, source_id}]
  sources: [...]
```

每行：

- `iteration`：真实求解器迭代号；
- `metrics`：末步读取同一组 10 个原始量：H_m、eff_tt、torque_Nm、power_W、q_m3s、m_outlet_kg_s、mass_imbalance_1/2/3、DPtt_Pa；缺失/不可解析为 null，不做插值或单位换算；
- `residuals`：从 `.out` 对应迭代读取的 5 个残差：Flow:V、Flow:P、Turbulence:tke、Turbulence:ted、Cavitation:Fvap；某迭代未解析到该字段时为 `{}`/缺键，不编造；
- `source_id`：指向 `sources[].source_id`。单 job 或阶段 chain 用真实 job id；路径检查用 `"path"`。

每个 `sources[]`：

- `source_id`、`job_id`（路径检查为 null）；
- `out` / `integrals` / `stderr`：实际文件路径、字节数、SHA-256；不存在的 stderr 为 null；
- `warning_count`、`warnings`（前100条）、`warnings_truncated`；
- `solver_error_count`、`solver_errors`（前100条）；
- `stderr_line_count`、`stderr_lines`（前100条）、`stderr_truncated`；
- 线程 pinning 等 WARNING 原样属于 warnings，工具不判断其工程意义。

合并阶段按真实迭代号归属 `source_id`；`available.row_count` 是全部原始行数。`duplicate_iterations=true` 时表示合并输入存在重叠迭代，工具不静默去重；显式链的机械连续性问题仍由 `sim_analyze` 的 issues/mechanical_ok 报告。

## 3. 真实验证（2026-12-16）

真实显式续算链 `job_650d3accbeffbbe2 → job_f8bfee0ac2b441ee`：

- `sim_analyze(..., first_n=1,last_n=1,iteration_start=500,iteration_end=501,max_rows=10)`；
- `available.row_count=803`、first=1、last=803、duplicate=false；
- 返回的并集 4 行为：1（root，H=18.5835、mImbalance2=1.0）、500（root，H=159.555）、501（latest，H=159.531）、803（latest，H=158.702、mImbalance2=0.00418974）；
- 两阶段的 `sources[].source_id` 分别为两个 job id；`warning_count=1`（线程 pinning 原始 WARNING）、`stderr_line_count=0`，工具不贴稳定性结论。

真实 `sim_get_results(job_650..., last_n=2)`：

- rows 为 499/500，H=159.572/159.555；残差 `res_flow_v`=408.708/406.069；
- source_id=job_650...，包含 out/积分表/stderr 的路径与哈希。

真实 `sim_inspect_results(input.out, first_n=1,iteration_start=499,iteration_end=500,max_rows=3)`：

- rows 为 1/499/500，H=18.5835/159.572/159.555；
- `source_id="path"`，`selected_count=3`、`returned_count=3`。

## 4. 限制

- 只提供列出的 10 个指标 + 5 个残差；其它 89 列中未选定的内部量不自动塞进响应；`available.integrals_columns` 可在单阶段 series 中查看原始列名。
- 当前没有游标/连续分页；一次最多500行，超出需要按真实迭代区间查询；截断行为明确，不保证尽量均匀采样或保留尾段。
- 这些是确定性原始切片，不计算阈值、收敛、可信度或“最佳迭代”；是否稳定/继续/采用由模型决策。
- 读取不写 job、不改结果文件，也不运行额外求解。
