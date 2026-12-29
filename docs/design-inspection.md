# CFturbo 项目级设计检查（A2）

日期：2026-12-16

`design_inspect` 是辅助设计方向的核心只读信息入口。它继续支持已登记 `design_id` 或未登记 `source_cft`（恰好一个），不注册、不运行 CFturbo、不修改文件。在原有哈希、单位明确参数、几何、更新变更与候选谱系基础上，新增项目级观察和当前项目的 batch 输入可用性。

## 1. 新增输出

### `project`

保留 `path`、`sha256`、`version`、`title`、`project_type`、`current_design_index`，新增 `components`：读取 `PolyList_CFturboDesign` 中实际组件，返回 `tag`、`name`、`index`（CFturbo 项目文件中的结构事实）。

### `observed`

只读、不声明为可写输入，按实际 XML 字段读取；缺失为 `null`，不猜。

- `design_point`：能量模式 `EnergyMode`、流量模式 `FlowMode`、旋转方向、入口旋流模式、流体模型、入口总温 K、轮毂/轮盖旋流角 rad。
- `impeller`：是否存在径向叶轮；组件名字、`component_index`、工程中径向叶轮组件数量 `component_count`、style `Type`、是否无盖、是否含分流叶片、主尺寸自动更新 `AutoUpdate`、参数自动更新、是否有备选转速、d2 的当前选择模式 `d2Type`、b2 的 `b2Type`、dS 的 `dsType`；只读的 Psi 工作系数、b2/d2 出口宽度比、ε 入口系数、液力/容积/机械效率；叶片数、β₁/β₂ 的 hub/shroud 角度（`blade_angle_leading_edge_deg`、`blade_angle_trailing_edge_deg`，键为 CFturbo 数组索引 `0`/`4`，单位度）及 BladeProperties 的两个自动更新标志。
- `fluid`：原样返回 CFturbo `FluidLiquid` 的数值字段（当前包括 `FluidCp`、`FluidRho`、`FluidVapPressure`、`FluidVisc`、`FluidLambda`）；保留字段名，不凭字段名猜单位或物性定义。

原有 `geometry` 保留实际 d2/b2/dS/dH/叶片数的方便读取形式；原有 `parameters` 保留所有已注册单位明确值。

### `batch_inputs`

对服务器注册的每个语义参数，按**当前保存项目**给出：

- `available`：目前可以按已知 CFturbo 2026.2 batch 方式使用的参数 id、单位、组和实际元素路径；
- `unavailable`：参数 id、元素路径、原因代码；相关时附实际观察到的模式 `observed_mode`；
- `target_component`：batch 实际寻址的径向叶轮组件 `tag`/`name`/`index`（无径向叶轮时为 `null`）；
- `basis`：说明这是元素存在性 + 组件可寻址性 + 已确认模式下的软件能力判断。

当前判断口径（保守）：

