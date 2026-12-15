# 正式工程级候选验证：CFturbo CP nq31，设计流量 0.15 m³/s

日期：2026-12-15

## 结论

在**同一个真实 GUI 构建的 SGrd**上，通过 MCP 作业链完整执行：

```text
更新后的 CP nq31 CFturbo 项目（Q=0.15 m³/s）
→ CFturbo 导出 SPRO+STL
→ GUI 首次建网格 / SGrd
→ SimericsMP+ 后台 500 步
→ 合并分析未达工程门槛
→ 从 .sres 续算，正常早停于总第 803 步
→ 合并 1..803 完整历史审查
```

最终通过本次预先定义的工程审查门槛，状态为 **`stable_early_stop_candidate`**，`engineering_performance_claim=requires_engineering_review`。

**最终 CFD 结果（0.15 m³/s，入口总压 200 kPa，3580 rpm）：**

- 总-总扬程 **158.702 m**
- 总-总效率 **0.865792**（86.5792%）
- 叶轮转矩 **718.183 N·m**
- 轴功率 **269,245 W = 269.245 kW**
- 出口质量流量 **149.714 kg/s**
- 总-总压升 **1,554,070 Pa**

这是可用于后续相对比较的工程审查候选。它仍不是“已认证绝对性能”：未做网格无关性、试验标定或瞬态验证。

## 验证对象和数值设置

- CFturbo 版本 2026.2.2；几何由官方 CP nq31 示例经 MCP `cft_apply_updates` 将设计流量从 0.145 更新到 0.15 m³/s 并重算，设计扬程保持 152 m。
- 更新的 CFturbo 项目由真实 job `job_cd6a89dcaedc8c5c` 保存，后由 `job_faca8c62fef32996` 导出；后续独立按需导出的 job `job_a6e7b1fb428b7c77` 输入用于网格。
- `.spro` 表达式：`vflow_out=0.15` m³/s、`pt_in=200000` Pa、`Omega2=3580` rpm、`rho=998.2` kg/m³、`mu=0.0009982` Pa·s、`g=9.81` m/s²、`p_vap=2340` Pa、`gas_mf=1.5e-5`、`t_ref=293.15` K。
- 模块保留 CFturbo 导出：稳态 MRF、flow、turbulence（standard k-ε，Upwind）、cavitation `const_gas_mass_frac`、share、streamlines、turbopost。
- GUI 首次建网格产品 job：`job_ae389e2f1a683bf9`；SGrd 34,619,140 字节，SHA-256 `6e81de0a461c8f9eef8ce370776cdfd8480204d850dd338d2d66fa209bce1b2f`。
- 网格 746,555 cells；CG GUI 自动建网格内部日志有 MGI 诊断，但保存的 SGrd 后续 CLI 两阶段 stderr 均 0 字节；验收只用 CLI 结果。
- 求解器 `Simerics MP+ 6.1.2`，后台 `-run`，每阶段 stderr 均为 **0 字节**。唯一 WARNING 是线程 pinning 因可用核心不足被禁用；未发现 FATAL/ERROR/MGI/turbopost 诊断通过最终 stderr（stderr为空）。

## 两阶段真实作业

### 阶段1：`sim_run`，job `job_650d3accbeffbbe2`

- 迭代：1..500，500 步请求实际达到上限；机械有效 `mechanical_ok=true`、无 issues；
- 求解器自报稳态时间 1642.115 s，CPU 6484.844 s；脚本 runner wall 1,662.422 s（约27.71 min）；总运行壁钟约27.75 min；
- `.out` 正常结束标记、stderr0、500行积分表、89列；SGrd哈希不变；
- cell 746,555，报告 faces 2,615,760；
- 第500步：H=159.555 m、Eff=0.85915、Torque=727.624 N·m、PC=272,784 W、mImbalance2=0.0168482；
- **但尾段审查未过**：
  - H末20相对std 0.11532% >0.05%门槛；
  - Eff 0.11376% >0.05%；
  - Torque 0.22550% >0.05%；
  - Power 0.22549% >0.05%；
  - mImbalance2=1.68482% >1%；
  - 评价 `stability_ok=false`、`mass_balance_ok=false`、`unstable_tail`、`engineering_performance_claim=not_authorized`。
