# CFturbo → SimericsMP 可行性验证

日期：2026-12-15

> **后续进展：** 收敛基线已完成。CP nq31 在 GUI 建好的网格上运行至总第 672 次迭代自动提前结束，stderr 全程为空；最终扬程 162.775 m、总-总效率 0.870594、轴功率 265,477 W。详见 [CP nq31 稳态收敛基线](convergence-baseline.md)。以下保留可行性排查当时的阶段结论与风险记录。

## 结论

**主链路在技术上已跑通：在交互式 Windows Terminal 中，CFturbo 能完成参数更新、保存和 Simerics 导出；SimericsMP 和 SimericsMP+.exe 都能接收导出物、自动建立体网格、迭代并写出结果。**

追加对照实验确认：**`SimericsMP+.exe` 可以直接从普通后台进程执行，不需要 Windows Terminal**；对同一份 CFturbo 导出物完成 10 次迭代，原先非 Plus 版的 `Unsuported module turbopost!` 错误消失。随后对 CP nq31 的 MGI 问题继续排查，已得到**可复现的有效规避方法**：让 SimericsMP+ GUI 首次打开导出项目、自动建好网格并保存，再用命令行后台运行保存后的项目，stderr 为空。

**MGI 排查结论：** 同一批 STL 通过 GUI 首次建网格后可干净运行，说明不是 CFturbo 几何本身不可用，也不是 Plus 兼容性问题；证据指向 **Simerics 在无界面首次运行中对 CFturbo 导出项目自动建网格的路径**。首次建网格需先在 GUI 中完成并保存为 `.sgrd`。数值可信度仍未完成验证：

- 直接无界面运行新导出的项目时，非 Plus 版及 Plus 版均打印 `FATAL(Sim01:MGI)`；换用 Plus 不会消除该首次自动建网格问题。
- 直接使用 `SimericsMP.exe` 运行导出项目时，还会报告不支持 `turbopost` 模块；使用 `SimericsMP+.exe` 时该错误已经消除。
- 求解器在这些错误后仍返回退出码 0，并写出了 `.sres` 和积分量表；因此不能以退出码或“有结果文件”判断成功。
- 本次只运行了 5～10 次迭代做冒烟测试，残差远未收敛，所得扬程、效率、功率不能作为设计结果。

下一步可在已无 MGI 报错的 GUI 保存网格上运行足够迭代的收敛基线，再与 CFturbo 性能预测对比。CFturbo 的批处理执行器必须运行在交互式终端上下文中；SimericsMP 的日常求解可直接后台执行；但新几何的首次网格构建与保存需要 GUI（或进一步找到等价的受支持接口）。

## 测试环境与执行方式

- CFturbo：`2026.2.2.135`，`C:\Program Files\CFturbo 2026.2.2\CFturbo.exe`
- Simerics：`6.1.2`，包括 `SimericsMP.exe` 和 `SimericsMP+.exe`
- 执行方式：在已有的 Windows Terminal 中新建 PowerShell 标签页，由桌面自动化把命令输入该窗口并执行。
- 此前从工具的非交互 `pwsh` 子进程启动 CFturbo，日志为 `PM - Invalid file selected`；改为上述交互式终端后同一类批处理成功。故这不是 CFturbo 批处理功能缺失，而是执行上下文限制。
- Simerics 不要求该终端上下文：追加的 Plus 对照由普通后台 `Start-Process` 直接启动并成功完成。

## 验证结果

