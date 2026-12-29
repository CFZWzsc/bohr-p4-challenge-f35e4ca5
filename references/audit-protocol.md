# 科研图表审校口径与三态证据规程

## 1. 三态证据诚实原则

| 证据状态 | 适用条件 | 数据与引用规范 |
| :--- | :--- | :--- |
| `reported` | 实供图像或原文/原表直接给出明确信息 | 必须附带 `source_id`、`locator`（如 `P002`、`T01 R1C2`、`Figure 1(a)`）及文本/表格逐字 `quote` |
| `not_reported` | 材料中未报告某统计项（如样本量 `n` 或误差棒类型）或图件未提供像素 | 严禁脑补默认值；数值留 `null` 或 `"not_reported"`，并在 `uncertainties` 逐条登记 |
| `not_applicable` | 该图表类型不存在某元素（如纯散点图无显微比例尺） | 明确记为不适用或保留空列表，不强行编造无关字段 |

## 2. 误差棒语义与统计边界（SAMPL 对齐）

1. **规范枚举**：`SD`（标准差）、`SEM`（均数标准误）、`95% CI`（95% 置信区间）、`IQR`（四分位距）、`range`（极差）、`none`（明确无误差棒）、`unspecified`（存在误差棒但原文未定义）。
2. **禁止臆断**：当图注仅写“error bars represent replicate variability”或明确注明“not specified”时，即使原表报告了样本量 `n`，也必须标记为 `unspecified`——因为 $\text{SD} = \sqrt{n}\cdot\text{SEM}$，在 `n=3` 或 `n=4` 时二者相差 `1.73x–2.00x`，擅自猜测会导致统计推论错误。
3. **精度守恒**：`visual_estimate`（目测估读）禁止写出原文/原表未印出的 4 位及以上小数，并须显式标注 `uncertainty_bound`（例如 `±5% visual tolerance` 或基于标定斜率推导的 `±0.5 px` 物理界）。

## 3. 图-文-表交叉核验判定矩阵

| 判定值 | 触发条件 | 处置铁律 |
| :--- | :--- | :--- |
| `consistent` | 同物理量纲且 SI 换算后相对误差 `<= 2.5%` | 注明换算关系与双边定位 |
| `unit_mismatch` | 同量纲但数量级前缀错配（如 `220 mV` vs `220 V`、`500 nm` vs `500 µm`） | 拦截标为一致，显式报告量级倍率 |
| `discrepancy` | 同单位/同量纲但双边数值差异超出容限（如正文 `182 mAh/g` vs 表格 `194 mAh/g`） | **严禁静默取平均**，必须双边原样保留数值与定位并登记 `source_conflict` |
| `incomparable_metric` | 物理量纲不同（如 `mA/cm2` 与 `cm2`、`mV` 与 `mV/dec`） | 如实注明不可直接比对，避免跨量纲混算 |
| `error_bar_unspecified` | 图件提及误差棒但缺失 SD/SEM/CI 定义 | 与原表样本量 `n` 关联呈现统计解释边界 |

## 4. 逐字引文校验与异常降级

- **引文对齐**：执行 `scripts/run_skill_safe.py finalize` 时，对 `fidelity="verbatim"` 的引文先执行全角符号与空白归一化检索，对相似度 `>= 0.85` 的近逐字片段自动吸附为原文精确连续子串；相似度低于 `0.85` 的编造引文直接记为 `hard_errors`。
- **异常与三态降级**：输入目录或 `case.json` 缺失时安全返回 `status="input_error"`（退出码 `0`）；空壳 JSON 且无任何图表文本素材时返回 `status="insufficient_evidence"`（退出码 `0`）；正常可解案例按契约返回 `answered`/`completed` 等正常态，不默认落入 `partial`。
