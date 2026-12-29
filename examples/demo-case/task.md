# 最小演示任务（固态电池循环曲线与界面显微图核验示例）

本目录为接口与核验流程演示用例（非正式评测案例）。

## 推荐调用方式
1. 一键确定性执行（兼容三态烟测）：
   `python3 scripts/run_skill_safe.py --case examples/demo-case/case.json --output /tmp/demo_out/result.json`
2. 两阶段 Agent 协同执行：
   - `python3 scripts/run_skill_safe.py inspect --input examples/demo-case --work /tmp/demo_work --out /tmp/demo_out`
   - `python3 scripts/run_skill_safe.py finalize --input examples/demo-case --work /tmp/demo_work --out /tmp/demo_out`

## 预期核验要点（示例说明）
- 抽取 `table_cycling_metrics.csv` 与文稿 Markdown Table 1 全部单元格；
- 识别 `figure_1_capacity_retention.svg` 的坐标轴标签与双曲线颜色；
- 捕获正文中 `LLZO-NCM811` 放电比容量（`182 mAh/g`）与 Table 1（`194 mAh/g`）的真实数值冲突并双边原样保留；
- 如实登记 Figure 1 误差棒未说明 `SD`/`SEM`/`95% CI` 的统计边界（结合 `n=4`），并记录缺失像素的 Figure 2 及其 `500 nm` 比例尺标称长度（`pixel_length=null`）。