1. 元素必须在实际项目中存在且可解析，否则 `element_not_present_in_saved_project`。
2. 流量参数 `QFlow` 仅当实际 `FlowMode == "Volume flow (total)"` 可用；其它流量模式标记 `unsupported_flow_mode_for_volume_flow_parameter`，不猜换算之后是否仍为同一设计点。
3. 设计扬程 `Head` 仅当 `EnergyMode == "Head"` 可用；其它能量模式标记 `unsupported_energy_mode_for_head_parameter`。
4. 转速与入口总压字段存在即可用。
5. 所有叶轮参数都要求工程中恰好存在一个 `CFturboDesign_RadialImpeller` 组件，且其保存的 `Name` 属性非空；否则分别标记 `multiple_radial_impellers_not_addressable` 或 `impeller_component_name_missing`。batch 不再使用硬编码的 `Name="Impeller"`，因此 `[Impeller_1]` 这类重命名组件也能被正确寻址。batch 节点的 `Index="1"` 按 CFturbo 模板约定写入；`observed.impeller.component_index` 保留工程实际保存的 `Index`（例如 `0`），二者含义不同。
6. d2/b2/dS/dH 还要求 `MainDimensionsElement/AutoUpdate is False`（手动/关闭自动更新），同时对应尺寸值存在。`True` 时标记 `main_dimensions_auto_update_enabled`；缺失或未知时标记 `main_dimensions_auto_update_mode_unknown`，不作为可用输入。
7. 叶片数 `BladeProperties/nBl` 要求径向叶轮可寻址且字段存在；整数与正值校验仍由 `cft_apply_updates` 执行。`AutoUpdate1/2=True` 不影响 nBl 可写，但更新结果会通过 `cf_turbo_hints` 与 `geometry_diff` 报告自动叶片角变化。
8. 叶片角参数（均匀 `impeller.blade_angle_le_deg` / `te_deg` 与独立 `..._hub_deg` / `..._shroud_deg`，对应 Beta1/Beta2，deg→内部 rad）：只要对应 `AutoUpdate1`/`AutoUpdate2` 明确为 `True`，参数仍列为 available 并附 `requires_unlock=true`（更新作业会自动解锁并记录 `manual_unlock`）；缺失或未知标记 `blade_property_auto_update_mode_unknown`。`cft_prepare_manual_design` 也可预先创建已解锁的 Design 副本。**分点位（hub/shroud）参数额外要求 3D 叶片几何**：`BladeProperties/Geometry` 必须为 `FreeForm` 或 `RuledSurface`（`BetaModeLE/TE` 为 `Linear`/`User`；几何模式缺失时以 BetaMode 判断）；`Cylindrical`/`Radial`/`Curved`/`Straight` 等 2D 叶片只有单一均匀 β，`batch_inputs` 对 4 个分点位参数返回 `reason=blade_geometry_mode_has_no_spanwise_distribution`、`observed_mode=<Geometry>`，`cft_apply_updates`/`cft_evaluate_candidates` 会在提交时以 `INVALID_PARAMETER` 拒绝；均匀 β 参数不受影响。
9. 蜗壳参数（`volute.swirl_exponent` / `wrap_angle_deg` / `diffuser_diameter_m` / `diffuser_growth_ratio` / `diffuser_height_offset_m` / `cutwater_phi_deg`）要求工程中恰好存在一个 `CFturboDesign_OutletVolute` 且其保存的 `Name` 非空；否则分别标记 `volute_not_present` / `multiple_volutes_not_addressable` / `volute_component_name_missing`。`SpiralCasing/AutoUpdate` 为 `True` 时仍列为 available 并附 `requires_unlock=true`（更新作业会自动在独立工作副本中关闭并记录 `manual_unlock`）；缺失或未知标记 `volute_auto_update_mode_unknown`。此外，CFturbo 2026.2 在 wrap angle 非 360° 时会移除 `SpiralCasingDiff/HeightOffset`：保存工程不含该元素时 `diffuser_height_offset_m` 按元素缺失不可用；同一请求若同时传 `wrap_angle_deg`（非 360°）与 `diffuser_height_offset_m`，提交时直接报 `INVALID_PARAMETER`（先单独改 HeightOffset，保持 wrap angle=360°，或去掉 HeightOffset）。
10. 进口段参数 `inlet.loss_coefficient` 要求工程中恰好存在一个 `CFturboDesign_Stator` 且其 `Name` 非空，并且 `StatorLossType=Zeta`；其它损失类型标记 `unsupported_stator_loss_type_for_loss_coefficient`（`observed_mode` 为实际损失类型）。
11. 真实 CFturbo 2026.2 batch 验证（`No match for batch parameter found`）表明 `BladePropsML/s1`、`s2`、`DraftAngleLE/TE`、`MainDimensionsElement/EtaH/EtaV/EtaM/EtaMot/EtaS` 与 `SpiralCasing/cu` 不在 batch 可更新集合中，因此没有对应的可写参数 id；`cft_parameters` 不列出它们。

别名（如 m³/s 与 m³/h、rpm 与 /s）分别列出，但指向同一元素，调用更新时仍不能同时提交两个别名。`batch_inputs` 是软件操作能力，不是“该参数应取什么工程值”的建议，也不是对性能的预测。

## 2. 真实 CP nq31 项目结果

2026-12-16 对真实源项目登记 `dsg_8fae34a94f819209` 检查：

- 版本 2026.2，项目类型 Pump，当前设计索引 2；
- 组件：`Stator/PipeIn`（index 0）、`RadialImpeller/Impeller`（1）、`OutletVolute/Volute`（2）；
- 流量模式 `Volume flow (total)`、能量模式 `Head`、旋流 `Swirlangle`、流体 `Constant`；
- 径向叶轮 `Standard`，`main_dimensions_auto_update=false`，当前 d2 选择模式 `Psi`、b2 为 `b2d2`、dS 为 `Eps`；
- observed：Psi 0.95、b2/d2 0.092、Eps 0.142、EtaH 0.926、EtaV 0.972、EtaM 0.992、nBl 7，`FluidRho=998.2`、`FluidVapPressure=2340` 等；
- 当时 `batch_inputs.available` 为全部 11 个注册语义 id，`unavailable=[]`（2026-12-16 的目录规模；后续新增的叶片角/蜗壳/进口段参数按上述规则另判）。

这里的 Psi 等作为只读观察出现；不据此把它们列入全局可写目录，因为实际 batch 模板未提供它们。

## 3. 限制

- `batch_inputs` 不是调用 CFturbo 动态生成 batch 模板；它依据实际保存值/模式和已用 CFturbo 2026.2 生成模板验证过的规则。版本升级或未验证的新模式可能改变可用性，此时保守标记 unavailable/unknown，仍应由真实 batch 回归确认。
- `mode_consistency` 是机械一致性诊断：手动几何 + 保留派生选择模式/旧系数只做警告，不自动改系数；`cf_turbo_hints` 是日志原文，不代表工程结论。
- `observed.fluid` 保留 CFturbo 内部字段名；没有可靠单位说明的字段不提供物性结论。
- 读取没有改变原有“不自动选择工程方案、不输出性能 verdict”的边界；它是文件与软件状态信息，不是设计质量判断。