| 编号 | 验证项 | 结果 | 关键证据 |
|---|---|---|---|
| V1 | CFturbo 批处理更新参数、重新计算并另存 | **通过** | `base-pump.cft-res` 的 Save 动作 `State=success` |
| V2 | CFturbo 直接批处理导出 Simerics | **通过** | 两个泵示例均导出 `.spro`、`.sdsp` 和 STL；CFturbo 日志为 `Export completed successfully` |
| V3 | 导出物包含更新后的参数 | **通过** | 批量更新 Q=240 m³/h 后，导出 `.spro` 中 `vflow_out = 0.0666666666666667`、`Omega2 = 3600` |
| V4 | Simerics 命令行在交互式终端许可下工作 | **通过** | 自带教程用 `SimericsMP+.exe -run` 完成 5 次迭代并输出 `.sres` |
| V5 | 用户指定的 `SimericsMP.exe` 直接运行 CFturbo 导出物 | **有条件通过** | 两种泵均完成建网格和迭代、退出码 0、写出 `.sres` 和积分量表；但有 MGI / turbopost 诊断 |
| V6 | 收敛精度、效率绝对值、优化闭环 | **尚未验证** | 仅 5 / 10 次迭代；结果变化大且明显未收敛 |
| V7 | `SimericsMP+.exe` 从普通后台进程直接运行同一 CFturbo 导出物 | **机械通过，数值仍待验证** | 10 次迭代完成，`.out` 报告 Simerics MP+ 6.1.2；无 turbopost 错误，但仍有 MGI 诊断 |
| V8 | 在 GUI 首次建网格并保存，再由 Plus 后台运行保存项目 | **通过（MGI 规避验证）** | 保存后的 `.spro` + `.sgrd` 单独复制后运行 10 次迭代，stderr 为 **0 字节** |

### V1：交互式终端中的批处理更新

把安装自带的 `CP nq37 (end-suction).cft` 复制到隔离目录，使用与 2026.2 格式一致、由界面选中参数后保存出的 `.cft-batch` 结构：

- 原流量：227 m³/h，原始 `.cft` 的 `DesignPoint_Pump/QFlow = 0.0630555555555556`。
- 请求流量：240 m³/h，写入批处理的值为 `0.0666666666666667`，单位 m³/s。
- 执行：`CFturbo.exe -batch .\update-flow.cft-batch -verbose -log .\interactive-cli.log`。
- 结果：约 2.5 秒完成；生成更新后的 `.cft` 和 `base-pump.cft-res`，后者含 `<State Type="Enum">success</State>`，实际生效流量等于请求值。
- 细节：结果文件名取自输入项目 `base-pump.cft`，不是批处理文件名；程序版本从 `2026.2.0.0` 归一为 `2026.2.2.135`。
- 原始 `.cft` 中 `nRot = 60` 对应界面 3600 r/min，再次说明参数层必须显式处理单位。

证据：[批处理文件](../validation/evidence/cfturbo/update-flow.cft-batch)、[结果参数文件](../validation/evidence/cfturbo/base-pump.cft-res)、[批处理日志](../validation/evidence/cfturbo/update-flow.log)、[更新后的项目](../validation/evidence/cfturbo/updated-pump.cft)。

### V2：CFturbo 导出

成功的命令形式是直接把项目和一个导出接口交给批处理：

```powershell
& 'C:\Program Files\CFturbo 2026.2.2\CFturbo.exe' -batch '.\simple-pump.cft' -export Simerics -verbose -log '.\export.log'
```

- 不需要手写组件选择列表；`-export Simerics` 直接导出了全部三组件（入口管、叶轮、蜗壳）。
- `CP nq31 (const TE angle).cft`：约 20.2 秒，20 个文件；其中 `.spro` 22,428 字节、`.sdsp` 1,151 字节、19 个 STL 合计 23,573,496 字节。
- `CP nq37`（批处理更新到 240 m³/h 后复制导出）：约 25.7 秒，含 26 个 STL，合计 25,672,384 字节；导出的 `.spro` 为 28,926 字节。
- 导出的 `.spro` 是可执行的初始配置：ROOT 为 `<simulation program="SimericsMP">`；包含 `expressions`、每个 STL 的 `import`（`scale="1e-3"`）、`build operation="general mesh" autorun="on"`、体/面名称、MGI、`flow`、`turbulence`、`cavitation`、`share`、`streamlines`、`turbopost` 等模块。
- 界面显示导出默认值：`Simerics-MP`、稳态、500 次迭代、每 500 次保存、收敛判据 0.001、Upwind、启用汽蚀、导出叶轮机械表达式，全部组件。
- 还发现：在界面里修改导出设置并完成导出后，项目的 Save 仍为禁用，`.cft` 中没有写回 `TSimericsInterface`。但单独的命令行 `-batch 项目.cft -export Simerics` 仍按默认值成功。因此自定义导出配置如何稳定持久化，是 MCP 仍需验证的事项；本次通过直接命令行已经满足可行性验证。

