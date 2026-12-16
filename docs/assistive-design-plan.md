# 辅助设计方向调整与后续工作计划

日期：2026-12-15

状态：**计划执行中，A1、A2、A3、B1、B2、B3 已完成（2026-12-16）。**本计划基于最新方向：CFturbo 没有开放 API，GUI 自动化成本高；MCP 的定位改为辅助设计，优先提供信息、检查、解析和脚本可完成的操作。只能通过 GUI 完成的操作不实现自动化，改为明确的人工操作建议。

## 1. 当前基线

- 当前 20 个 MCP 工具，最近一次回归为 Python 85 passed；Ruff、Mypy 通过。
- 已完成 CFturbo 设计参数扩展：设计流量、扬程、转速、入口总压，以及叶轮 `d2`、`b2`、`dS`、`dH`、叶片数。参数来自 CFturbo 2026.2 实际 batch 模板并经过真实保存验证。
- 已完成不可变 Design 快照与父子候选谱系：`design_register`、`design_inspect`、`candidate_fork`；`cft_apply_updates(parent_design_id=...)` 成功后记录实际生效值和调整项。
- Simerics 侧已有案例检查、隔离快照、脚本化求解/续算、原始结果解析、流量曲线与 NPSH 批量执行。
- 当前唯一直接操作 GUI 的自动化是 `sim_mesh`：自动打开 Simerics GUI、等待建网格、发送 Ctrl+S、保存退出。它是 Simerics GUI 而不是 CFturbo GUI，但仍属于本计划要退出主流程的高维护成本自动化。

## 2. 原则与边界

1. **信息优先**：读取已有项目、查看当前模式、检查文件关系、解析已有结果，比自动生成更多操作更有价值。
2. **脚本可做则保留**：CFturbo batch、Simerics CLI、SPRO/XML 白名单读写、哈希/复制/解析/确定性统计可以继续实现。
3. **GUI-only 不执行**：不模拟点击、键入、菜单导航、保存对话框；只返回原因、人工步骤、应检查的界面或调用哪个只读检查来确认结果。
4. **建议不是工程结论**：GUI 操作建议只解决软件步骤；参数选择、阈值、结果可信度、是否继续计算或是否采用某方案仍由模型依据原始事实判断。
5. **不追求原 24 工具数量**：工具按实际信息价值取舍，旧清单中不适合新方向的工具可以放弃。
6. **显式人工闸门可接受**：CFturbo batch 通过用户手动打开的 Windows Terminal 执行一次性 worker，不是 GUI 控制，可以保留；输出应明确是用户需执行的命令。

## 3. 现有 20 个工具的处置

### 3.1 核心保留：信息与诊断

| 工具 | 处置 |
|---|---|
| `env_preflight` | 保留。运行前检查应用、路径、存储及脚本能力。 |
| `job_get` | 保留。作业状态、事件、产物入口。 |
| `design_inspect` | **核心提升**。继续扩展成项目级信息入口，返回实际参数、几何、模式约束和项目实际支持的 batch 输入。 |
| `cft_parameters` | 保留。继续表示服务器全局支持的语义参数目录；具体项目适用性由 `design_inspect` 补充。 |
| `sim_inspect_case` | 保留并加强。读取网格状态、表达式、结果与阻塞人工步骤的原因。 |
| `sim_get_results` | 保留。优先增强原始迭代表、残差、诊断等信息的可读性。 |
| `sim_analyze` | 保留。只做确定性统计和机械连续性检查，不做结论阈值。 |

### 3.2 保留：脚本化修改、执行和谱系

| 工具 | 处置 |
|---|---|
| `design_register` | 保留。外部手工创建或已有 `.cft` 的登记入口。 |
| `candidate_fork` | 保留。轻量不可变候选身份，不涉及 GUI 或自动寻优。 |
| `cft_apply_updates` | 保留。只写已确认可脚本化的白名单参数，记录 realized/adjusted 和警告日志；作业失败/取消回滚临时 Design。 |
| `cft_export_simerics` | 保留。脚本化导出；导出设置只能 GUI 修改时只给检查建议，不自动改界面。 |
| `sim_prepare_case` | 保留。不可变输入快照，供人工步骤或后续脚本使用。 |
| `sim_set_operating_point` | 保留。白名单 SPRO 表达式修改，不依赖 GUI。 |
| `sim_set_solver` | 保留、低优先级维护。明确设置而非自动调参。 |
| `sim_run` / `sim_continue` | 保留。后台 CLI 求解与显式续算。 |
| `job_cancel` | 保留。取消和资源释放。 |

### 3.3 保留但不扩张：脚本化实验便利功能

| 工具 | 处置 |
|---|---|
| `pump_curve_run` | 保留为可选批量执行便利功能；冻结功能扩张，不再增加自动策略或自动选点。 |
| `pump_npsh_run` | 同上。保留显式点批处理与原始统计，不增加自动 NPSH3 判定。 |

