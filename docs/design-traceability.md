# Design 到导出/仿真结果的显式追溯（B3）

日期：2026-12-16

B3 只记录“哪个 Design 被成功导出/登记/派生/求解”的确定性文件与作业关系，不判断方案优劣，不自动启动下一步，也不把 traceability 当成工程结论。

## 1. Design 显式导出

`cft_export_simerics(source_cft=None, design_id=None, timeout_s=240)`：

- 传 `design_id` 时从该 Design 的不可变 `.cft` 快照导出，`source_cft` 可省略；
- 同时传 `source_cft` 时其 SHA-256 必须等于该 Design 工件哈希，否则 `INVALID_PARAMETER`，不创建作业；
- 只传旧式 `source_cft`（无 design_id）保持原导出行为，不自动猜/登记 Design。

成功导出（全部结果校验完成后）：

- 在导出 `.spro` 旁写 `<name>.provenance.json`，包含 `design_id`、`export_job_id`、design 工件哈希、原始导出 SPRO 哈希、几何摘要、STL 数；
- 同一 provenance 文件作为 `export.provenance.json` 工件附到 job；
- job result 返回 `design_id`、`export_job_id`、`design_origin`、`provenance_file`；
- 在 SQLite `design_links` 插入成功关系 `kind="export"`，带 job_id、SPRO 哈希及导出目录/SDSP/STL/几何摘要。

导出 job 失败或取消时由 worker 回滚该 provisional link，不留伪成功关联。

## 2. 来源沿文件链传递

- `sim_prepare_case(fresh_export_spro)` 把 provenance sidecar 复制到准备快照；`.mesh-source.json` baseline 保存 `design_origin` 和 STL/几何摘要。
- `sim_adopt_gui_mesh` 验证 GUI 保存的网格与基线后，把 `design_id`、`export_job_id` 写入 `.mesh-manifest.json`；返回也带这两个字段，并记录 `kind="manual_mesh_adoption"` 的同步 link（含 case id、SPRO/SGrd/清单路径及哈希）。
- `sim_set_operating_point` / `sim_set_solver` 复制已绑定的清单、保留 design/export 字段，刷新改后 SPRO 哈希；返回 `design_id/export_job_id`，分别记录 `operating_point_case` / `solver_case` link。
- `sim_run` 从验证过的 mesh manifest 读取来源，把 `provenance={design_id,export_job_id}` 固定在提交 payload。成功运行 result 保留 `provenance`，并记录 `kind="simulation_run"` link（job_id、out 哈希、run case/sgrd、outputs、requested/first/last iteration）。
- `sim_continue` 从父成功结果或 manifest 继承 provenance，固定在续算 payload/result；成功后记录 `kind="simulation_continue"`，details 含 `parent_job_id`、重启迭代/总预算及输出路径。
- 没有 design 来源的旧路径/旧清单照常运行，只没有 design link；不伪造关联。

文件 provenance 只接受合规 `dsg_…`/`job_…` id 和白名单字段；baseline 中保存的来源经过结构校验。只有成功结果记录链接；异步 run/continue/export 在 handler 生成 link 后若 worker 最终失败/取消，`delete_by_job` 会同时回滚该 job 的 provisional links/design record。

## 3. 从 Design 读取关联

`design_inspect(design_id=...)` 新增 `related`：

- `exports`：成功导出 link，含 job_id、导出 SPRO 哈希、导出目录/spro/sdsp/STL 数/几何哈希；
- `meshes`：手工 GUI 网格 adopt link，含 case、SPRO/SGrd/清单路径与哈希、export_job_id；
- `derived_cases`：operating_point_case 与 solver_case link，含派生 id、SPRO 哈希、修改字段/工况；
- `simulations`：simulation_run / simulation_continue link，含 job_id、parent_job_id（continue）、out 哈希、路径、迭代范围和 provenance。

只读 `sim_get_results` / `sim_analyze` 的新结果保留顶层 `provenance`；`sim_inspect_case` 的有效 `mesh_binding` 显示 manifest 的 `design_id/export_job_id`。这是直接关联查询，不自动推荐某结果或选择最佳候选。

## 4. 真实验证（2026-12-16）

真实 Design `dsg_8fae34a94f819209`（CP nq31 baseline 根）：

1. `cft_export_simerics(design_id=dsg_8fae34a94f819209)` 真实 CFturbo batch 导出 job `job_4b502b26dade7087` succeeded：
   - export SPRO SHA-256 `d83f9a56…0fb6709b`；
   - geometry SHA-256 `8f66a570…5d5ba0e`、STL 19；
   - provenance sidecar 写回 design/export id；`design_inspect.related.exports` 1 条且 job_id 正确。
2. `sim_prepare_case` 生成 `case_1797383092051759000_2ede47f9`，baseline 含 `design_origin`；
   真实 Simerics GUI 打开并用 Ctrl+S 手工保存该网格：SGrd 34,619,140 字节，SHA-256 `9802d725…d8c0bd`；SPRO SHA-256 `3726226b…6d46940b`。
3. `sim_adopt_gui_mesh` 成功生成 `case_1797383201188557000_5646ac7e`：
   - manifest `design_id=dsg_8fae34a94f819209`、`export_job_id=job_4b502b26dade7087`；
   - Design related meshes 1 条。
4. 从 adopted case 派生操作点（flow `vflow_out` 改为 0.151 m³/s）成功生成 `case_1797383201412820400_e0b5a64f`：
   - 返回和继承的 manifest 都保留 design/export id；
   - related derived_cases 1 条。
5. 从派生 case 真实运行 `sim_run(iterations=1)` job `job_ff294323f4e02c0a` succeeded、`mechanical_ok=true`、iteration_count=1：
   - result/job payload provenance 都指向该 Design 和导出 job；
   - related simulations 新增 simulation_run。
6. 真实显式继续 `sim_continue(total_iterations=2)` job `job_0d46a4f13e69882c` succeeded、mechanical_ok=true、首末迭代都是2：
   - provenance 同上；related simulations 新增 simulation_continue。
7. 最终 `design_inspect.related` 计数：exports=1、meshes=1、derived_cases=1、simulations=2。均为真实软件操作结果；1步/2步运行仅验证关系链和机械事实，不构成设计方案性能/收敛结论。

自动化测试覆盖完整 fake 导出→prepare→手工保存模拟→adopt→operating point→solver 派生→run→continue 链，并验证伪装/失败的 late job 不留下 simulation link。全套回归 108 passed。

## 5. 限制

- 只关联明确传入 design_id 的导出及其下游；旧导出、手工任意 CFturbo 路径、无 provenance 的清单保持未关联，不事后猜设计。
- 关联记录的是软件工件谱系，不是“这个设计更好/更可行”的结论。
- 文件路径可能在后续留存/GC 清理后失效；link 中的 id、哈希与关系仍保留为历史记录，需要实际文件时须在留存期内或重新导出/登记。
- export→run 的 provenance 声明依赖受控 sidecar/baseline/manifest 的哈希验证和使用 MCP 的 prepare/adopt/derive/run 链；不会阻止用户直接手工修改外部文件后脱离本链运行。
