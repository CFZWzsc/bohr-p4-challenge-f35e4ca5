# 作品交付说明：科研图表证据核验器（SciFig Evidence Auditor）

## 好任务

学术文献里的核心实验证据横跨曲线图、统计图、显微图、数据附表与正文段落。普通大模型在读图审稿中高频出现四类硬伤：一是混淆对数刻度与线性刻度或丢失 `mV/V`、`nm/µm` 单位前缀；二是将未标明含义的误差棒擅自当作 `SD` 或 `SEM`，或给肉眼估计附带虚高小数位；三是面对正文文字与表格单元格之间的数值矛盾时含糊带过甚至静默取平均；四是在输入仅提供单张实供图像与多份原表时，顺手为缺失像素的其余图注编造读数或比例尺像素值。打造一套可复核、带计量护栏的图表核验 Skill，对论文审稿与实验数据复现具有直接工程意义。

## 好作品

本 Skill 采用精简中文规程（`SKILL.md`）搭配五模块零外依优先 Python 引擎（`scripts/run_skill_safe.py` + `scripts/scifig_verifier/{schema_types,media_ingestor,metrology_auditor,artifact_builder}.py`）：

1. **多源素材与元数据采集（`inspect`）**：自动识别实供光栅图与 SVG 矢量图（尺寸、绘图框边界、主色系、裁边/过曝提示、纯标准库三层 TIFF/OME-TIFF/ImageJ 物理像素比例尺解码及可选 OCR 刻度），全量解析 CSV/TSV/Markdown/HTML/DOCX/JSON/PDF 原始表格，按段建立 `[Pnnn]` 逐字索引，并自动分拣出图注提及但无像素文件的缺口清单，生成 `<=5.5 KB` 的 `/app/work/stage1_brief.md` 便于 Agent 快速决策。另提供支持矢量与光栅双模的 `digitize` 曲线标定取点命令。
2. **计量校准与语义审计（`finalize` / `--case`）**：既支持无损吸收并校验 Agent 撰写的 `--agent-json`，也支持脱离草稿独立完成全流程文本-表格-图注确定性交叉核验：
   - 最小二乘校验 `linear` 与 `log10` 坐标锚点残差，自动计算 `±0.5 px` 物理误差界并拦截对数/线性误标；
   - 统一审校 `scale_bars`（实供图像核对 TIFF 物理尺度，缺像素图强制 `pixel_length=null` 防编造）；
   - 依据统计报告规范审校 `SD`/`SEM`/`95% CI`/`IQR`/`unspecified` 误差棒定义与样本量 `n` 关联，补齐缺失的 `uncertainty_bound` 并阻断目测伪造四位小数；
   - 基于 SI 量纲注册表自动判别 `unit_mismatch`、`discrepancy` 与 `incomparable_metric`，并列保留双边原值；执行 `>=0.85` 近似逐字引文对齐并阻断虚假引用与因果夸大；
   - 同步落盘 7 份产物（`result.json`、`figure-report.md`、`figure-elements.json`、`axis-calibration.json`、`tables-extracted.json`、`reconstructed-data.csv`、`crosscheck-matrix.csv`），自适应控容至 `<=20 KB` 且不丢失任何动态契约根键。
3. **适用与降级**：核心路径仅需 Python 3.10+ 标准库即可处理文本、表格、SVG、TIFF 元数据与三态降级（缺输入返回 `input_error`，空语料返回 `insufficient_evidence`，均安全退出零码）；检测到 `Pillow`/`numpy`/`pdfplumber`/`fitz`/`pytesseract` 时自动开启增强视觉与 PDF 解析。

## 好效果

全部检验均在离线沙盒内完成，不虚构任何平台评测分数：

- **内置离线自检（`--selftest`）**：覆盖对数轴 OLS 拟合与误标拦截、ImageJ TIFF 比例尺解码、`>=0.85` 引文对齐与假引文拦截、SVG 曲线数字化、单位量级冲突与缺像素编造阻断，以及正常/缺失/空输入三态健壮性。
- **跨领域示例验证**：在自带的固态电池循环 SVG 图+表格+缺像素 SEM 案例及公开催化动力学示例上，确定性流水线均可零人工干预地抽全表格、定位正文与原表数值偏差、登记未说明误差棒与缺像素比例尺边界，且在正常可解样本上稳定产出紧凑合规的非 `partial` 结构化 `result.json`。正式对照增益以平台固定案例实际运行记录为准。