### 3.4 退出自动化主流程

| 工具 | 处置 |
|---|---|
| `sim_mesh` | **不再作为推荐的自动工具。**它控制 Simerics GUI 并发送 Ctrl+S，与辅助设计原则不符。保留已有有效网格的兼容性；等 `sim_adopt_gui_mesh` 完成后从 MCP 工具注册/说明中移除或明确弃用，避免模型继续调用。 |

`sim_mesh` 不能直接删除：当前 `sim_run` 要求网格带服务生成的绑定清单，手工在 GUI 保存的网格尚无该清单。必须先实现只做文件验证、哈希绑定和登记的替代工具。

## 4. 计划新增或改造的工作

### A1（最高优先，已完成）人工网格验证与登记：`sim_adopt_gui_mesh`

已完成：新增同步只读校验/登记工具 `sim_adopt_gui_mesh`；`sim_prepare_case` 为新准备案例写来源基线；`sim_inspect_case` 对 GUI-only 步骤给静态 `manual_guidance`；`sim_mesh` 已从 MCP 注册移除。真实 Simerics GUI 首次建网格、手工保存、adopt 绑定及 1 步真实 `sim_run` 验证通过。详见 [人工 GUI 网格的验证与登记](mesh-adoption.md)。以下保留原设计与验收口径作为追踪记录。

**目的**：把 GUI-only 的首次建网格交给用户，把可脚本化的验证、复制、固定哈希和绑定交给 MCP。

**计划接口**：接收用户手工在 Simerics GUI 保存后的 SPRO，以及必要的原始导出/已准备案例来源；最终参数名在实现时确定。

**工作内容**：

- 检查 SPRO 已改写为 SGrd include 形式；
- 检查 SGrd 文件存在、大小合理、引用路径安全；
- 与原导出或 prepared case 的 STL/几何摘要核对，防止把旧网格错绑到新几何；
- 复制到隔离位置，计算源/网格哈希，写出 mesh manifest；
- 返回可供现有 `sim_run` 校验使用的 case SPRO 和结构事实；
- 不启动、不恢复、不置前、不点击 Simerics 窗口，不自动发送 Ctrl+S；
- 对网格质量、是否足够细或是否达到工程使用标准不作结论，只报告可解析的网格事实和软件日志。

**人工边界**：当 `sim_inspect_case` 显示需要 GUI 首次建网格时，返回静态的人工操作说明，例如“在 Simerics GUI 打开此快照的 SPRO，完成首次建网格并保存，然后重新 inspect/adopt”；不生成自动 GUI 作业。

**验收**：

- 单元测试覆盖合法手工网格、缺 SGrd、SPRO 未 include、哈希不匹配、引用越界、几何不匹配；
- 真实用 Simerics GUI 手工建网格并保存，再用 adopt 登记，随后现有 `sim_run` 可提交；
- 调用 adopt 前后不改变前台窗口、窗口位置和 GUI 输入焦点；
- 旧的 `sim_mesh` 产物或清单仍可通过兼容路径被检查/读取。

### A2（最高优先，已完成）扩展 `design_inspect` 为项目级信息入口

已完成：`design_inspect` 现返回项目组件、已保存参数/几何、只读模式与系数/流体字段、实际的 `batch_inputs.available` / `unavailable` 及原因；保留原有哈希、变更、祖先/子节点。真实 CP nq31 项目检查返回 11 个已注册参数可用。详见 [CFturbo 项目级设计检查](design-inspection.md)。以下保留原口径与原计划作追踪。

**目的**：回答“这个具体项目现在有什么、能安全改什么、哪些被自动计算控制”，而不只是复述全局目录或几个已知值。

**计划增加的信息**：

- `.cft` 版本、项目类型、当前设计索引和基本项目标识；
- 当前保存的全部已知设计点、叶轮主要尺寸、叶片数和可解析的只读派生值；
- **当前项目实际可用的 batch 输入**，与 `cft_parameters` 的全局支持目录区分开；
- 哪些相关设置由自动计算/约束控制，哪些是显式输入；无法确定时明确返回未知，不猜；
- 可解析的导出配置事实；无法可靠解析的 GUI-only 配置只列为需人工核对项；
- 需要 GUI 检查时给出静态检查建议，不提供虚假的自动修改动作。

**不新增**一个重复的参数查询工具；优先扩展现有 `design_inspect`。`cft_parameters` 继续用于发现完整语义 id 与单位。

**验收**：

- 对真实 CP nq31 源项目，返回的值与实际 `.cft` 一致；
- 能区分全局存在但当前项目不可 batch 写的参数（例如本机 CP 项目自动模式下不在导出模板中的系数）；
- 不把“项目里存在该数字”误写成“可修改该数字”；
- 现有参数、几何、哈希、变更和祖先/子节点字段保持兼容或版本化说明。

