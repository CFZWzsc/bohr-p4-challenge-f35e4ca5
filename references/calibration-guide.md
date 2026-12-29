# 坐标轴标定、比例尺解码与曲线数字化技术指南

## 1. 线性与对数坐标轴最小二乘标定

给定像素刻度锚点序列 $\{(p_i, v_i)\}_{i=1}^{m}$（$m \ge 2$）：

- **线性轴（`linear`）**：拟合 $v = a \cdot p + b$，半像素物理不确定度为 $\Delta v = 0.5 |a|$。
- **对数轴（`log10`）**：要求全部 $v_i > 0$，拟合 $\log_{10}(v) = a \cdot p + b$，数据反演为 $v(p) = 10^{a p + b}$，半像素相对不确定度为 $\delta_r = (10^{0.5|a|} - 1) \times 100\%$。
- **尺标误判拦截**：当锚点数 $m \ge 3$ 且全部 $v_i > 0$ 时，`metrology_auditor.py` 会同步拟合线性与对数双模型；若备选尺度的归一化 RMSE 缩小 `4x` 以上且 $R^2_{\text{alt}} \ge 0.992$ 而声明尺度 $R^2 < 0.965$，将触发硬性报错提示核对轴类型。

## 2. 显微图像三层物理比例尺解码

对 `.tif` / `.tiff` 原图，`media_ingestor.py` 内置纯标准库 IFD 标签解析器，按以下优先级读取物理像素尺寸：

1. **OME-TIFF（Tag 270）**：解析 `ImageDescription` 中的 OME-XML `Pixels/@PhysicalSizeX` 与 `PhysicalSizeXUnit`（自动将 `nm`/`mm` 折算为 `µm/px`）。
2. **ImageJ 元数据（Tag 270 + Tag 282）**：当 Tag 270 包含 `ImageJ=` 与 `unit=um`/`µm`/`nm` 时，ImageJ 将“每物理单位像素数”写入 `XResolution`，物理尺寸为 $1 / \text{XResolution}$。
3. **基线 TIFF 6.0（Tag 282 + Tag 296）**：`ResolutionUnit = 2`（英寸）时为 $25400 / \text{XResolution}\;\mu\text{m/px}$；`ResolutionUnit = 3`（厘米）时为 $10000 / \text{XResolution}\;\mu\text{m/px}$。

对于正文或图注写明比例尺长度但未提供像素图像的图件（如 `500 nm scale bar`），须在 `scale_bars` 中如实登记 `labeled_length` 与 `unit`，并将 `pixel_length` 严格保持为 `null`。

## 3. 彩色曲线数字化（`digitize`）调用说明

执行命令：
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py digitize \
  --image /input/fig1.png --box 80,40,560,360 \
  --x-anchors 80:0,560:200 --y-anchors 360:1,40:1000 \
  --x-scale linear --y-scale log10 --color "#0072B2" --samples 6
```

- **光栅模式**：依赖容器内可选 `Pillow` 与 `numpy`，按欧氏 RGB 色彩容限提取目标曲线掩膜，并在等距 `x` 窗口内取 `y` 中位数以抑制网格线和噪点。
- **矢量 SVG 模式**：纯 Python 标准库直接解析 `<polyline>` / `<path>` 顶点并按锚点矩阵映射为物理坐标，自动附带 `±0.5 px` 不确定度界。
