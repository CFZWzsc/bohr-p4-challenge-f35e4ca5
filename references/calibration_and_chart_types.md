# 坐标标定口径与五类科研图件解析规范

## 1. 线性与对数坐标最小二乘标定
- 任何定量坐标轴至少提供 `2` 组刻度锚点 `{"pixel": px, "value": val}`；具备 `>=3` 个正值刻度时强烈建议全部录入，供 `AxisSolver` 自动比对线性与 `log10` 归一化残差（`nrmse`），拦截“对数轴误标线性”或“线性轴误标对数”。
- 半像素误差界换算：
  - 线性轴：$\pm 0.5 \times |\text{slope}|$（附原始物理单位）。
  - 对数轴（`log10`）：$\pm (10^{0.5 \times |\text{slope}|} - 1) \times 100\%$（相对百分误差）。
- 断轴（`broken`）须分段建立锚点并记录断点区间；双 Y 轴（`dual_y`）须在 `legend_series[].axis_used` 显式区分 `left_y` 与 `right_y`。

## 2. 五类常见图件与非定量图件边界
| 图型 (`chart_family`) | 必提关键元素 | 计量与边界要点 |
|---|---|---|
| 曲线/动力学图 (`curve`) | 轴类型/单位/刻度、图例与色系、关键拐点或采样点 | 优先用 `measure --kind curve` 或 SVG 路径坐标标定，禁止凭目测编造 4 位小数 |
| 光谱图 (`spectrum`) | 峰位、峰强、基线偏移、半高宽（FWHM）、特征肩峰 | 可用 `measure --kind peaks` 标定局部峰与 FWHM；不凭单图强行断言完整化学组成 |
| 统计柱状/箱线图 (`bar`/`boxplot`) | 分组标签、柱高/中位数、误差棒上下限、`error_bar_definition`、`n`、显著性星号 | 可用 `measure --kind bars` 提取柱高与上须线；图注未说明 `SD`/`SEM`/`95% CI`/`IQR` 时必填 `unspecified` |
| 显微图像 (`microscopy`) | 比例尺标注值、像素长度、换算系数（`nm/px` 或 `µm/px`）、目标尺度/计数 | 依次核查 OME-TIFF Tag 270、ImageJ `1/XResolution`、基线 TIFF Tag 282/296 与图内可见比例尺；无标称长度时不强行换算 |
| 多子图组合 (`multi_panel`) | 按子图号（`a/b/c/d`）逐面板建项，严格绑定各自图注与坐标轴 | 绝不跨子图混用刻度、图例或结论 |
| 示意图/实物照 (`schematic`/`photo`) | 可见器件/流程节点、文字标注、箭头方向 | 标定置为 `not_applicable`，严禁虚构坐标读数 |
