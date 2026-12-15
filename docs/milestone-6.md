# Milestone 6：固定网格多流量性能曲线实验

日期：2026-12-15

## 新工具 `pump_curve_run`（DSH 共 13 个）

- 异步实验 job；输入 GUI 网格就绪的 `source_spro`、`flow_rates_m3s`（1–16 个、去重、必须正数、升序处理）、每点 `iterations`（默认500）、每点超时、分析窗口。
- 对每个流量点，调用同一受控派生逻辑：只改 `vflow_out` 的独占赋值，源文件不改；每点独立输出目录和回执。
- 每点后台 `SimericsMP+.exe -run`，检查 `.out` 完整标记、空 stderr、迭代数与积分表行数一致，再解析 userdef 指标和残差。
- 记录每点的 SGrd SHA-256，并强制所有点必须一致（同一固定网格）；不同时失败。每点保存 `.out`、积分表、`.sres` 工件。
- 父 job 阶段从 `curve_point_1_of_N` 前进，进度按点更新；每点完成写 `curve_checkpoint.json`（工作目录），最终可经工件取回。
- `sim_get_results` 对 `pump_curve_run` 返回：
  - `points`：流量(m³/s、m³/h)、派生 id、网格哈希、机械有效、迭代数、末步指标、尾部稳定性、质量标志、残余、输出路径；
  - `summary_table`：每点 M、H、Eff、Power、状态；
  - `curve_status`、`engineering_performance_claim`、`all_mechanically_valid`。
- 曲线门控：任一点 <50 步 → `smoke_only_not_for_engineering` / `not_authorized`；全部为稳定+守恒的审查候选 → `stable_review_candidates_not_certified` / `requires_engineering_review`；混合/不稳定/守恒未解 → `contains_unstable_or_unresolved_points` / `not_authorized`。不自动授予工程认证，也不自动生成有误导性的工程曲线图。

## 真实 DSH 验收（明确是 smoke）

源：Milestone 4 GUI 网格 `job_ae389e2f1a683bf9/work/input.spro`，SGrd SHA `6e81de0a…1b2f`。

调用：

```text
pump_curve_run(source_spro=..., flow_rates_m3s=[0.14,0.15,0.16],
               iterations=10, per_point_timeout_s=180, recent_window=10)
```

异步 job **`job_86d29e7ad7b0a5d5`**：**succeeded**，约三分钟完成3点（包含每点复制/工件登记）。三点的求解都正常结束、stderr 0 字节、机械有效；所有点 SGrd SHA 完全一致。真实末步值：

| 流量 m³/s | 流量 m³/h | H m | Eff_tt | Power W | 迭代 |
|---:|---:|---:|---:|---:|---:|
| 0.14 | 504 | 62.5222 | 0.245883 | 348,594 | 10 |
| 0.15 | 540 | 58.2756 | 0.244712 | 349,792 | 10 |
| 0.16 | 576 | 53.3274 | 0.240927 | 346,794 | 10 |

**这些不是性能曲线结论**：点都仅10步，`curve_status=smoke_only_not_for_engineering`，`engineering_performance_claim=not_authorized`；各点尾段 H 相对波动约39–45%，质量不平衡约19–23%，残差高。H 数字随流量增大而下降只是初始迭代的数值现象，不能用于选型或效率比较。证据 CSV 特意命名为 `smoke-not-engineering.csv`。

验收失败保护：该实验还观测到同 SGrd hash 下不同重启进程报告的面数略有差异（2615599–2618725）而 cells 保持746555；这只是暴露单次运行内部 MGI 面重建的细节，不应被解读为不同几何/不同网格。曲线强制 hash 一致，但正式工程比较仍应结合网格无关性和数值噪声评估。

## 测试与证据

- Python：**30 passed**（新增曲线流量去重/排序/正数验证、smoke 永不授权、全稳定也仅需复核、混合不稳定曲线不被误授权）。
- 输入输出：`validation/evidence/milestone6-curve/`，含3点真实 `.out`/积分表/空 stderr、`live-summary.json`、`smoke-not-engineering.csv`。
- 大型 SGrd/SRes 仅在忽略的 `.runtime-dsh` 和工件库中，未复制到证据目录。

## 下一步

- 曲线正式化：可选择足够迭代/续算策略、按点稳定与守恒门控后再绘图/导出报告；目前仅返回 JSON 汇总，没有生成工程曲线图片。
- 其他待办：NPSH 扫描、restart/续算、解析更多用户指标、优化定义/运行/报告。
