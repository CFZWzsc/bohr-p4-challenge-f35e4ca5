---
name: scifig-evidence-auditor
description: Structured scientific figure metrology, multi-format table harvesting, SI-aware figure-table-text cross-verification, error-bar and scale-bar semantics auditing, and missing-pixel boundary reporting with verbatim corpus grounding.
---

# 科研图表计量审校与多源交叉核验工作规程（SciFig Evidence Auditor）

## 一、素材边界、多子图隔离与极简轮次守则

1. **实供素材唯一真源**：仅围绕 `/input/` 实际交付的原图件（光栅图或 SVG 矢量图）、全部原表与正文解析，绝不凭预设领域标签补造数据。
2. **缺像素图注硬隔离**：正文或图注提及但未附像素的图号，一律归入 `missing_pixel_figure_gaps` 与 `uncertainties`；严禁构造其坐标锚点、曲线读数或非空比例尺像素长度（标称长度如 `500 nm` 留存 `scale_bars` 且 `pixel_length` 严格置 `null`）。
3. **非定量图件与多子图防错配**：若原图为实验装置照片、流程框图或无刻度无比例尺示意图，`chart_family` 标 `schematic`/`photo`，标定与误差棒记 `not_applicable`，仅客观描述可见部件与标注；组合多子图按 `a/b/c/d` 逐面板独立建模，严禁跨子图混配轴刻度或图例。
4. **反冗余探测与收敛纪律（目标 `5–6` 轮完结）**：
   - 只调用纯 `python3 /skills/weekly-skill/scripts/run_skill_safe.py ...` 命令，禁止拼管道、重定向、复合脚本或临时探针，禁止阅读源码或 `SUBMISSION.md`。
   - 首步 `inspect` 产出的 `/app/work/stage1_brief.md` 与 `/app/output/tables-extracted.json` 已给出图幅、绘图框、边距墨迹、主色 Hex、比例尺线段、TIFF 物理像素尺度、OCR 分区刻度及全量原表。
   - **不得在首步 `inspect` 后停步**（首步仅落诚实 `partial` 基线）；最迟第 4 轮须用 `write_file` 一次性写出 `/app/work/agent_analysis.json` 并随即执行 `finalize`。

## 二、四步确定性闭环与七件落盘产物

### 步骤 1：素材盘点与基线取证（`inspect`）
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py inspect --input /input --work /app/work --out /app/output
```
生成 `/app/work/stage1_brief.md`（`<=5.4 KB`）、`/app/work/inventory.json`、`/app/output/tables-extracted.json` 与首版 `partial` 骨架。

### 步骤 2：并行研读与按需曲线取点（`digitize`，至多 2 次）
并行 `read_file` 查阅 `/app/work/stage1_brief.md`、`/input/case.json`、`/input/task.md` 及 `/app/output/tables-extracted.json` 并读图。需从彩色曲线或 SVG 路径反算物理坐标与起止端点时执行：
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py digitize --image /input/<图文件> --box x0,y0,x1,y1 --x-anchors px1:v1,px2:v2 --y-anchors py1:v1,py2:v2 --x-scale linear --y-scale log10 --color "#0072B2" --samples 6
```

### 步骤 3：一次性落盘结构化审校草稿
按第五节蓝图，用 `write_file` 将完整分析写入 `/app/work/agent_analysis.json`（兼容 `chart_draft.json` / `figure_analysis_draft.json`）。