- 因此没有把500步值作为最终结果，也没有把曲线/性能结论提前授权。

### 阶段2：`sim_continue`，job `job_f8bfee0ac2b441ee`

- 父为阶段1；读取父最终 `.sres`，复制到新隔离目录并调用 `SimericsMP+.exe -run input.sres`；
- API 目标总迭代=1000；实际阶段新增上限500；输出从 `=== Iteration #501` 开始；
- 求解器在 **总第803步正常提前结束**（未达到1000上限，无 errors，stderr0，正常 `Steady simulation total time 1158.681sec`），提示内部停止条件触发；
- 阶段输出303次迭代、303行积分表、stderr0、89列；Runner wall 1,180.921 s（约19.68 min）；CPU 3745.547 s；报告 faces 2,616,399；
- 阶段单独 `sim_get_results` 的 mechanical_ok=true；合并报告才作为最终工程判定。

## 合并1..803步审查

通过 `sim_analyze(job_f8…, recent_window=20, include_parents=true)`，合并根+续算：

- history job ids `[job_650…, job_f8…]`；2阶段，803行合并；首1/末803；阶段边界500→501无缺口；
- 机械有效 `mechanical_ok=true`，issues=[]，quality_flags=[]；
- `stopped_before_limit=true`；`convergence_status=stable_early_stop_candidate`；claim=`requires_engineering_review`。

### 末20步稳定性（第784–803步）

| 指标 | 均值 | 样本标准差 | 相对标准差 | 范围 |
|---|---:|---:|---:|---:|
| 扬程 H / m | 158.6781 | 0.0139921 | **0.008818%** | 158.657–158.702 |
| 总-总效率 | 0.86569605 | 0.000061436 | **0.007097%** | 0.865601–0.865792 |
| 转矩 / N·m | 718.1543 | 0.0198550 | **0.002765%** | 718.126–718.186 |
| 轴功率 / W | 269,233.7 | 7.44877 | **0.002767%** | 269,223–269,245 |

四核心量均远低于预设0.05%相对std阈值。最后一步（803）原始值：

| 指标 | 值 |
|---|---:|
| Q `userdef.v` | 0.15 m³/s |
| 出口质量流量 `userdef.m` | 149.714 kg/s |
| 总-总压升 `userdef.DPtt` | 1,554,070 Pa |
| 总-总扬程 `userdef.H` | 158.702 m |
| 总-总效率 `userdef.Eff_tt` | 0.865792 |
| 转矩 `userdef.Torque2` | 718.183 N·m |
| 轴功率 `userdef.PC2` | 269,245 W |

### 质量守恒

工具检查所有可用 MGI 界面不平衡通道：

- mImbalance1 = 3.82452e-7（约 0.000038%）
- mImbalance2 = 0.00418974（约 **0.4190%**）
- mImbalance3 = 7.11098e-6（约 0.000711%）
- 三者均 ≤1%门槛，`mass_balance_ok=true`。
- 出口质量流量149.714 kg/s 与 ρQ=998.2×0.15=149.73 kg/s 一致性约0.011%。
- 最大界面不平衡0.419%意味着绝对效率/扬程仍有约千分之四量级数值不确定性；不能把小于该噪声的候选差异当真实优化收益。

### 残差从首步到803

| 原始残差 | 第1步 | 第500步 | 第803步 |
|---|---:|---:|---:|
| Flow V | 4097.16 | 未在本摘要列出（完整表可复算） | 36.0149 |
| Flow P | 2802.32 | — | 2.38497 |
| Turbulence tke | 3010.85 | — | 7.04983 |
| Turbulence ted | 40736.4 | — | 4355.69 |
| Cavitation Fvap | 0.000798162 | — | 6.58361e-7 |

