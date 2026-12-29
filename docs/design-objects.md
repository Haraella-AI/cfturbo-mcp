# CFturbo 设计参数扩展与候选谱系

日期：2026-12-15

本轮在模型边界整改之后补齐设计侧基础：扩展参数目录到实际验证的叶轮主要尺寸，建立不可变 Design 快照与父子候选谱系。本轮完成时共 20 个 MCP 工具；仓库当前的工具全集为 **23 个**，完整清单与当前契约见 [README](../README.md) 和 [architecture.md](architecture.md)。

## 1. 当前可写参数

`cft_parameters` 只列出可交给 `cft_apply_updates` 的参数。所有单位都在参数 id 中明确，写入前转换为 CFturbo 内部单位；输出读自实际保存的 `.cft`，不是只相信请求值。

| 语义 id | CFturbo 元素 | 单位 | 含义 |
|---|---|---|---|
| `design.flow_rate_m3s` | `DesignPoint_Pump/QFlow` | m³/s | 设计体积流量 |
| `design.flow_rate_m3h` | `DesignPoint_Pump/QFlow` | m³/h | 同一元素的单位别名 |
| `design.head_m` | `DesignPoint_Pump/Head` | m | 设计扬程 |
| `design.speed_rpm` | `DesignPoint_Pump/nRot` | rpm | 设计转速 |
| `design.speed_rps` | `DesignPoint_Pump/nRot` | /s | 同一元素的 CFturbo 内部单位别名 |
| `design.inlet_total_pressure_pa` | `DesignPoint_Pump/ptInlet` | Pa | 设计点入口总压 |
| `impeller.outlet_diameter_m` | `PolyList_CFturboDesign/CFturboDesign_RadialImpeller/MainDimensions/MainDimensionsElement/d2` | m | 叶轮出口直径 `d2` |
| `impeller.outlet_width_m` | 同上 / `b2` | m | 叶轮出口宽度 `b2` |
| `impeller.suction_diameter_m` | 同上 / `dS` | m | 进口吸入直径 `dS` |
| `impeller.hub_diameter_m` | 同上 / `dH` | m | 轮毂直径 `dH` |
| `impeller.blade_count` | .../`BladeProperties/nBl` | 片 | 主叶片数量（整数） |
| `impeller.blade_angle_le_deg` | .../`BladeProperties/BladePropsArray/BladePropsML/Beta1` | deg | 均匀前缘叶片角；写入内部 rad，hub/shroud 索引 0/4 同值 |
| `impeller.blade_angle_te_deg` | .../`BladePropsArray/BladePropsML/Beta2` | deg | 均匀尾缘叶片角；写入内部 rad，hub/shroud 索引 0/4 同值 |
| `impeller.blade_angle_le_hub_deg` | .../`BladePropsML/Beta1` 索引 0 | deg | 前缘轮毂侧叶片角 |
| `impeller.blade_angle_le_shroud_deg` | .../`BladePropsML/Beta1` 索引 4 | deg | 前缘轮盖侧叶片角 |
| `impeller.blade_angle_te_hub_deg` | .../`BladePropsML/Beta2` 索引 0 | deg | 尾缘轮毂侧叶片角 |
| `impeller.blade_angle_te_shroud_deg` | .../`BladePropsML/Beta2` 索引 4 | deg | 尾缘轮盖侧叶片角 |
| `volute.swirl_exponent` | `PolyList_CFturboDesign/CFturboDesign_OutletVolute/SpiralCasing/SwirlExp` | 1 | 蜗壳螺旋流动指数 |
| `volute.wrap_angle_deg` | .../`SpiralCasing/Angle` | deg | 蜗壳包角（内部 rad） |
| `volute.diffuser_diameter_m` | .../`SpiralCasingDiff/Diameter` | m | 出口扩散段直径 |
| `volute.diffuser_growth_ratio` | .../`SpiralCasingDiff/GrowthRatio` | 1 | 出口扩散段增长率（≥0） |
| `volute.diffuser_height_offset_m` | .../`SpiralCasingDiff/HeightOffset` | m | 出口扩散段高度偏移（≥0） |
| `volute.cutwater_phi_deg` | .../`SpiralCasingCutwater/PhiT0` | deg | 隔舌角位置 PhiT0（内部 rad） |
| `inlet.loss_coefficient` | `PolyList_CFturboDesign/CFturboDesign_Stator/MainDimensionsElement/LossCoefficient` | 1 | 进口段损失系数（仅 `StatorLossType=Zeta` 时适用，≥0） |

