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

同一 CFturbo 元素的两个单位别名同时传入会被拒绝；未知 id、非正尺寸、非有限值、非整数叶片数会被参数校验拒绝。CFturbo 自身的设计模式、几何约束和自动计算可能修正请求值：工具比较 `.cft-res` 与保存项目，返回 `requested`、`realized`、`adjusted`，不会把请求值当作实际值。

参数表来自本机 CFturbo 2026.2.2.135 的 Batch mode 导出模板和真实运行验证。不能在此项目模式下作为输入的角度、系数、效率或任意其它 XML 字段没有列入可写目录；后续只有生成模板中确认存在并完成真实保存回归后才开放。

### 读取到的实际几何

`design_inspect` 除全部单位明确参数外，还返回只读的 `geometry`：`outlet_diameter_m`、`outlet_width_m`、`suction_diameter_m`、`hub_diameter_m`、`blade_count`。这些值来自保存项目的实际字段，可用于确认 CFturbo 自动调整后的几何，不代表网格或 CFD 性能结论。

## 2. Design 对象

每个 Design 是内容寻址工件库中的一个不可变 `.cft` 快照，SQLite `designs` 表记录：

- `design_id`（`dsg_` + 16 位十六进制）、`label`、可选 `note`；
- `origin`：`register`（根）、`fork`（候选分叉）、`update`（CFturbo 明确更新后的子节点）；
- `parent_design_id` 与 `created_by_job_id`；
- `.cft` 工件的路径、SHA-256、字节数；
- `changes`：更新请求、实际值、调整项（仅 `update` 节点）。

`design_register(source_cft, label, note)` 复制并登记已有 `.cft` 为根；`candidate_fork(parent_design_id, label, note)` 新建子 Design 但共享父的同一不可变字节和哈希，不运行 CFturbo、不改参数。`design_inspect(design_id=...)` 读取存储的快照和实际值，并列出祖先（root→parent）与直接子节点；`design_inspect(source_cft=...)` 只读查看未登记文件，不创建 Design。

## 3. 记录一条候选更新

有两种明确方式提交 CFturbo 更新：

1. `cft_apply_updates(updates, source_cft=...)`：保持原有路径调用，不自动创建 Design；
2. `cft_apply_updates(updates, parent_design_id=...)`：从已登记父快照读取源文件（也可同时传 `source_cft`，但必须与父快照 SHA-256 相同）。成功后不可变输出登记为父的直接子 Design，保存 `requested/realized/adjusted` 与 job id；失败或取消不会增加候选节点。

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
- CFturbo 仍在手工打开的 Windows Terminal 中由一次性 worker 执行；更新结果新增 `cf_turbo_warning_lines` 展示 `update.log` 的原始 `[WARN]`/`[ERROR]` 行，模型可据此判断是否需要进一步检查。

## 5. 真实 CFturbo 验证（本机 2026.2.2.135）

真实状态目录 `.runtime-dsh` 中：

- 根 Design `dsg_8fae34a94f819209`：寄存器登记 CP nq31 源项目，快照 SHA-256 `fa171010…12059cd`；
- fork `dsg_dcfa38992fe5a842`：共享根工件；
- `job_579f2663cddc650f` → 子 `dsg_a29d5a0ab3d6bd66`：请求并实际保存 `d2=0.315 m`，验证主要尺寸更新和候选记录；
- `job_c58e90057362b0e4` → 子 `dsg_4e3e01d35dada56d`：请求并实际保存 `nBl=8`、`nRot=60 /s`（3600 rpm）；验证整数与转速；
- `job_fe7b8d0f212f0ff5` → 子 `dsg_3fbb03c2db01d38c`：请求并实际保存 `b2=0.024 m`、`dS=0.165 m`、`dH=0.09 m`、`ptInlet=205000 Pa`；真实日志含两条叶轮子午面轮廓不连续警告，已进入 `cf_turbo_warning_lines` 与更新日志，工具不判断其工程后果。

这些作业均为真实 CFturbo batch Save，输出项目值与 `.cft-res` 回显逐项校验一致，且 `design_inspect` 显示 root→fork→三次更新→子节点的完整祖先。它们验证的是参数/谱系执行链，不是新的水力设计性能；没有把测试候选外推到 CP nq31 基线。
