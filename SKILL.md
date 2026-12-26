---
name: tupu-lens
description: 面向科学文献图件与随附原始数据表的计量级解析与跨源校验套件：支持光栅与矢量图坐标最小二乘标定、曲线/光谱/柱图量测、全格式原表提取、表图文数值与单位一致性审计及未供图缺口诚实登记。
---

# 图谱棱镜（TupuLens）：科研图件计量与跨源核查手册

## 一、素材边界与快速收敛规则

1. **以实供文件为唯一事实基准**：只针对 `/input/` 实际交付的原图（光栅或 SVG 矢量图）、全部原表（CSV/TSV/Markdown/HTML/DOCX/JSON/PDF）及原文段落展开计量与核查；绝不凭领域标签猜造缺失数值。
2. **未供像素图注硬隔离**：文稿提及但未提供对应图像像素的图件，必须如实记入 `missing_pixel_figure_gaps` 与 `uncertainties`，严禁虚构读数或将其视为待补齐隐藏任务。
3. **非定量图件如实定性**：对实验装置图、原理示意图或无刻度/无比例尺照片，将坐标标定置为 `not_applicable`，仅客观描述可见元件与标注文字。
4. **严格命令纪律（目标 `5–6` 轮收敛）**：
   - 仅运行纯 `python3 /skills/weekly-skill/scripts/run_skill.py ...` 命令，**禁止**拼接管道或重定向，**禁止**执行 `python3 -c` 临时算式或 `ls`/`head`/`cat`/`list_dir` 探查，**禁止**阅读 `scripts/*.py`、`tupu_lens/*.py` 或 `SUBMISSION.md`。
   - 常规案例直接按本页第四节蓝图操作，无需额外读取 `references/` 或 `assets/`；须于第 4 轮前一次性用 `write_file` 写出 `/app/work/analysis_draft.json` 并随即执行阶段三校验落盘。

## 二、三阶段非阻塞流水线

### 阶段 1：确定性资产盘点与原表提取（`scan`）
```bash
python3 /skills/weekly-skill/scripts/run_skill.py scan --input /input --work /app/work --out /app/output
```
命令自动扫描实供图件（尺寸、多子图框、TIFF/OME/ImageJ 物理比例尺、主色系、SVG 刻度与路径、OCR 刻度及裁剪/过曝异常），全量抽取原表至 `/app/output/tables-extracted.json`，生成 `[Pnnn]`/`[TBL-Tn]` 逐字索引、未供像素图注清单及 `<=5.4 KB` 中文简报 `/app/work/stage1_brief.md`；若输入缺失或为空，零退出码诚实输出 `insufficient_evidence` 或 `input_error`。

### 阶段 2：精读素材、按需像素量测与撰写分析草稿
并行 `read_file` 阅读 `/app/work/stage1_brief.md`、`/input/case.json`、`/input/task.md` 与 `/app/output/tables-extracted.json`。对光栅图需精确提取曲线、光谱峰或柱高/误差须线时，按需直接调用（至多 2 次）：
```bash
python3 /skills/weekly-skill/scripts/run_skill.py measure --kind curve --image /input/<图> --box x0,y0,x1,y1 --x-anchors px1:v1,px2:v2 --y-anchors py1:v1,py2:v2 --x-scale linear --y-scale log10 --color "#RRGGBB" --samples 8
python3 /skills/weekly-skill/scripts/run_skill.py measure --kind peaks --image /input/<图> --box x0,y0,x1,y1 --x-anchors px1:v1,px2:v2 --y-anchors py1:v1,py2:v2 --color "#RRGGBB" --max-peaks 5
python3 /skills/weekly-skill/scripts/run_skill.py measure --kind bars --image /input/<图> --box x0,y0,x1,y1 --y-anchors py1:v1,py2:v2 --color "#RRGGBB"
```
随后将结构化解析与中文综合评述一次性写入 `/app/work/analysis_draft.json`。

### 阶段 3：非阻塞核验、自修复与无损落盘（`build --autofix`）
```bash
python3 /skills/weekly-skill/scripts/run_skill.py build --input /input --work /app/work --out /app/output --autofix
```
该步骤以非阻塞模式运行（固定退出码 `0`），自动完成：OLS 线性/对数标定与尺度错配拦截、显微比例尺复核、误差棒语义归一化、轻度漂移引文回正、SI 单位与数值冲突核查、动态契约根键闭合与无损压缩，产出完整 7 节中文 `/app/output/figure-report.md`、`figure-elements.json`、`axis-calibration.json`、`reconstructed-data.csv`、`crosscheck-matrix.csv`、`anomaly-report.json` 及严格 `<=22,528 B` 的 `result.json`。**一旦 stdout 返回 `"ok": true`，严禁再调用任何工具复查输出目录或 JSON，立刻停止调用并输出简明中文总结**；若存在 `blocking_issues`，仅修订一次草稿并重跑 `build --autofix`。

