# 坐标轴最小二乘标定、三层比例尺解码与曲线数字化手册

## 1. 线性与对数坐标轴最小二乘标定

给定像素刻度锚点序列 $\{(p_i, v_i)\}_{i=1}^{m}$（$m \ge 2$，字段支持 `pixel`/`px` 与 `value`/`data_value` 别名）：

- **线性轴（`linear`）**：拟合 $v = a \cdot p + b$，半像素物理不确定度为 $\Delta v = 0.5 |a|$。
- **对数轴（`log10`）**：要求全部 $v_i > 0$，拟合 $\log_{10}(v) = a \cdot p + b$，数据反演为 $v(p) = 10^{a p + b}$，半像素相对不确定度为 $\delta_r = (10^{0.5|a|} - 1) \times 100\%$。
- **双判据尺度误判拦截**：当锚点数 $m \ge 3$ 且全部 $v_i > 0$ 时，`metrology_auditor.py` 同步拟合线性与对数模型并计算 $R^2$ 与归一化 RMSE（NRMSE）；只要满足 `alt_r2 >= 0.992 且 decl_r2 < 0.965 且 4 * alt_nrmse < decl_nrmse` 或 `alt_nrmse < 0.025 且 decl_nrmse > max(0.10, 6 * alt_nrmse)`，即触发硬报错提示复核轴类型。
- **双 Y 轴与断裂轴**：左右纵轴分别建立独立标定对象并在图例注明 `left_y`/`right_y`；断裂轴按断口分段标定，不跨断口插值。

## 2. 显微图像三层物理比例尺解码与缺像素红线

对 `.tif` / `.tiff` 原图，`media_ingestor.py` 内置纯标准库 IFD 标签解析器，按以下优先级读取物理像素尺寸：

1. **OME-TIFF（Tag 270）**：解析 `ImageDescription` 中的 OME-XML `Pixels/@PhysicalSizeX` 与 `PhysicalSizeXUnit`（自动将 `nm`/`mm` 折算为 `µm/px`）。
2. **ImageJ 元数据（Tag 270 + Tag 282）**：当 Tag 270 包含 `ImageJ=` 与 `unit=um`/`µm`/`nm` 时，ImageJ 将“每物理单位像素数”写入 `XResolution`，物理尺寸为 $1 / \text{XResolution}$。
3. **基线 TIFF 6.0（Tag 282 + Tag 296）**：`ResolutionUnit = 2`（英寸）时为 $25400 / \text{XResolution}\;\mu\text{m/px}$；`ResolutionUnit = 3`（厘米）时为 $10000 / \text{XResolution}\;\mu\text{m/px}$。

对于正文或图注写明比例尺长度但未提供像素图像的图件（如 `500 nm scale bar`），须在 `scale_bars` 中如实登记 `labeled_length` 与 `unit`，并将 `pixel_length` 严格置为 `null`；任何对缺像素图件填写非空 `pixel_length` 的草稿都将被硬拦截。

## 3. 彩色曲线数字化（`digitize`）与伴随 CSV 结构

执行命令：
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py digitize \
  --image /input/fig1.png --box 80,40,560,360 \
  --x-anchors 80:0,560:200 --y-anchors 360:1,40:1000 \
  --x-scale linear --y-scale log10 --color "#0072B2" --samples 6
```

- **双模采样与端点提取**：光栅模式（依赖可选 `Pillow` + `numpy`）按欧氏 RGB 容限采样并在等距 `x` 窗口取 `y` 中位数；SVG 矢量模式用纯标准库直接提取 `<polyline>`/`<path>` 顶点。两种模式均同步输出采样点列表 `points` 与最左/最右曲线端点 `endpoints.start` / `endpoints.end`，并附带 `±0.5 px` 不确定度界。
- **结构化 CSV 列规范**：
  - `reconstructed-data.csv`（17 列）：`figure_id, panel, series, x_var, x_value, x_unit, y_var, y_value, y_unit, error_bar_type, error_low, error_high, n, sig_marker, reading_source, uncertainty_bound, locator`
  - `crosscheck-matrix.csv`（12 列）：`check_id, variable, figure_locator, figure_value, figure_unit, reference_locator, reference_value, reference_unit, unit_check, diff_summary, verdict, note`