证据：[简化泵导出日志](../validation/evidence/cfturbo/cp31-export.log)、[简化泵导出的 SPRO](../validation/evidence/cfturbo/cp31-export.spro)、[CP nq37 导出日志](../validation/evidence/cfturbo/cp37-export.log)、[CP nq37 导出的 SPRO](../validation/evidence/cfturbo/cp37-export.spro)。

### V3～V5：Simerics 冒烟求解（先验对照）

这一组对照通过 Windows Terminal 中输入的命令完成；Plus 后台复测另见 V7。为缩短测试，只把复制后的 `.spro` 中 `iteration` / `save_result_interval` 改小，其余导出内容不动。

| 算例 | 求解器 | 迭代 | 网格 | 过程 | 产物 |
|---|---|---:|---:|---|---|
| 自带 `centrifugal_pump_npshr` 稳态教程（已有 `.sgrd`） | `SimericsMP+.exe` | 5 | 101,186 单元 | 退出码 0，0.936 秒计算 | `.out`、`.sres` 7.16 MB、积分量表 |
| CFturbo 导出的 CP nq37，经批处理更新至 240 m³/h | `SimericsMP.exe` | 5 | 1,145,279 单元、4,062,458 面 | 退出码 0，13.854 秒计算，CPU 56.281 秒 | `.out`、`.sres` 91.48 MB、128 列积分量表 |
| CFturbo 导出的 CP nq31，无二次流路、无蜗壳延伸 | `SimericsMP.exe` | 10 | 746,555 单元、2,600,604 面 | 退出码 0，15.868 秒计算，CPU 64.641 秒 | `.out`、`.sres` 59.61 MB、89 列积分量表 |

自带教程的结果文件表明交互式终端中的 Simerics 命令行本身可用。两条 CFturbo 导出算例都确实完成了自动建网格并输出了 CFturbo 定义的派生指标，包括 `userdef.H`、`userdef.Eff_tt`、`userdef.Torque2`、`userdef.PC2`、`userdef.v`、`userdef.m`，说明从 CFturbo 到 Simerics 的几何与表达式传递已经打通。

证据：[CP nq37 求解输出](../validation/evidence/simerics/cp37-5iter.out)、[CP nq37 积分量表](../validation/evidence/simerics/cp37-5iter_integrals.txt)、[CP nq31 求解输出](../validation/evidence/simerics/cp31-10iter.out)、[CP nq31 积分量表](../validation/evidence/simerics/cp31-10iter_integrals.txt)、[自带教程求解输出](../validation/evidence/simerics/stock-tutorial-5iter.out)。

### V7：SimericsMP+.exe 直接后台复测

- 重新从安装自带的 `CP nq31 (const TE angle).cft` 通过交互式 CFturbo 导出；新鲜导出的 `simple-pump.spro` 与此前非 Plus 实验所用文件 SHA-256 完全一致（`B2D799C2…E8E01A`），是同一份输入。
- 只将 `iteration` / `save_result_interval` 从 500 改为 10，未改程序名（ROOT 仍为 `SimericsMP`）、物理、边界条件或模块。
- 在普通非交互 `pwsh` 中直接 `Start-Process -FilePath 'C:\Program Files\Simerics\SimericsMP+.exe' -ArgumentList @('-run','.\simple-pump.spro') -RedirectStandardOutput ... -RedirectStandardError ... -Wait`。不需要 Windows Terminal，也没有许可证等待或失败。
- 墙钟耗时 48.79 秒（其中求解器自报稳态计算 15.161 秒 ×4.1，CPU 62.406 秒）；网格 **746,555 单元、2,599,231 面**；完成 **10 次迭代**；生成 `.out`、`.sres` 59,588,552 字节、10 行×89 列积分量表。
- `.out` 明确为 `Running: Simerics MP+ 6.1.2`；`turbopost` 模块不再报不支持，说明 Plus 版正确识别了导出物的叶轮机械后处理模块。
- stderr 仅 332 字节，全部为 MGI 投影诊断：`MGI01` 一次、`MGI02` 三次；没有非 Plus 版的 `ERROR ... Unsuported module turbopost!`。
- 通过后台 `Start-Process` 取得的 `.ExitCode` 为空，不能据此判断退出状态；“等待返回 + `.out` 的10次迭代 + `.sres`/积分量表落盘”共同证明本次求解结束并写出了结果。

