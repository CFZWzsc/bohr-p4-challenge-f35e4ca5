---
name: scifig-evidence-auditor
description: Audits scientific figures, axis calibrations, micrograph scale bars, error-bar definitions, and figure-table-text numerical consistency with verbatim evidence grounding and missing-pixel gap accounting.
---

# 科研图表证据核验器（SciFig Evidence Auditor）

## 边界规则与收敛纪律

- **素材实证边界**：严格依据 `/input/` 实供原图、全部原表（CSV/TSV/Markdown/HTML/DOCX/JSON/PDF）与原文作答。文中提及但未附像素的图号必须记入 `missing_pixel_figure_gaps` 与 `uncertainties`，严禁推测或补填未供像素图的刻度、读数及比例尺像素长度。
- **契约与三态诚实**：`/app/output/result.json` 必须精确回填 `/input/case.json` 的 `case_id` 并覆盖 `output_contract` 全部根键，单文件控制在 `20 KB` 内。字段坚持三态分离：`reported`（带定位与逐字引文）、`not_reported`（留空并登记缺口）、`not_applicable`（不适用）；常规可解案例按契约选用正常完成态（如 `answered`），不默认填 `partial`。
- **高效工具约束（目标 5 轮收敛）**：只调用纯 `python3 /skills/weekly-skill/scripts/run_skill_safe.py ...` 命令，不拼管道、重定向或自定义探测脚本，不读源码或提交说明。最迟第 4 轮一次性写出 `/app/work/agent_analysis.json` 并终检落盘。

## 四步闭环命令

1. **素材与表格盘点**：
   ```bash
   python3 /skills/weekly-skill/scripts/run_skill_safe.py inspect --input /input --work /app/work --out /app/output
   ```
   输出 `/app/work/stage1_brief.md`、`/app/work/inventory.json`、`/app/output/tables-extracted.json` 及首版基线结果。
2. **并行研读与按需曲线取点**：
   并行读取 `/app/work/stage1_brief.md`、`/input/case.json`、`/input/task.md` 及 `/app/output/tables-extracted.json`。如需对彩色曲线做像素标定采样（至多 2 次）：
   ```bash
   python3 /skills/weekly-skill/scripts/run_skill_safe.py digitize --image /input/<图件> --box x0,y0,x1,y1 --x-anchors px1:v1,px2:v2 --y-anchors py1:v1,py2:v2 --x-scale linear --y-scale log10 --color "#0072B2" --samples 6
   ```
3. **一次性写入分析草稿**：按下方结构用 `write_file` 写入 `/app/work/agent_analysis.json`。
4. **计量校验与七件产物终检**：
   ```bash
   python3 /skills/weekly-skill/scripts/run_skill_safe.py finalize --input /input --work /app/work --out /app/output --agent-json /app/work/agent_analysis.json
   ```
   自动生成 `result.json`、`figure-report.md`、`figure-elements.json`、`axis-calibration.json`、`tables-extracted.json`、`reconstructed-data.csv` 与 `crosscheck-matrix.csv`。若 stdout 返回 `"ok": true` 立即收尾总结；若存在 `hard_errors` 仅修对应字段重跑一次。

## 核心审校要点

- **轴尺度与单位量级**：逐子图核对 `linear`/`log10`/`broken`/`dual_y`，守住 `mV` 与 `V`、`nm` 与 `µm` 等量级边界；具备 `>=2` 锚点时入 `axis_calibrations` 供脚本校验残差及线性/对数误标。
- **比例尺登记（`scale_bars`）**：显微图无论是否提供像素，只要图注或正文给出标称长度（如 `500 nm`），一律填入 `scale_bars`；实供图像按实测填写 `pixel_length`，未供像素时 `pixel_length` 必须为 `null`。
- **误差棒与读数精度**：每张实供子图显式标注 `error_bar_definition`（`SD`/`SEM`/`95% CI`/`IQR`/`range`/`none`/`unspecified`，未注明时必写 `unspecified`）与 `sample_size_n`（未报填 `"not_reported"`）。每条读数附 `reading_source` 与 `uncertainty_bound`（如 `±0.5 px` 或 `±5% visual tolerance`），目测估读禁止编造 `>=4` 位小数。
- **多源交叉核验与逐字引证**：在 `crosschecks` 中并列比对图、表、正文共享变量、图注与原表样本量 `n` 一致性（`consistent`/`discrepancy`）、误差棒语义口径及原表独有正文未述指标（`table_only_text_silent`）；严禁构造跨概念错配比对（如拿 `log10` 轴尺度比对 `48 mV/dec` 斜率）。量级错误标 `unit_mismatch`，真实数值冲突标 `discrepancy` 并双边保留原值不取均值；禁止将视觉相关性夸大为因果证明。文本/原表 `fidelity="verbatim"` 的 `quote` 须摘自原文连续片段（终检自动执行 `>=0.85` 近似对齐并拦截伪造引文）。详见 [审校细则](references/audit-protocol.md) 与 [标定指南](references/calibration-guide.md)。

## `/app/work/agent_analysis.json` 紧凑格式

> `contract_fields` **仅用于**补充 `/input/case.json` 额外声明的自定义根键；**严禁**将 `case_id`、`status`、`result`、`claims`、`evidence`、`uncertainties`、`answers` 写入 `contract_fields` 覆盖结构化核心键。

```json
{
  "figure_elements": [{"figure_id": "Figure 1", "panel": "a", "source_image": "fig1.png", "axis_x": {"label": "Cycle", "type": "linear", "unit": "cycles", "ticks": [0, 100, 200]}, "axis_y": {"label": "Capacity", "type": "linear", "unit": "mAh/g", "ticks": [120, 160, 200]}, "legend_series": [{"name": "Coated", "color_or_marker": "#0072B2", "axis_used": "left_y"}], "error_bar_definition": "unspecified", "sample_size_n": 4, "significance_markers": "not_reported", "readings": [{"series": "Coated", "x_value": 100, "x_unit": "cycles", "y_value": 184.0, "y_unit": "mAh/g", "reading_source": "pixel_calibrated", "uncertainty_bound": "±0.8 mAh/g (±0.5 px)", "locator": "Figure 1(a) blue trace at x=100"}]}],
  "axis_calibrations": [{"figure_id": "Figure 1", "panel": "a", "axis": "y", "scale_type": "linear", "unit": "mAh/g", "anchors": [{"pixel": 260, "value": 120}, {"pixel": 60, "value": 220}]}],
  "scale_bars": [{"figure_id": "Figure 2", "labeled_length": 500, "unit": "nm", "pixel_length": null, "locator": "P003 caption"}],
  "crosschecks": [{"check_id": "XC01", "variable": "Discharge capacity", "figure_locator": "P002 manuscript", "figure_value": 182, "figure_unit": "mAh/g", "reference_locator": "T01 R1C2", "reference_value": 194, "reference_unit": "mAh/g", "verdict": "discrepancy", "note": "Both values preserved without averaging."}],
  "claims": [{"text": "...", "kind": "reported", "evidence": [{"source_id": "P002", "locator": "P002", "fidelity": "verbatim", "quote": "<原文连续片段>"}]}],
  "answers": [{"question": "...", "answer": "...", "evidence": [{"source_id": "P002", "locator": "P002", "fidelity": "verbatim", "quote": "<原文连续片段>"}]}],
  "deliverable": "<结构化中文图表与原表综合结论>",
  "contract_fields": {"<仅填核心键以外的额外自定义契约键>": "..."},
  "uncertainties": [{"kind": "pixel_not_supplied|error_bar_definition_unspecified|source_conflict", "item": "...", "detail": "..."}]
}
```