同一 CFturbo 元素的两个单位别名同时传入会被拒绝；未知 id、非正尺寸、非有限值、非整数叶片数会被参数校验拒绝。CFturbo 自身的设计模式、几何约束和自动计算可能修正请求值：工具比较 `.cft-res` 与保存项目，返回 `requested`、`realized`、`adjusted`，不会把请求值当作实际值。更新叶轮参数时，批处理 XML 的组件 `Name` 从源工程实际保存的 `CFturboDesign_RadialImpeller` 组件读取（例如 `Name="[Impeller_1]"`）；组件缺失、不唯一或没有可用 `Name` 时作业失败并给出原因，不再回退到硬编码的 `Impeller`。batch 节点上的 `Index="1"` 按 CFturbo 模板约定写入，源工程实际保存的 `Index="0"`（以及 `.cft-res` 回显的 `0`）作为只读事实由 `observed.impeller.component_index` 返回，不直接照抄进 batch。

更新结果还包含：

- `geometry_diff`：保存前后实际几何的差异，包括 d2/b2/dS/dH、叶片数、β₁/β₂ 的 hub/shroud 角度（度）、蜗壳 SwirlExp/wrap angle/扩散段 Diameter/GrowthRatio/HeightOffset/隔舌 PhiT0、进口段损失系数、主尺寸与叶片/蜗壳自动更新标志、选择模式；
- `cf_turbo_hints`：CFturbo 日志中 `[INFO] ... Hints available:` 段的原始提示文本（例如自动叶片角仍处于激活状态）；`cf_turbo_warning_lines` 继续只收集 `[WARN]`/`[ERROR]`；
- `mode_consistency`：若在 `MainDimensionsElement/AutoUpdate=False` 下手动写入几何，但工程仍保留 `d2Type=Psi`/`b2Type=b2d2`/`dsType=Eps` 等派生选择模式及旧系数，则返回 `warnings` 与 `retained_derived_inputs`，提示后续启用自动更新可能重算 d2/b2/dS。工具只报告事实，不静默修改这些系数。

### 可选的 1D 性能与几何约束输出

`cft_apply_updates` 有两个可选开关（默认 `False`，保持单点改参的既有行为与耗时）：

- `include_performance_1d=True`：在同一 batch 中增加 `PerformanceData` 导出，产生 `performance.cft-pp`（作为工件 `design.performance.cft-pp` 归档）。结果 `performance_1d` 包含 `evidence_level="1D"`、`curves`（CFturbo 原始效率/总压差对质量流曲线，x 单位 kg/s、效率 %、总压差 bar）、`design_point`（仅当保存工程 `FlowMode == "Volume flow (total)"` 时，用实际 `QFlow` 与 `FluidRho` 计算质量流，在导出点间线性插值；其它流量模式不做换算和插值，设计点字段为 `null` 并在 `notes` 说明原因；不向曲线范围外外推，仅在约 1e-12 相对量级的端点浮点舍入内夹到端点值）。`head_m` 由 `total_pressure_diff_bar * 1e5 / (density_kg_m3 * 9.80665)` 换算，公式随结果返回。
- `include_geometry_constraints=True`：在同一 batch 中请求 CFturbo `<Output>`，解析 `.cft-res` 的 `Output` 段并返回 `geometry_constraints`：`max_sphere_radius_m`、`blade_to_blade_distance_le_m`、`blade_to_blade_distance_te_m`、`hub_to_shroud_distance_te_m`（全部 m，`evidence_level="1D"`）。请求后若 CFturbo 未返回任一项，作业失败并列出缺失字段。