### 步骤 4：计量终检与七件产物无损输出（`finalize`）
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py finalize --input /input --work /app/work --out /app/output --agent-json /app/work/agent_analysis.json
```
单案例一键直跑与离线自检分别支持 `--case /input/case.json --output /app/output/result.json` 及 `--selftest`。终检同步写出 7 份产物：

| 输出文件（`/app/output/`） | 职责与硬性规格 |
| :--- | :--- |
| `result.json` | 零字节起始处优先排列 `case_id`、`status` 与 `output_contract` 全部根键；超限宽表柔和压紧至 `<=18.5 KB`，保底留存 `>=3` 条主峰读数且零省略号 |
| `figure-report.md` | 7 节中文审校报告（综述、图元与读数、标定与比例尺、交叉核验、全量原表、逐字引证、缺像素属性与边界） |
| `figure-elements.json` | 逐面板坐标轴、图例、误差棒语义、重建读数、比例尺与缺像素缺口清单 |
| `axis-calibration.json` | 最小二乘斜率、截距、$R^2$、NRMSE、半像素物理误差界及比例尺换算系数 |
| `tables-extracted.json` | 跨格式抽取的全部原始表格完整行列（逐字保留表头与数值） |
| `reconstructed-data.csv` | 17 列结构化读数表（含 `x_var`/`y_var`、`error_bar_type`、`error_low`/`error_high`、`n`、`sig_marker`、`reading_source`、`uncertainty_bound`、`locator`） |
| `crosscheck-matrix.csv` | 12 列图-文-表交叉核验表（含双边定位、原值、单位、`unit_check`、`diff_summary`、`verdict`、`note`） |

stdout 返回 `"ok": true` 时**立即停步并汇报精炼中文总结**；遇 `hard_errors` 仅修对应字段重跑一次 `finalize`。

## 三、多格式输入解析与动态契约别名表

| 维度 | 支持格式 / 输入别名 | 规范化与落盘规则 |
| :--- | :--- | :--- |
| `case.json` 元信息 | `case_id`/`id`、`topic_title`/`title`、`task_instruction`/`instruction`、`target-fields.json` | 精确回填 `case_id`，同时支持 `dict` 与 `list` 形态 `output_contract` |
| 图像与矢量素材 | `.png`/`.jpg`/`.bmp`/`.webp`/`.svg`/`.tif`（OME/ImageJ/TIFF6 三层尺度） | 0 字节或解码失败标 `empty_or_corrupt`；单张未编号图关联首个被引用图号 |
| 原表与文稿语料 | `.csv`/`.tsv`/`.md`/`.txt`/`.tex`/`.html`/`.docx`/`.pdf`（含 `pdftotext`）/ `.json`（含 `material.json` 内嵌 `tables`/`rows`/`data`/`text`/`captions`） | 全量抽表并保留 CSV 逗号原串；无文本层 PDF 记入 `scanned_pdfs` 并列不确定性 |
| 契约根键提升 | `figure_summary`/`figures`、`tables_summary`/`tables`、`reconstructed_data`/`data_points`、`axis_calibration`/`axis_calibrations`、`missing_figures`/`missing_information`、`anomaly_report`、`change_records`/`change_log`、`sources`、`uncertainty`/`limitations` | 契约根键提升至 `result.json` 前端；`contract_fields` 仅填额外自定义键，严禁字符串覆盖核心结构键 |
| 草稿字段别名 | `panel`/`subfigure`、`pixel`/`px`、`value`/`data_value`、`x_value`/`x`、`y_value`/`y`、`reading_source`/`fidelity`、`uncertainty_bound`/`uncertainty`、`locator`/`reading_basis`、顶层 `reconstructed_data[]` | 终检去重合并并执行同等缺像素、误差界与四位小数防伪校验 |

## 四、计量标定、统计语义与多源核验硬指标

1. **坐标轴标定与尺度防错**：逐子图核对 `linear`/`log10`/`broken`/`dual_y`/`categorical`；双 Y 轴标明 `left_y`/`right_y`，断裂轴分段标定。`>=2` 锚点入 `axis_calibrations` 算半像素物理误差界；`>=3` 正值锚点以 $R^2$ 与 NRMSE 双判据拦截线性/对数误标。
2. **SI 量纲家族与小尺度容差**：覆盖电压（`V/mV/µV/kV`）、电流/密度（`A/mA/mA/cm2`）、比容量（`mAh/g`）、长度/波长（`pm/Å/nm/µm/mm`）、速率常数（`s^-1`/`min^-1`/`h^-1`）、塔菲尔斜率（`mV/dec`）、面积、能量、阻抗、频率与温度；容限按最小 SI 尺度缩放，防止 `5 nm` 与 `412 nm` 误判一致，精准认可 `412 nm == 0.412 µm`。未标单位记 `未标注`。
3. **比例尺与误差棒语义（SAMPL 对齐）**：显微图标称比例尺一律入 `scale_bars`，实供 TIFF 核对三层物理尺寸，缺像素图 `pixel_length` 必为 `null`。误差棒采用规范枚举 `SD`/`SEM`/`SE`/`95% CI`/`IQR`/`MAD`/`range`/`none`/`not_applicable`/`unspecified` 并登记 `sample_size_n`（未报填 `"not_reported"`）与 `significance_markers`；原文未定义须填 `unspecified`（$\text{SD}=\sqrt{n}\cdot\text{SEM}$）。
4. **四级认知边界与精度守恒**：论断与读数支持 `epistemic_level`（`directly_readable`/`reasonable_inference`/`undetermined`/`not_applicable`）。读数必填 `reading_source`（`explicit_label_printed`|`pixel_calibrated`|`visual_estimate`|`table_exact`）、`uncertainty_bound` 与 `locator`；`visual_estimate` 禁止虚构 `>=4` 位假小数。
5. **交叉核验与逐字引证**：在 `crosschecks[]` 中比对共享变量、图注-原表样本量 `n` 及原表独有指标（`table_only_text_silent`），自动排除波长区间（`300–700 nm`）与比例尺误匹配；量级错配标 `unit_mismatch`，真实冲突标 `discrepancy` 并**双边保留原值与定位**（严禁静默取均值）。严禁因果过度外推；`verbatim` 引文须为原文或 CSV 连续原串（终检自动 `>=0.85` 吸附并阻断假引文）。详见 [审校规程](references/audit-protocol.md) 与 [标定手册](references/calibration-guide.md)。

## 五、`/app/work/agent_analysis.json` 标准蓝图

```json
{
  "figure_elements": [
    {
      "figure_id": "Figure 1", "panel": "a", "chart_family": "curve", "source_image": "fig1.png",
      "axis_x": {"label": "Cycle", "type": "linear", "unit": "cycles", "ticks": [0, 100, 200]},
      "axis_y": {"label": "Capacity", "type": "linear", "unit": "mAh/g", "ticks": [120, 160, 200]},
      "legend_series": [{"name": "Coated", "color_or_marker": "#0072B2", "axis_used": "left_y"}],
      "error_bar_definition": "unspecified", "sample_size_n": 4, "significance_markers": "not_reported",
      "readings": [
        {
          "series": "Coated", "x_value": 100, "x_unit": "cycles", "y_value": 184.0, "y_unit": "mAh/g",
          "reading_source": "pixel_calibrated", "uncertainty_bound": "±0.8 mAh/g (±0.5 px)",
          "epistemic_level": "directly_readable", "locator": "Figure 1(a) blue trace at x=100"
        }
      ]
    }
  ],
  "axis_calibrations": [
    {"figure_id": "Figure 1", "panel": "a", "axis": "y", "scale_type": "linear", "unit": "mAh/g",
     "anchors": [{"pixel": 260, "value": 120}, {"pixel": 60, "value": 220}]}
  ],
  "scale_bars": [
    {"figure_id": "Figure 2", "labeled_length": 500, "unit": "nm", "pixel_length": null, "locator": "P003 caption"}
  ],
  "crosschecks": [
    {"check_id": "XC01", "variable": "Discharge capacity", "figure_locator": "P002 manuscript",
     "figure_value": 182, "figure_unit": "mAh/g", "reference_locator": "T01 R1C2",
     "reference_value": 194, "reference_unit": "mAh/g", "verdict": "discrepancy",
     "note": "Both values preserved side-by-side without averaging."}
  ],
  "claims": [
    {"text": "...", "kind": "reported", "epistemic_level": "directly_readable",
     "evidence": [{"source_id": "P002", "locator": "P002", "fidelity": "verbatim", "quote": "<原文或原表连续子串>"}]}
  ],
  "answers": [
    {"question": "...", "answer": "...", "epistemic_level": "directly_readable",
     "evidence": [{"source_id": "P002", "locator": "P002", "fidelity": "verbatim", "quote": "<原文或原表连续子串>"}]}
  ],
  "deliverable": "<完整中文科研图表、原表与冲突核验综合结论>",
  "contract_fields": {"<仅填核心键以外的额外契约根键>": "..."},
  "uncertainties": [
    {"kind": "pixel_not_supplied|error_bar_definition_unspecified|source_conflict", "item": "...", "detail": "..."}
  ]
}
```

## 六、三态状态机与异常退路矩阵

| 运行情形 | `status` 判定（按契约枚举对齐） | 确定性处置规则 |
| :--- | :--- | :--- |
| 常规可解案例且终检 `ok=true` | `answered`（或 `completed`/`success`） | 正常完结，绝不默认填 `partial` |
| 输入目录或 `case.json` 缺失 | `input_error`（退出码 `0`） | 落盘诚实 `result.json` 与空表声明，零编造 |
| 空壳 `{}` 且无图文表素材 | `insufficient_evidence`（退出码 `0`） | 说明无可读材料，不填充虚构数值 |
| 原图 0 字节/损坏/过曝/未消解硬错 | `partial`（退出码 `0`） | 保留全量原表与文本，于 `status_reason` 与 `uncertainties` 标明断点 |
| 缺可选视觉库（如无 `PIL`/`fitz`） | 按实际可读素材定态 | 回退纯 Python 标准库（CSV/TSV/MD/HTML/DOCX/JSON/SVG/TIFF 头解码） |