## 三、四项计量核心口径

1. **尺度与单位精准**：逐面板（`a/b/c` 严禁错配）声明轴尺度（`linear`/`log10`/`broken`/`dual_y`）及原始单位（区分 `mV/V`、`µV/K` 与 `mV/K`、`nm/µm`）；提供 `>=2` 锚点入 `axis_calibrations` 复核残差与半像素误差界。
2. **要素与统计完备**：完整提取图例系列、数据点、光谱峰/半高宽、显著性记号、比例尺与全部原表单元格；含误差棒子图必填 `error_bar_definition`（`SD`/`SEM`/`95% CI`/`IQR`/`range`/`none`/`unspecified`，未写明须填 `unspecified`）与 `sample_size_n`（未报填 `"not_reported"`）。
3. **认知分级与冲突保留**：每条论断标明 `epistemic_level`（`directly_readable` / `reasonable_inference` / `undetermined` / `not_applicable`）；`crosschecks[]` 中比对图表、原表与正文共享量，单位错配标 `unit_mismatch`，真实冲突标 `source_conflict` 且双边保留原值与定位（禁止静默平均）；严禁由视觉相关直接断言因果证明。
4. **读数溯源与逐字证据**：图内数值必填 `reading_source`（`explicit_label_printed` | `pixel_calibrated` | `visual_estimate` | `table_exact`）、`uncertainty_bound` 与 `locator`；`visual_estimate` 禁止虚构原文未印的 `>=4` 位小数；`fidelity="verbatim"` 的 `quote` 必须为原文或原表连续逐字子串。

## 四、`/app/work/analysis_draft.json` 紧凑结构

```json
{
  "figure_elements": [{"figure_id": "Figure 1", "panel": "a", "chart_family": "curve", "source_image": "fig1.svg", "axis_x": {"label": "Temperature", "type": "linear", "unit": "K", "ticks": [300, 450, 550]}, "axis_y": {"label": "Conductivity", "type": "log10", "unit": "S/cm", "ticks": [10, 100, 1000]}, "legend_series": [{"name": "Sample A", "color_or_marker": "#1D4ED8", "axis_used": "left_y"}], "error_bar_definition": "unspecified", "sample_size_n": 3, "significance_markers": "not_reported", "readings": [{"series": "Sample A", "x_value": 450, "x_unit": "K", "y_value": 310, "y_unit": "S/cm", "reading_source": "pixel_calibrated", "uncertainty_bound": "±2.1% (±0.5 px)", "epistemic_level": "directly_readable", "locator": "Figure 1(a) #1D4ED8 curve at 450 K"}]}],
  "axis_calibrations": [{"figure_id": "Figure 1", "panel": "a", "axis": "y", "scale_type": "log10", "unit": "S/cm", "anchors": [{"pixel": 260, "value": 10}, {"pixel": 160, "value": 100}, {"pixel": 60, "value": 1000}]}],
  "scale_bars": [],
  "crosschecks": [{"check_id": "XC01", "variable": "Peak zT", "figure_locator": "manuscript_excerpt.md P002", "figure_value": 1.42, "figure_unit": "zT", "reference_locator": "table_1_zt_metrics.csv R1C4", "reference_value": 1.18, "reference_unit": "zT", "verdict": "source_conflict", "note": "双边保留正文 1.42 与原表 1.18，不静默取均值。"}],
  "claims": [{"text": "...", "epistemic_level": "directly_readable", "evidence": [{"paragraph_id": "P002", "fidelity": "verbatim", "quote": "<原文连续逐字子串>"}]}],
  "answers": [{"question": "...", "answer": "...", "epistemic_level": "directly_readable", "evidence": [{"paragraph_id": "P002", "fidelity": "verbatim", "quote": "<原文连续逐字子串>"}]}],
  "deliverable": "<完整中文科研图表与原表综合分析>",
  "contract_fields": {"<仅补充 case.json 其余契约键>": "..."},
  "uncertainties": [{"kind": "pixel_not_supplied|error_bar_definition_unspecified|source_conflict", "item": "...", "detail": "..."}]
}
```

## 五、按需参考文档（渐进披露）

- `references/calibration_and_chart_types.md`：五类科研图件标定口径、光谱半高宽、误差棒量测、TIFF 比例尺与非定量示意图规则。
- `references/evidence_crosscheck_and_contract.md`：四级认知边界、SI 单位家族换算、双边冲突保留、未供像素缺口隔离与动态契约压缩细则。
- `assets/draft_template.json`：完整分析草稿 JSON 参考蓝图。
