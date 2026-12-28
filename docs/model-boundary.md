# 模型边界整改：工具只执行与测量，模型负责决策

日期：2026-12-15

依据审计结论，对 17 个工具的输出/参数契约做了破坏性整改。

## 1. 删除自动策略

- `pump_curve_run`：移除 `max_continuations` / `continuation_increment` 与全部自动续算代码。每次调用只按模型给出的流量、`iterations`、可选 `save_result_interval` 各运行一次。
- `pump_npsh_run`：移除自动续算参数与自动3%低头/参考点判定。只按模型给出的 NPSHa 点各运行一次。只有模型显式给 `reference_npsha_m` 且它属于给定点之一时，才用该实测参考点头计算每点 `head_drop_fraction=(H_ref-H)/H_ref` 的纯算术结果。
- `should_continue_curve_point`、`npsh_screening` 策略函数已删除。续算只能由模型明确调用 `sim_continue`。

## 2. 删除语义 verdict 输出

当前工具不再生成：

- `convergence_status`
- `engineering_performance_claim`
- `quality_flags`
- `stability_ok` / `mass_balance_ok`
- `curve_status`
- `npsh_screening` / `npsh_point_status`
- 硬编码的 `threshold_percent`、`too_few_iterations`、`smoke_only...`、`stable_*candidate` 等。

`sim_run`、`sim_continue`、`sim_get_results`、`sim_analyze`、`pump_curve_run`、`pump_npsh_run` 只返回：

- 机械完整性事实：完成标记、stderr字节数、FATAL/ERROR行、迭代/积分行数一致、范围等；
- 原始末步指标、质量不平衡、残差；
- 确定性尾段统计：均值、样本标准差、相对标准差%、min/max；
- 显式合并历史时的阶段连续性事实（缺口/重叠属于 `mechanical_ok=false` 的客观检查）；
- 文件路径、哈希、工件、耗时。

`mechanical_ok` / `issues` 仅表示执行/产物是否自洽（例如缺少完成标记、stderr非空、迭代表不一致），不表示性能是否稳定/工程可用。

### 旧数据兼容

SQLite 中旧 job 的 `result_json` 保留供审计。`job_get` 与 `sim_get_results` 的模型可见输出会递归过滤上述旧 verdict 字段；`mcp_server/presentation.py` 做这一层展示净化。新 job 不再写入这些字段。历史 Milestone/工程验证报告里的旧标签是当时的记录，不代表当前工具输出契约。

## 3. 数据修改只按显式请求

### `sim_run`

- `iterations`：显式模型给定。
- `save_result_interval`：新增可选显式参数。
- 若只给 `iterations`：只改 share模块 `iteration`，原 `save_result_interval` 保持不变。
- 若同时给 `save_result_interval`：才改该字段。
- 返回 `runner.requested_iterations` 与 `runner.save_result_interval` 实际写后值，透明可核对。

### `sim_continue`

- `total_iterations` 是模型选定的目标总步数；内部换算本轮新增=`total - parent_last`，这是必要执行换算并在结果中显示。
- `save_result_interval` 同样可选；不传保持父 SPRO 值。
- 不会自动发起续算。

### `pump_curve_run` / `pump_npsh_run`

- 可选 `save_result_interval` 透传；未给保持派生 SPRO 原值。
- `pump_curve_run` 自动升序/去重/invalid flow拒绝属于输入规范化；仍返回实际流量列表。
- `pump_npsh_run` 压力换算 `pt_in=p_vap+NPSHa*rho*g` 是模型给出NPSHa后的确定性算术。

## 4. 分析范围显式由模型给出

`sim_analyze(job_id, recent_window=20, history_job_ids=None)`：

- 不传 `history_job_ids`：只分析 `job_id` 单阶段，不自动追踪父/子。
- 传入时必须是有序 root→latest 的 job id 列表，且最后一项= `job_id`；每个必须成功且为 sim_run/sim_continue。
- 合并按真实迭代号；阶段不连续只返回事实性问题，不贴语义 verdict。
- 旧 `include_parents` 自动默认行为已删除。

## 5. 其他清理

- `sim_prepare_case` 删除 `next_step` 建议；只返回 `mesh_ready`、文件路径、哈希、STL数等事实。
- `sim_mesh` 的 GUI诊断说明改为只记录行数/原始行；不写“验收必须如何”。
- `sim_set_solver` 只回读写入后的真实设置，不输出建议/保证；原有核验合法范围保留。
- `sim_set_operating_point` 仅执行模型给出的白名单值并回显；不替代模型选工况。

## 6. 保留的合法安全校验

- 未提供路径/格式/越界参数/不存在的文件、未知白名单字段拒绝；
- 机械失败（进程超时、结果缺失、FATAL/ERROR、stderr非空）抛出执行错误；
- 作业取消、锁、哈希一致性、源未改动；
- 这些是执行安全与客观产物完整性，不是模型工程决策。

## 7. 测试

- Python：**66 passed**。测试已从旧 verdict 断言迁移为原始值/统计断言。
- 新增 `tests/test_model_boundary.py`：旧 verdict 字段递归过滤但原始测量保留。
- `test_npsh.py`：仅验证NPSHa归一化与显式参考点低头算术；确认无自动 policy classifier。
- `test_pump_curve.py`：summary 只含原始逐点值；确认无自动续算API/策略函数。
- `test_simerics_results.py`：验证显式 save_result_interval；不传时保持原值；阈值/verdict键不存在；黄金统计数值仍一致。

## 8. 影响与后续

- 这是模型调用契约的破坏性变更：旧调用若传 `max_continuations` / `continuation_increment` / `include_parents` 将被MCP参数校验拒绝；模型应改为单次执行→读原始统计→自行决定是否 `sim_continue` / 下一批实验。
- 工具不再替模型“授权/不授权”。模型需要根据当前任务的工程标准自行给出结论并解释不确定性；工具仅提供可核查数值。
