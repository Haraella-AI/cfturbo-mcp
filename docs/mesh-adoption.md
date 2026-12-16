# 人工 GUI 网格的验证与登记：`sim_adopt_gui_mesh`

日期：2026-12-16

`sim_adopt_gui_mesh` 是辅助设计方向的第一个 A1 工作项。它把首次建网格留给用户在 SimericsMP+ GUI 中手工完成，只通过文件做校验、复制、固定哈希和登记。它不启动、恢复、置前、点击或键入 Simerics GUI，也不发送 Ctrl+S。

## 1. 工具分工

- `sim_mesh` 已从 MCP 工具注册与 worker 分派中移除，自动 GUI 驱动实现也已删除；历史未完成作业会失败并提示重新走手工网格登记流程。
- `sim_inspect_case` 对 `needs_gui_first_mesh` 或“已有 SGrd include 但未绑定”的手工保存文件返回 `manual_guidance`，说明需要手工做的软件步骤；不创建作业。
- `sim_prepare_case(fresh_spro)` 复制 fresh export 的 SPRO、SDSP、STL 到隔离目录，并在快照旁写 `<case_spro>.mesh-source.json`，记录原始导出 SPRO SHA-256、STL 清单/每个哈希/大小和几何摘要。
- `sim_adopt_gui_mesh(saved_spro, reference_spro=None)` 校验用户在 GUI 保存的 SPRO，生成新的隔离 case、`.mesh-manifest.json`，供 `sim_run` 固定输入并提交。

## 2. 推荐手工流程

1. 对 fresh CFturbo 导出调用 `sim_prepare_case(source_spro)`；立即保留返回的 `case_dir`、`case_spro` 和旁边的 `.mesh-source.json`。
2. 用户在 SimericsMP+ GUI 打开该 `case_spro`，等待自动首次体积网格完成，然后在 GUI 保存（例如 Ctrl+S）。
3. 保存后 Simerics 会把 SPRO 改写为包含 SGrd 的 mesh-ready 文件并生成 `.sgrd`。保持整个 prepared 目录不变：SPRO、原 STL 文件和 `.mesh-source.json` 必须一起保留。
4. 调用 `sim_inspect_case(saved_spro)` 可先看到 `mesh_ready=true`、`mesh_binding.bound=false` 及提示；再调用 `sim_adopt_gui_mesh(saved_spro)`。
5. 成功后使用返回值中的新 `case_spro` 调 `sim_run`。后续派生的运行工况工具应使用这个已绑定副本，而不是未绑定的手工保存目录。

也可在没有 prepared baseline 时使用 `sim_adopt_gui_mesh(saved_spro, reference_spro=<pristine fresh export>)`。`reference_spro` 必须是仍处于 `needs_gui_first_mesh` 的原始 fresh export，且其 STL 文件和 saved_spro 同目录的 STL 文件必须逐个名称/大小/SHA-256 一致。手工保存 SPRO 自身不能再作为 reference。

## 3. 防错和绑定规则

- 必须已 mesh-ready：SPRO 含且仅含一个存在的 `.sgrd` include，引用安全；否则报 `SIMERICS_MESH_FAILED`，需要手工确认网格完成/保存。
- SGrd 必须大于 1,000,000 字节（沿用既有机械完整性下限）；过小拒绝，不据此判断网格质量。
- 优先使用 prepared case 的 baseline 校验：保留的每个 STL 必须仍存在且哈希/大小与准备时一致，baseline 的几何摘要必须自洽。
- `reference_spro` 必须是 fresh export，不能是 GUI 保存后的 SPRO，也不能与 saved_spro 同一路径；prepared baseline 和显式 reference 同时给时必须一致，否则拒绝。
- 拒绝已存在有效 mesh binding 的 saved_spro，避免重复重绑定；拒绝来源缺失/几何变化。
- 校验通过后复制 SPRO+SGrd 到 `<stateDir>/cases/case_<timestamp>_<hex>/`，不改 saved 源目录；新副本固定 SPRO/SGrd 哈希，写 `.mesh-manifest.json`，校验回读。
- 返回 `provenance`（`prepared_case_baseline`、`pristine_reference_spro` 或两者一致）、`export_spro_sha256`、`geometry_sha256`、`stl_count`、case SPRO/SGrd 路径与哈希、manifest 和 `mesh_bound=true`。
- 这是文件来源/一致性绑定，不是对网格独立性、网格质量或 CFD 工程性能的认证。

## 4. 真实验证

本机 2026-12-16：

- 用真实 CFturbo 导出物（job `job_a6e7b1fb428b7c77` 的 `work/input.spro`，19 个 STL）调用 `sim_prepare_case`，生成 case `case_1797381047881379100_8ab88039` 和 baseline：
  - export SPRO SHA-256 `97a4fece…7eb2d1f`；
  - geometry SHA-256 `8f66a570…5d5ba0e`。
- 启动真实 SimericsMP+ GUI 打开该 prepared `input.spro`，等待其首次体积网格完成并手工 Ctrl+S。输出 `input.sgrd` 34,619,142 字节，SPRO 改写为 14,049 字节，baseline 保留。
- `sim_inspect_case(saved_spro)`：`mesh_state=mesh_ready_gui_saved`、`mesh_binding.bound=false`，指导指向 `sim_adopt_gui_mesh`。
- 调用 `sim_adopt_gui_mesh(saved_spro)` 成功：
  - `provenance=prepared_case_baseline`；
  - `mesh_bound=true`、STL count 19；
  - 新 case `case_1797381181369235400_43efa30f`，SPRO SHA-256 `c23e71b2…df662c5`，SGrd 34,619,142 字节。
- 对该 adopted case 调用真实 `sim_run(iterations=1, timeout_s=120)`：job `job_e55c08262bd784f0` 状态 `succeeded`，`mechanical_ok=true`、`iteration_count=1`。仅验证手工网格成功接入既有求解链，不作工程性能结论。

## 5. 限制

- 如果用户直接在唯一的原始导出文件上建网格并覆盖它，原始 fresh SPRO 已不存在，MCP 无法证明原始来源；应采用 `sim_prepare_case` 快照后手工建网格，或另留 pristine reference。
- 本工具要求 GUI 保存目录保留原 STL 和 baseline。若已删除这些文件，无法验证来源，需重新从 pristine export 准备并人工建网格。
- 旧的无 baseline 旧 case 若没有 STL，需重新准备；旧的有效 `.mesh-manifest.json` 绑定仍可被 `sim_inspect_case`、`sim_run` 和派生工具读取。`sim_mesh` 的自动 GUI 后端已删除，不再执行旧作业。
- MCP 只验证文件事实，不会确认 Simerics 界面是否真正完成网格，也不会自动修复 GUI 状态；遇到缺失或过小 SGrd 时由用户根据 `manual_guidance` 手工检查。
