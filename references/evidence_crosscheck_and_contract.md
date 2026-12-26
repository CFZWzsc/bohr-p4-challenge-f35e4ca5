# 认知分级、跨源核验与动态契约闭合规范

## 1. 四级认知边界（`epistemic_level`）
1. `directly_readable`（直接可读）：图上印出数字、经精确坐标标定的读数、原表逐格值或正文明确陈述的数值与事实。
2. `reasonable_inference`（合理推断）：基于图中单调趋势、斜率比较或跨表换算得出的审慎科学推断，必须注明适用条件，严禁将视觉相关拔高为绝对因果证明（除非逐字证据明确指向受控干预实验）。
3. `undetermined`（无法确定）：原图被裁边、曲线严重遮挡重叠、无刻度/无单位或误差棒未注明口径导致的不可判定项，须同步记入 `uncertainties`。
4. `not_applicable`（不适用）：非定量示意图或无对应指标的题项。

## 2. SI 物理量单位与双边冲突保留
- 常见同家族换算自动核对：电压（`µV/mV/V/kV`）、电流与电流密度（`µA/mA/A`、`mA/cm2` vs `A/cm2`）、长度/波长（`nm/µm/mm/m`）、时间与速率常数（`s/min/h`、`s^-1/min^-1`）、热电塞贝克系数（`µV/K` vs `mV/K`）、电导率（`mS/cm` vs `S/cm`）、电阻（`mΩ/Ω/kΩ`）及温度（`K` vs `°C`）。
- 仅当换算到同一 SI 基准后相对偏差 `<=10%` 才可判 `consistent` 或 `within_tolerance`；量级错配必须判 `unit_mismatch`，真实数值矛盾必须判 `source_conflict` 或 `discrepancy`，并同时保留 `figure_locator`、`figure_value` 与 `reference_locator`、`reference_value`，严禁私自取平均。

## 3. 未供像素图注隔离与输出契约控容
- 阶段一 `scan` 会将正文提及但未提供图像文件的图件写入 `missing_pixel_figure_gaps`。阶段三 `build --autofix` 严禁为缺像素图件提交任何 `axis_calibrations` 或数值读数。
- 完整 7 节中文分析永远无截断写入 `/app/output/figure-report.md`，全量原表与重建点分别落盘至 `tables-extracted.json`、`reconstructed-data.csv` 和 `crosscheck-matrix.csv`；`result.json` 自动动态闭合 `/input/case.json` 全部 `output_contract` 根键与允许状态枚举，并通过三级无损压缩确保 UTF-8 字节数严格 `<= 22,528 B`。
- 当 `/input` 缺失、为空或原图损坏时，工具以退出码 `0` 诚实落盘 `input_error` / `insufficient_evidence` / `partial`，绝不虚构数据。