最终 Flow V/P、tke 和 Fvap 显著下降；ted仍偏高，原始残差不能单独替代尾部稳定性/守恒判据，已结合积分量和早停判断。完整每步积分值保存在证据 CSV；`.out` 保存所有迭代残差。

### 续算接口与连续性

- `sim_continue`返回 `restart_from_iteration=500`、首输出501，父末状态 `.sres` SHA `85e2abae…8560` 工件保留；
- 父第500步 → 续算第501步：
  - H 159.555 →159.531 m（−0.024 m，−0.015%）
  - Eff 0.85915→0.859226
  - Torque 727.624→727.45 N·m
  - Power 272,784→272,719 W
- 重启过渡很小，随后平滑收敛到158.7 m/0.8658；比此前短10→20 smoke 的更平滑。
- 报告 faces从2,615,760到2,616,399有变化（MGI面重建），cells保持746,555；因此未声称逐位一致，而是基于积分量连续性、尾稳与守恒综合判断。

## 物理与工程一致性交叉检查

- 水力功率 ρgQH=998.2×9.81×0.15×158.702 ≈ **233,109.64 W**；除以轴功率269,245 W ≈ **0.865790**，与 `userdef.Eff_tt=0.865792` 在圆形误差内一致。
- 流量 `userdef.v=0.15 m³/s` 精确回到请求值；效率处于(0,1)，扬程/功率/转矩均为正且量级合理。
- CFD扬程158.702 m 比设计扬程152 m 高约 **4.409%**；总-总效率约86.58%。
- 与早先 CP nq31 Q=0.145、原几何的工程基线（H=162.775 m、Eff=0.870594、P=265,477 W、T=708.133 N·m）相比，当前是**不同流量+CFturbo重算几何+新网格**，不应当作同条件逐位回归；结果处于合理相近量级，且新工况的压升/功率与流量改变方向相容。

## 验收判定

| 门槛 | 结果 |
|---|---|
| 两阶段均机械有效、完成标记、stderr0、无 FATAL/ERROR | 通过 |
| 合并记录无缺口，1..803全解析，803行积分表 | 通过 |
| 总迭代≥500 | 通过（803） |
| 四核心量末20步相对std≤0.05% | 全部通过（最大0.00882%） |
| 三个MGI界面不平衡≤1% | 全部通过（最大0.419%） |
| 效率/流量/扬程物理范围与ρgQH一致 | 通过 |
| 自动提前正常停止、未到配置上限1000 | 通过 |
| 工程状态 | `stable_early_stop_candidate` / 需工程复核，不自动认证 |

## 仍然存在的限制

- 这是单工况、单网格、单一求解设置；没有网格细化/无关性研究，不能声明离散误差<某值。
- 没有试验数据标定；结果只适合作为当前模型下相对比较/后续优化基线。
- MGI界面不平衡最大约0.419%，小于该量级差异不应解释为设计收益。
- 求解器内部提前停止并未打印字面 “converged”；状态由正常提前结束、尾部稳定、残差趋势、质量守恒、物理一致性联合支持。
- 当前阶段仍有一个非致命线程 pinning WARNING，stderr为空；日志已保留不隐藏。
- 未自动验证其他工况的稳定性；不应直接外推整条曲线。

## 可复查证据

- 机器可读完整报告：`validation/evidence/engineering-validation-flow015/engineering-report.json`，含作业结果、root500未通过报告、最终合并分析、交叉检查、关键迭代点。
- 第一阶段原始 `.out`、积分表、points、空 stderr/stdout：同目录 `stage1-*`。
- 续算阶段原始 `.out`、积分表、points、空 stderr/stdout：`stage2-*`。
- 803步选定积分量 CSV：`history-selected-columns.csv`。
- 大 `.sres`/`.sgrd` 保存在 `.runtime-dsh/jobs/...` 且已登记内容寻址工件，不复制到文本证据目录。
