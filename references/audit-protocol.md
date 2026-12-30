# 科研图表审校口径、四级认知分级与多源核验规程

## 1. 三态证据诚实与四级认知分级（`epistemic_level`）

| 认知层级 / 状态 | 适用判定条件 | 必需定位与约束 |
| :--- | :--- | :--- |
| `directly_readable`（`reported`） | 实供原图清晰印出、经像素标定反算，或原表/正文直接载明 | 附 `source_id`、`locator`（如 `P002`、`T01 R1C2`、`Figure 1(a)`）及文本/原表逐字 `quote` |
| `reasonable_inference` | 基于已读图表数据或原表数值经透明算术/趋势比较推得 | 注明推导依赖项与误差传递，严禁将观测相关夸大为因果证明 |
| `undetermined`（`not_reported`） | 缺刻度、严重遮挡、未报单位、误差棒未定义或图件缺像素 | 数值留 `null` 或 `"not_reported"`，同步写入 `uncertainties` 严禁臆测 |
| `not_applicable` | 实验装置照片/原理示意图无坐标轴与比例尺，或该图型不适用该项 | 标 `chart_family: "schematic"|"photo"`，仅客观描述可见组件 |

## 2. 误差棒语义与统计边界（SAMPL 对齐）

1. **规范枚举**：`SD`（标准差）、`SEM`（均数标准误）、`SE`（标准误）、`95% CI`（95% 置信区间）、`IQR`（四分位距）、`MAD`（中位绝对偏差）、`range`（极差）、`none`（明确无误差棒）、`not_applicable`（非定量图件）、`unspecified`（存在误差棒但原文未定义）。
2. **禁止臆断**：若图注仅说明重复次数或明确注明“not specified / 未说明”，即使原表给出 `n`，仍须诚实填写 `unspecified`（$\text{SD} = \sqrt{n}\cdot\text{SEM}$ 在 `n=3` 或 `n=4` 时差异达 `1.73x–2.00x`）。
3. **精度守恒**：`visual_estimate` 严禁虚构原文与原表均未印出的 `>=4` 位小数精度，必须附带显式 `uncertainty_bound`（如 `±5% visual tolerance` 或标定推导的 `±0.5 px` 物理误差界）。

## 3. 图-文-表交叉核验判定矩阵（含小尺度 SI 容差）

| 判定枚举 | 触发条件 | 处置铁律 |
| :--- | :--- | :--- |
| `consistent` | 同物理量纲且按最小 SI 尺度缩放容限后相对误差 `<= 2.5%` | 注明换算关系与双边定位（如 `412 nm == 0.412 µm`） |
| `unit_mismatch` | 同量纲但前缀量级错配（如 `220 mV` vs `220 V`、`500 nm` vs `500 µm`） | 拦截标为一致，显式输出量级倍率与双边定位 |
| `discrepancy` | 同量纲但数值差异超出容限（如 `0.048` vs `0.041 min^-1`、`5 nm` vs `412 nm`） | **严禁静默取均值**，双边原值并列保留并写入 `source_conflict` |
| `incomparable_metric` | 物理量纲不同（如 `mA/cm2` 与 `cm2`、`mV` 与 `mV/dec`） | 如实注明不可直接比对，避免跨量纲混算 |
| `error_bar_unspecified` | 图件存在误差棒但缺失 SD/SEM/CI 定义 | 结合原表样本量 `n` 显式披露统计解释边界 |
| `table_only_text_silent` | 原表独有数值单元格而正文未提及 | 覆盖登记原表定位，保障全表零遗漏 |

自动交叉核验内置波长范围（`300–700 nm`）与比例尺数值过滤、双语指标词加权及主峰/肩峰区分，避免误匹配。

## 4. 动态契约对齐、逐字引证与异常降级

- **动态契约与 Byte-0 排序**：同时兼容 `dict` 与 `list` 形态的 `output_contract` 及 `material.json` 字典内嵌表格；终检保证 `case_id`、`status` 与全部契约根键位于 `result.json` 起始字节前端，自适应压缩至 `<= 18.5 KB` 且保底保留 `>= 3` 条主峰/关键读数，不产生截断省略号。
- **逐字引文校验**：优先保留 CSV 原始逗号串与正文原句，对 `fidelity="verbatim"` 引文执行符号空白归一化及 `>= 0.85` 近似回正；低于 `0.85` 的伪造引文直接拦截报错。
- **三态稳健退出**：缺目录/缺 `case.json` 返回 `input_error`（退出码 `0`）；空壳无素材返回 `insufficient_evidence`（退出码 `0`）；原图 0 字节或解码失败降级为 `partial` 同时保留全量原表分析；常规可解案例完成终检后返回 `answered` 等正常态。