任一开关开启时，作业结果顶层带 `evidence_level="1D"`；子 Design 的 `changes` 保存 `evidence_level`、`geometry_constraints` 和 `performance_1d_summary`（性能摘要含 design_point，不复制整条曲线到谱系记录）；完整 `.cft-pp` 曲线仍保存在作业工件和作业结果中。这是 CFturbo 1D 设计/几何预测，不是三维 CFD 或试验结果，不能据此宣称整泵效率或节能收益。

### 多候选批量评估

`cft_evaluate_candidates(candidates, source_cft|parent_design_id, ...)` 在一次作业内按输入顺序独立评估最多 200 个候选（每个候选 `{"label": ..., "updates": {...}}`，均相对于同一源快照，不串联继承）。每点位于 `jobs/<job_id>/work/points/NNN/`，使用独立的 `input.cft`、batch、`.cft-res`、`.cft-pp` 与日志。

- 每个成功点返回 `performance_1d.design_point`（如开启）、`geometry_constraints`（如开启）、`geometry_diff`、`mode_consistency`、realized/adjusted、`design_id`（如传 parent）与文件路径；完整曲线保存在该点 `.cft-pp` 文件，不复制到汇总行；
- 单点 `WorkflowValidationError` 只把该点标为 `status="failed"` 并记录错误，作业继续后续候选；基础设施/取消错误仍中止作业；
- 每完成一点即覆盖写入 `candidates_checkpoint.json`、`candidates_results.json`、`candidates_results.csv`（CSV 使用 UTF-8 BOM，列包含 eta/head、几何约束、关键 realized 尺寸、design_id、error），最终全部归档为 `batch.checkpoint.json`、`batch.summary.json`、`batch.summary.csv`；
- 取消时保留已完成点的 checkpoint/汇总工件并抛出 `JOB_CANCELLED`；该作业所有暂存子 Design 由 worker 回滚为 inactive，不污染谱系；
- 传入 `parent_design_id` 时，每个成功候选调用 `record_candidate` 插入各自不可变子 Design（`changes` 含 `candidate_index` 与 `candidate_label`）；`designs` 表允许同一 `created_by_job_id` 对应多个候选行；
- 多候选请求复用一次性手动 worker：非最后一点的请求带 `drain_grace_s`，交互式 PowerShell worker 在 `-Once` 模式下等待下一点请求而不是立即退出；最后一点不带 drain，窗口按原逻辑关闭。持续处理多作业仍可用常驻模式；
- 批量结果顶层 `evidence_level="1D"`；工具不做候选排序、最优选择或工程结论，模型/用户依据原始指标自行判断。

参数表来自本机 CFturbo 2026.2.2.135 的 Batch mode 导出模板和真实运行验证：叶片角数组沿用既有 119 点 batch 模板的 `Count=5`/索引 0、4 写法；**真实 batch 验证（2026-12-29）** 确认 `SpiralCasing/SwirlExp`、`SpiralCasing/Angle`、`SpiralCasingDiff/Diameter`、`SpiralCasingDiff/GrowthRatio`、`SpiralCasingDiff/HeightOffset`、`SpiralCasingCutwater/PhiT0` 与 `[Stator_1]/MainDimensionsElement/LossCoefficient` 可写入并由保存工程回读。同一轮真实验证中，CFturbo 对 `<Updates>` 中的 `BladePropsML/s1`、`s2`、`DraftAngleLE`、`DraftAngleTE`、`MainDimensionsElement/EtaH`（以及 EtaMot/EtaS 等同族字段）、`SpiralCasing/cu` 返回 `No match for batch parameter found`，因此这些字段**没有**登记为可写参数（包括早期仅通过单测的 ηh/ηv/ηm 预设已移除）。其余未列入的角度、系数、厚度、效率或任意其它 XML 字段仍不开放；后续只有拿到 CFturbo 生成模板中确认存在并完成真实保存回归后才登记。