### A3（高优先，已完成）只读应用截图：`app_list_windows` 与 `app_screenshot`

已完成：新增两个只读工具并加入 `Pillow` 依赖；窗口按 z 序返回标题/进程/pid/边界/最小化/前台状态；`app_screenshot` 保存不可变 PNG 工件并返回 MCP text+image 内容；PrintWindow 无可用位图时用可见屏幕区域并明确 notes；最小化/不可见窗口不恢复/不截图，仅返回手工说明。真实 CFturbo 主窗口与 Batch mode 对话框截图非空白、调用前后前台窗口未变。详见 [只读应用截图](app-screenshots.md)。以下保留原口径与原计划作追踪。

**目的**：用户完成手工 GUI 操作后，模型可以读取当前窗口画面来核对状态、给出软件操作建议。只观察，不控制。

**`app_list_windows`**：

- 列出当前桌面可见顶层窗口：窗口句柄/工具内 id、标题、进程名、窗口边界、是否最小化；
- 用于明确选择 CFturbo 主窗口、设置对话框、Simerics GUI 或结果窗口；
- 不激活窗口，不移动窗口。

**`app_screenshot(window_id, include_image=true)`**：

- 只截取用户明确指定的窗口；
- 优先用 Win32 `PrintWindow`/`PW_RENDERFULLCONTENT`；PNG 编码补 `Pillow` 作为正式依赖；
- 必要时回退到捕获可见屏幕区域，但返回真实 `capture_method` 和“可能被遮挡”的限制；
- 返回窗口标题/进程/边界、截图像素尺寸、时间、SHA-256、保存路径，并通过 MCP 图片内容返回图像供视觉读取；
- 保存为不可变 PNG 工件，遵循本地工件库/留存策略。

**严格不做**：

- 不发送键鼠输入、不点击、不切前台、不恢复最小化窗口；
- 不自动连续截图或后台监控；
- 不把 OCR 或图像理解写成软件已执行的动作；
- 只截用户指定窗口；截图可能包含敏感信息，不在无请求时生成。

**验收**：

- 真实 CFturbo 主窗口及一个对话框截图非空白；核对截图尺寸与窗口边界；
- 验证调用前后前台窗口和焦点不变；
- 最小化窗口明确返回不能可靠截图及人工恢复建议，不自动恢复；
- 对可能的 OpenGL/Simerics 黑屏，能够报告捕获方式或失败原因，不返回假“成功”。

### B1（下一阶段，已完成）按路径读取已有 Simerics 结果：`sim_inspect_results`

已完成：新增只读路径检查工具，自动发现同名积分表/stderr、允许显式覆盖、可选 `requested_iterations` 做纯事实比较、可选尾段统计；返回 `.out` 与积分表 SHA-256、迭代连续性、完成标记、末步原始指标、质量不平衡、残差、有界警告/错误/stderr 和结构化解析 issues，不写作业库或改文件。真实 500 步结果复核与既有解析值一致。详见 [路径式 Simerics 结果检查](result-inspection.md)。以下保留原口径与原计划作追踪。

**目的**：不止能读 MCP 自己提交的 job，也能读取用户手工 GUI 求解或外部工具产生的结果文件。

**工作内容**：

- 只读解析 `.out`、积分表、相关日志/结果元数据；
- 返回迭代数、完成标记、原始末步性能量、质量不平衡、残差、stderr/警告摘要；
- 不要求存在 job id，不修改文件，不启动求解；
- 复用现有结果解析器，无法解析时返回结构化诊断而不是编造数值；
- 与 `sim_get_results(job_id)` 并存：后者面向服务管理的作业，前者面向任意已有文件。

**验收**：真实旧 job 的 `.out`/积分表可用路径直接读出一致原始值；不完整或截断输出能明确识别缺失；保持纯只读。

### B2（下一阶段，已完成）结果信息读取更完整

已完成：`sim_analyze`、`sim_get_results`（可选切片）与 `sim_inspect_results` 共用有界原始历史序列：`first_n`/`last_n`/包含式 `iteration_start`–`iteration_end` 的并集、1–500 的 `max_rows` 硬上限；每行保留真实迭代号、核心指标、残差、`source_id`，`sources` 给出 out/积分表/stderr 路径/SHA-256 和最多100条有界警告/错误/stderr 诊断。显式续算链可按阶段归属；无阈值、无自动平均；超出上限时只返回排序后的前 `max_rows` 条并明确 truncated。详见 [有界原始历史序列](result-series.md)。以下保留原口径与原计划作追踪。

扩展现有 `sim_get_results` / `sim_analyze`，不急着加很多新工具：