同一导出的两版求解结果对照（均仅10次迭代）：

| 指标（末次迭代） | SimericsMP 6.1.2 | SimericsMP+ 6.1.2 |
|---|---:|---:|
| 单元数 | 746,555 | 746,555 |
| 面数 | 2,600,604 | 2,599,231 |
| `userdef.H`，m | 61.3512 | 54.5512 |
| `userdef.Eff_tt`，− | 0.24953 | 0.225048 |
| `userdef.Torque2`，N·m | 931.201 | 918.064 |
| `userdef.PC2`，W | 349,104 | 344,179 |
| `userdef.v`，m³/s | 0.145 | 0.145 |
| `userdef.m`，kg/s | 144.491 | 144.447 |

两者都距离设计扬程152 m很远、残差仍大，不能用末次值的高低判断谁更准确。该对照只证明：**Plus 版兼容导出模块并可以后台运行**；数值差异还需在清理 MGI、收敛后再评价。

证据：[Plus 求解输出](../validation/evidence/simerics-mpplus/cp31-10iter.out)、[Plus 积分量表](../validation/evidence/simerics-mpplus/cp31-10iter_integrals.txt)、[Plus stderr](../validation/evidence/simerics-mpplus/cp31-10iter-stderr.log)。

### V8：CP nq31 的 MGI 投影排查

1. 重新导出同一 `CP nq31` 示例，`.spro` 哈希仍为 `B2D799C2…E8E01A`，与 V5/V7 输入完全一致，排除样例偶然变化。
2. 对原始导出项目直接后台运行 `SimericsMP+.exe -run`，稳定复现 stderr 中的 `FATAL(Sim01:MGI)`，涉及 MGI01、MGI02。导出项目里两者分别连接：
   - MGI01：`PipeIn-Flow domain (virtual)-Outflow` ↔ `Impeller-Flow domain (virtual)-Inflow`
   - MGI02：`Impeller-Flow domain (virtual)-Outflow` ↔ `Volute-Flow domain-Inflow`
3. 用 `SimericsMP+.exe` **GUI 打开同一原始导出项目**。GUI 读取 STL 并自动建立体网格；界面列出 Impeller、PipeIn、Volute 三个体及 Built Meshes。待状态 Ready/空闲后按 Ctrl+S 保存：
   - 新生成 `simple-pump.sgrd`，34,619,140 字节；
   - `simple-pump.spro` 从 22,428 字节重写为 14,056 字节，根属性变为 `program="Simerics MP+" version="6.1.2"`，原来的 `import`/`build` 节点被替换为 `<include file="simple-pump.sgrd"/>`，MGI 定义保留。说明体网格及界面投影已写入二进制 `.sgrd`。
4. 新建运行目录，**只复制 GUI 保存后的 `.spro` 和 `.sgrd`，不放任何 STL**；仅把迭代/保存频率从 500 改小到 10。用普通后台 `SimericsMP+.exe -run` 执行：
   - 墙钟耗时 28.77 秒，求解器自报 10 次迭代、15.356 秒×4.1 CPU；
   - 网格 **746,555 单元、2,598,819 面**；
   - **stderr 为 0 字节**，stdout 也为空，不再有任何 MGI 或 turbopost 诊断；
   - 写出 `.sres` 59,589,110 字节、10 行×89 列积分量表；`.out` 正常以第10次迭代统计结束。
   - 积分量表仍包含 MGI01/MGI02 的 `q/qv/mpt/p` 通道且有非零通量，说明界面并非被静默删除，而是参与了计算。