**整机组件寻址与自动解锁**：`cft_apply_updates`/`cft_evaluate_candidates` 支持在同一个 batch 中同时更新叶轮、`CFturboDesign_Stator`（进口段）与 `CFturboDesign_OutletVolute`（蜗壳及出口扩散段）。组件节点按源工程实际保存的 `Name` 寻址（如 `[Stator_1]`、`[Volute_1]`），batch 中 `Index` 沿用 CFturbo 模板约定的 `"1"`。当更新请求包含任一 `volute.*` 参数时，服务先在独立工作副本中把 `SpiralCasing/AutoUpdate` 置为 `False`（源 Design 不变），并在结果/Design `changes.manual_unlock` 中记录 `{"SpiralCasing.AutoUpdate": {"before": ..., "after": ...}}`；`batch_inputs` 在 `AutoUpdate=True` 时对 6 个蜗壳参数返回 `requires_unlock=true`。`components` 缺失、不唯一、无名或蜗壳 `AutoUpdate` 未知时，`batch_inputs` 分别返回 `volute_not_present`/`multiple_volutes_not_addressable`/`volute_component_name_missing`/`volute_auto_update_mode_unknown`，提交时直接拒绝；进口段同理（`inlet_not_present` 等），且 `inlet.loss_coefficient` 只在 `StatorLossType=Zeta` 时可用（否则 `unsupported_stator_loss_type_for_loss_coefficient`）。真实批量验证（11.cft）：swirl exponent、wrap angle、扩散段 Diameter/GrowthRatio/HeightOffset、cutwater PhiT0、inlet LossCoefficient 均 realized 精确且保存工程回读一致；`cu` 因被判为不可 batch 写入被拒绝为参数。

**wrap angle 与 HeightOffset 的冲突（真实 CFturbo 2026.2 行为）**：把 `volute.wrap_angle_deg` 改为非 360° 后，CFturbo 保存工程时会移除 `SpiralCasingDiff/HeightOffset` 字段（真实测试：350° 输出中 `SpiralCasingDiff` 不再含 `HeightOffset`；随后对该子 Design 的 HeightOffset 请求也自然不可用）。因此若同一请求同时包含 `volute.wrap_angle_deg`（值非 360°）与 `volute.diffuser_height_offset_m`，提交校验会直接报 `INVALID_PARAMETER` 并说明：先单独更新 HeightOffset（wrap angle 保持 360°），或从该请求中去掉 HeightOffset。wrap angle=360° 时两者可同时提交。`wrap_angle_deg` 单独修改（含 350°/355°）已验证 realized 精确。

当前开放均匀 β₁/β₂ 以及独立 hub/shroud 四个分点位参数。**适用性以叶片几何模式为准（真实 CFturbo 2026.2 验证）**：分点位分布只存在于 3D 叶片几何——`BladeProperties/Geometry` 为 `FreeForm` 或 `RuledSurface` 且 `BetaModeLE/TE` 为 `Linear`（2 个端点）或 `User`（5~6 个点）；`Cylindrical`/`Radial`/`Curved`/`Straight` 等 2D 叶片只存单一均匀 β（`BetaModeLE/TE` 缺失、数组仅索引 0），CFturbo 会忽略索引 4 并把分点位请求折叠为均匀值。对这类工程 `batch_inputs` 把 4 个分点位参数标为 `blade_geometry_mode_has_no_spanwise_distribution`（`observed_mode` 为实际几何模式），`cft_apply_updates`/`cft_evaluate_candidates` 在提交时以 `INVALID_PARAMETER` 拒绝；`cft_parameters` 是静态目录，仍需以 `design_inspect.batch_inputs` 为准。示例工程 `CP nq31`（RuledSurface, Linear）上已真实验证：只改 shroud 时 realized 精确、hub 保留；再从该子 Design 只改 hub 时 shroud 保留。