- 支持有数量上限的首段、末段、指定迭代区间切片；
- 原始残差序列、界面质量不平衡、核心性能量随迭代变化；
- 错误/警告/线程 pinning 等日志摘要与来源文件；
- 保留数值对应迭代号和来源文件，不输出工具自定阈值结论。

**验收**：返回有界大小；原始数值与文件表一致；大结果不把整个日志或表格无限塞进工具响应。

### B3（下一阶段，已完成）Design 到导出/仿真结果的显式追溯

已完成：`cft_export_simerics` 支持显式 `design_id` 并校验可选源文件哈希；成功导出写 provenance、记 Design link；`sim_prepare_case` 的 baseline/清单保留 `design_origin`，`sim_adopt_gui_mesh`、`sim_set_operating_point`、`sim_set_solver` 保留并登记设计关联；带来源的 `sim_run/sim_continue` 结果、payload 与成功 Design link 保留 `design_id/export_job_id`；`design_inspect.related` 分组返回 exports/meshes/derived_cases/simulations；失败/取消作业回滚临时 link。真实从 Design 导出、手工网格、操作点派生、run 和 continue 全链验证通过。详见 [设计到仿真结果的显式追溯](design-traceability.md)。以下保留原口径与原计划作追踪。

**目的**：面对多个 Design、导出包、手工网格和求解结果，能回答“这份结果来自哪个设计/参数修改”，这是辅助设计的重要信息。

**工作内容**：

- `cft_export_simerics` 支持明确的设计来源（通过 `design_id` 或校验 source 与 Design 哈希）；
- 导出、手工 adopt mesh、派生工况、run/continue 的结果保留来源 design/export/manifest/job 指针；
- `design_inspect` 或结果读取返回关联的导出/求解产物；
- 只记录关系，不自动把某结果标为优秀，也不自动启动下一步。

**验收**：从一个 Design 能追溯其直接修改子节点、导出和求解；修改父设计不改变已固定子快照的关联；取消/失败任务不产生伪结果关联。

### C1（研究项，暂不承诺实现）CFturbo 快速性能输出

只有确认能通过正式的 CFturbo batch Export/PerformanceData 或其它稳定脚本接口读取原始结果时才考虑 `cft_screen_performance`；如果必须模拟 GUI 点击，则不实现，只给出手工检查和导出建议。不能把未经验证的快速估算值包装成工程结论。

## 5. 原计划剩余工具的非目标

| 原计划工具 | 新决定 |
|---|---|
| `pump_create` | 暂不实现。用户在 CFturbo GUI 创建/选择项目后 `design_register`；MCP 提供创建工作的人工清单。 |
| `cft_set_simerics_export` | 不自动写入 GUI-only 设置。最多做只读检查，其余提示用户手工核对。 |
| `cft_screen_performance` | 暂缓，按 C1 证据门槛处理。 |
| `optimization_define` | 暂不需要，不建立自动优化框架。 |
| `optimization_run` | 不做自动设计迭代/自动改参数调度器。 |
| `optimization_report` | 后置；若做也仅可是多个已记录 Design/结果的只读对照汇总，而不是选优器。 |

## 6. 推荐执行顺序

1. **A1 `sim_adopt_gui_mesh` + 人工网格说明**：先补齐退出 `sim_mesh` 后缺失的脚本化校验/登记环节，保持 `sim_run` 可用。
2. **A2 扩展 `design_inspect`**：让 CFturbo 侧信息真正项目化，明确当前可写和只读边界。
3. **A3 截图只读工具**：实现 `app_list_windows`、`app_screenshot` 并做真实窗口验证。
4. **B1/B2 结果读取**：路径式已有结果检查与更完整但有界的原始结果读取。
5. **B3 追溯**：把 Design 与导出/网格/求解结果的关系补齐，为后续仅作信息汇总打基础。
6. 冻结曲线/NPSH 扩张；`cft_screen_performance` 仅在脚本可行性证据充分时立项。

## 7. 暂缓或停止投入

- 不再新增任何自动点击 CFturbo/Simerics GUI 的工具或作业；
- 不实现 `pump_create`、自动导出设置修改、自动优化调度；
- 不自动恢复/激活窗口，不后台录屏或自动巡检；
- 不把截图、日志、参数成功保存等软件事实解释为性能合格或工程结论。

## 8. 完成标准

- 任意建议路径在调用前能通过只读信息判断需要脚本还是人工 GUI；
- 涉及 GUI-only 的环节，响应明确说明需要人工做什么以及如何重新检查，不出现自动 GUI job；
- 手工经过网格/导出后，脚本可验证、绑定并继续后续非 GUI 流程；
- 真实项目/结果能读取、可追溯、结果有界且不伪造；没有软件证据时明确未知；
- 回归测试、真实 CFturbo/Simerics 小型验证与文档同步更新。