对比三种方式：

| 运行方式 | 网格（单元/面） | stderr |
|---|---:|---|
| MP，无界面首次自动建网格 | 746,555 / 2,600,604 | MGI01、MGI02 + 两个 turbopost 不支持错误 |
| MP+，无界面首次自动建网格 | 746,555 / 2,599,231 | 仅 MGI01、MGI02 错误，共 4 行 |
| MP+，GUI 首次建网格并保存，再后台 CLI | 746,555 / 2,598,819 | **0 字节** |

**判定：** CFturbo 生成的 STL 可以让 Simerics 自身 GUI 正确建网格并建立 MGI 投影；失败只在求解器直接对仍含 `import`/`build autorun` 的导出项目做无界面首次建网格时发生。厂商内部代码究竟为何如此未由公开资料说明，但对 MCP 而言已有可复现的工程结论：**首次必须用 GUI 完成建网格并保存 `.sgrd`，之后才可安全用后台命令行反复求解同一网格。** 几何改变后必须重新建网格，不能沿用旧 `.sgrd`。

证据：[GUI 保存后的 SPRO](../validation/evidence/mgi/gui-saved.spro)、[干净 CLI 输出](../validation/evidence/mgi/gui-built-cli.out)、[干净 CLI 积分量表](../validation/evidence/mgi/gui-built-cli_integrals.txt)、[空 stderr](../validation/evidence/mgi/gui-built-cli-stderr.log)。

## 必须保留的风险信号

### 1. 导出算例的首次无界面建网格出现 MGI 投影错误（已定位并有 GUI 规避）

两条导出算例的标准错误输出均有：

```text
FATAL(Sim01:MGI): Can't find projection for Mismatch Grid Interface element MGI01!
FATAL(Sim01:MGI): Can't find projection for Mismatch Grid Interface element MGI02!
```

完整四组件算例（带入口管、二次流路、平衡孔、蜗壳出口延伸）还涉及 MGI03。简化到只有入口管、叶轮、蜗壳的 CP nq31 仍出现 MGI01、MGI02，所以它不能只归因于二次流路或蜗壳延伸。

求解器在这些消息之后继续运行并写出文件，但“继续运行”不等于界面传递正确。V8 表明 GUI 首次建好并保存的网格可由后台 CLI 无错误求解；因此不要再把原始导出的 `autorun` 项目直接投入生产计算或优化循环。该问题已在工程上规避，但具体是 Simerics 自动建网格的哪个实现缺陷，公开材料没有说明，如需彻底修复需向厂商提交最小复现。

### 2. 非 Plus 求解器不支持导出的 turbopost 模块，Plus 已通过该兼容性检查

`SimericsMP.exe` 的标准错误输出：

```text
ERROR(Sim01): Error at line 257 in file simple-pump.spro
              Unsuported module turbopost!
```

CP nq37 在第 310、323 行有同类错误。`turbopost` 是导出配置自带的两个后处理模块（叶轮叶栅图、子午图）。这解释了用户指定 `SimericsMP.exe` 时的模块报错。V7 已证实改用 `SimericsMP+.exe` 后该错误消失。因此后续运行 CFturbo 导出的 Simerics 项目应优先选择 Plus；若坚持非 Plus，则需关闭或移除 `turbopost` 模块。MGI 是另一个仍然存在的问题。

### 3. 进程退出码不可靠，不能单独作为完成判据

两条导出算例的 `Process.ExitCode` 都为 0，且写出了完整结果，但标准错误里有 `FATAL`、`ERROR`。反过来，CFturbo 的简化泵导出日志明确显示 `Export completed successfully`、全部文件也已写出，PowerShell 收到的退出码却是 `-1073741510`（即 `0xC000013A`）；另几次成功的 CFturbo 调用退出码为空。因此退出码既可能“成功后报错”，也可能“报错后仍为 0”。MCP 的任务完成判据必须至少联合检查：