均匀参数写索引 0/4 同值（若源数组为 `User` 多点分布，则把已有全部索引写为同值）；分点位参数按索引合并写入——只改一侧时保留源工程另一侧值，同时传均匀与分点位参数会报冲突。写入任一 β 参数时，服务先在独立工作副本中把对应 `AutoUpdate1`/`AutoUpdate2` 置为 `False`（源 Design 工件不变），并在结果 `manual_unlock` 与 Design `changes.manual_unlock` 记录 before/after；在 `AutoUpdate1/2=True` 的 `FreeForm` 示例 `CP nq37` 上已真实验证自动解锁后 shroud 修改生效。`batch_inputs` 对 `AutoUpdate1/2=True` 的角度参数给出 `requires_unlock=true`。CFturbo 对均匀数组的回显可能只保留索引 0；校验以保存工程 `.cft` 中的数组为准补全。

`cft_prepare_manual_design` 可关闭主尺寸自动更新并把 `d2Type/b2Type` 切为 `NONE`、关闭叶片角自动更新，并用 `manual_efficiency=True` 关闭 `ParaEffAutoUpdate`（效率预设本身不通过 batch 写入）；它只创建新的不可变 Design 副本，不改源文件、不运行 CFturbo，也不保证 1D 性能未变。**真实验证（新版多组件 `11.cft`）**：手动化副本重放 1D 与基线完全一致（η=78.8647971048917%，H=30.044732944250267 m），但 CFturbo 批处理保存后把 `d2Type/b2Type` 由 `NONE` 重新规范化为 `Psi/b2d2`（`AutoUpdate` 保持 `False`）；更新结果通过 `geometry_diff` 报告该变化，`mode_consistency.warnings` 提示派生系数仍保留。不要把 `NONE` 视为经 CFturbo 保存后仍持久的状态；此外 CFturbo 批处理参数明确不支持 `BladeProperties/BetaModeLE/TE`（会报 `No match for batch parameter found`），不要在 batch `<Updates>` 中写入这两个字段。叶片厚度 `s1/s2`、前/尾缘 DraftAngle、包角 φTE/φLE、Lean/Rake 等不是当前 CFturbo batch 可写字段，仍不开放；`ψ`/`b2/d2`/`ε` 作为派生选择系数仍只读并由 `mode_consistency` 诊断提示。

### 读取到的实际几何

`design_inspect` 除全部单位明确参数外，还返回只读的 `geometry`：`outlet_diameter_m`、`outlet_width_m`、`suction_diameter_m`、`hub_diameter_m`、`blade_count`。这些值来自保存项目的实际字段，可用于确认 CFturbo 自动调整后的几何，不代表网格或 CFD 性能结论。

## 2. Design 对象

每个 Design 是内容寻址工件库中的一个不可变 `.cft` 快照，SQLite `designs` 表记录：

- `design_id`（`dsg_` + 16 位十六进制）、`label`、可选 `note`；
- `origin`：`register`（根）、`fork`（候选分叉）、`update`（CFturbo 明确更新后的子节点）、`manualize`（`cft_prepare_manual_design` 生成的手动模式副本）；
- `parent_design_id` 与 `created_by_job_id`；
- `.cft` 工件的路径、SHA-256、字节数；
- `changes`：更新请求、实际值、调整项，以及 `geometry_diff`、`mode_consistency`、`cf_turbo_hints`、`manual_unlock`、`geometry_constraints`、`performance_1d_summary`、`evidence_level`（仅实际存在的字段；`update` 节点）；`manualize` 节点记录 `manualization` 的逐字段 before/after。

`design_register(source_cft, label, note)` 复制并登记已有 `.cft` 为根；`candidate_fork(parent_design_id, label, note)` 新建子 Design 但共享父的同一不可变字节和哈希，不运行 CFturbo、不改参数。`design_inspect(design_id=...)` 读取存储的快照和实际值，并列出祖先（root→parent）与直接子节点；`design_inspect(source_cft=...)` 只读查看未登记文件，不创建 Design。