- 进程终止状态与预期的 `.out` 结束标记；
- 日志中 `FATAL` / `ERROR`；
- 目标迭代是否完成、残差和守恒是否收敛；
- 关键指标是否位于物理合理区间。

### 4. 冒烟指标不可用作设计结论

这些是故意限制迭代次数的结果，不代表泵性能：

| 指标（积分量表末行） | CP nq37，MP，5 次迭代 | CP nq31，MP，10 次迭代 | CP nq31，MP+自动建网格，10 次迭代 | CP nq31，MP+ GUI建网格，10 次迭代 |
|---|---:|---:|---:|---:|
| `userdef.H`，m | 7.14775 | 61.3512 | 54.5512 | 60.8575 |
| `userdef.Eff_tt`，− | 0.0673034 | 0.24953 | 0.225048 | 0.245063 |
| `userdef.Torque2`，N·m | 183.906 | 931.201 | 918.064 | 940.544 |
| `userdef.PC2`，W | 69,331 | 349,104 | 344,179 | 352,607 |
| `userdef.v`，m³/s | 0.0666667 | 0.145 | 0.145 | 0.145 |
| `userdef.m`，kg/s | 65.8503 | 144.491 | 144.447 | 144.492 |

对应设计扬程分别为 70 m 和 152 m。CP nq37 的 5 行中 `Eff_tt` 从最初 4.76017 变到 0.0673034，CP nq31 各次运行首行均为 18.5807，显然只是初始化阶段的数值波动，且效率出现超过 1 的非物理值。干净网格运行到第10次迭代时 `mImbalance2` 仍为 0.211316，说明远未达到质量守恒。消除 MGI 日志只是让计算可被信任的必要条件，不代表收敛验证完成。

## 对下一步 MCP 实现的直接影响

1. **只给 CFturbo 增加交互式终端执行器。** CFturbo 不能由非交互 MCP 子进程直接许可运行；需要由用户可见的 Windows Terminal 会话承载命令（例如启动一个持续运行的 PowerShell worker，由 MCP 投递作业并回收日志），而不是每次直接 `subprocess` 启动。**SimericsMP / SimericsMP+ 已验证可直接后台启动，不需要该桥接。**
2. **保持两个独立调用。** 参数修改用 `-batch *.cft-batch`，几何导出用 `-batch 项目.cft -export Simerics`。前者产生并校验 `.cft-res`，后者产生 `.spro` + STL 包。
3. **不要以手写组件清单为基础。** 官方 `-export Simerics` 可以直接导出全部组件；若需要部分组件，再基于界面生成的同版本批处理模板处理。
4. **作业状态由日志和文件判定。** 对 CFturbo，检查 `Batch mode terminated`、`Export completed successfully`、错误计数与 `.cft-res` 状态；对 Simerics，检查 `.out`、stderr、残差和产物。
5. **Simerics 运行选 Plus，并把首次 GUI 建网格保存作为正式步骤。** 直接用后台 CLI 运行 CFturbo 新导出的 `.spro` 会走有缺陷的无界面自动建网格路径并出现 MGI；先用 Plus GUI 打开、等待自动建网格完成并保存，确认生成 `.sgrd` 且 `.spro` 改为 `include` 后，后续才在后台调用 `-run`。对每个新候选几何都要重新生成/保存对应 `.sgrd`，旧网格不得跨几何复用。
6. **现在做收敛基线，而不是继续改求解器选择。** 在已经无 stderr 的 GUI 网格项目上运行足够迭代，监控残差、进口/出口质量和扭矩稳定性，并与 CFturbo 性能预测对比；确认量级与收敛后才进入优化。

完整机器可读摘要与证据文件哈希见 [summary.json](../validation/evidence/summary.json)。大型 STL、`.sgrd` 和 `.sres` 在提取计数、日志、指标后已清理，保留的是可复查的文本结果、关键 `.spro` 和哈希。