## 3. 记录一条候选更新

有两种明确方式提交 CFturbo 更新：

1. `cft_apply_updates(updates, source_cft=...)`：保持原有路径调用，不自动创建 Design；
2. `cft_apply_updates(updates, parent_design_id=...)`：从已登记父快照读取源文件（也可同时传 `source_cft`，但必须与父快照 SHA-256 相同）。成功后不可变输出登记为父的直接子 Design，保存 `requested/realized/adjusted`、几何差异与诊断信息、job id；失败或取消不会增加候选节点。

推荐流程：

```text
design_register(existing.cft) → root design_id
candidate_fork(root_id, label="d2 改型") → candidate design_id
cft_apply_updates({"impeller.outlet_diameter_m": 0.315}, parent_design_id=candidate_id)
→ job_get / terminal worker → 成功后得到子 design_id
design_inspect(子 design_id) → 实际参数、几何、变更和完整祖先
```

后续 `cft_export_simerics` 可传 `design_id` 直接导出该不可变 Design 的工件（也可按 `source_cft` 路径调用）；两者同时传入时字节哈希必须一致。导出与更新一样是异步作业：提交后先拿 `job_id`/`terminal_command`，通过 `job_get` 获取结果；成功导出会记录来源与下游 provenance 关联。

## 4. 当前边界

- 只做不可变设计记录和谱系，不评价哪个候选更好，不自动选择父前提或续算路径。
- `candidate_fork` 是同一项目的候选身份分支；真正改变几何要由模型显式调用 `cft_apply_updates`。
- 不是任意几何/叶型编辑器；当前只开放实际可用且验证过的设计点/主要尺寸/叶片数字段。
- 修改参数后 CFturbo 会重建项目内部几何；必须另经 `cft_export_simerics`（`job_get` 获取结果）→ 用户手工在 Simerics GUI 首次建网格并保存 → `sim_adopt_gui_mesh` 登记 → `sim_run` 才能得到新几何的 CFD 结果，参数保存成功不等于性能或网格质量合格。
- CFturbo 仍在手工打开的 Windows Terminal 中由一次性 worker 执行；更新结果用 `cf_turbo_warning_lines` 展示 `update.log` 的原始 `[WARN]`/`[ERROR]` 行，用 `cf_turbo_hints` 展示 `INFO` 级提示，用 `geometry_diff` 与 `mode_consistency` 展示实际保存几何及模式一致性问题，模型可据此判断是否需要进一步检查。

## 5. 真实 CFturbo 验证（本机 2026.2.2.135）

真实状态目录 `.runtime-dsh` 中：

- 根 Design `dsg_8fae34a94f819209`：寄存器登记 CP nq31 源项目，快照 SHA-256 `fa171010…12059cd`；
- fork `dsg_dcfa38992fe5a842`：共享根工件；
- `job_579f2663cddc650f` → 子 `dsg_a29d5a0ab3d6bd66`：请求并实际保存 `d2=0.315 m`，验证主要尺寸更新和候选记录；
- `job_c58e90057362b0e4` → 子 `dsg_4e3e01d35dada56d`：请求并实际保存 `nBl=8`、`nRot=60 /s`（3600 rpm）；验证整数与转速；
- `job_fe7b8d0f212f0ff5` → 子 `dsg_3fbb03c2db01d38c`：请求并实际保存 `b2=0.024 m`、`dS=0.165 m`、`dH=0.09 m`、`ptInlet=205000 Pa`；真实日志含两条叶轮子午面轮廓不连续警告，已进入 `cf_turbo_warning_lines` 与更新日志，工具不判断其工程后果。

这些作业均为真实 CFturbo batch Save，输出项目值与 `.cft-res` 回显逐项校验一致，且 `design_inspect` 显示 root→fork→三次更新→子节点的完整祖先。它们验证的是参数/谱系执行链，不是新的水力设计性能；没有把测试候选外推到 CP nq31 基线。
