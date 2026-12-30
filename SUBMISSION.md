# 参赛交付说明：科研图表计量审校与多源交叉核验工作台（SciFig Evidence Auditor v2）

## 好任务

在真实科研文献审阅与实验复现场景下，关键定量证据并非孤立存在于单段正文，而是同时分布在折线/动力学曲线图、光谱图、统计误差棒图、显微比例尺图以及配套的 CSV/Markdown/PDF/JSON 附表之中。脱离专项计量约束的基础模型在独立处理这类复合图文材料时，容易出现五类系统性偏差：一是将对数纵轴误按线性间隔直读，或在跨源换算时忽略 `mV/V`、`nm/µm`、`min^-1/s^-1` 单位量级；二是面对图注未说明含义的误差棒时擅自臆测为 `SD` 或 `SEM`（忽略 $\text{SD}=\sqrt{n}\cdot\text{SEM}$ 的实质差异），或为目测估读附加虚假高精度小数；三是在正文叙述与原表单元格存在数值矛盾时缺乏显式对账，甚至静默折中覆盖；四是在仅提供部分原图文件而其余图号仅见正文描述时，容易编造缺像素图件的刻度读数或比例尺像素长度；五是在面对非定量示意图、损坏图片或多样化的 `dict`/`list` 动态契约结构时缺乏稳健退路。构建一套可复核、带确定性计量校验与防幻觉护栏的科研图表解析技能，能够直接服务于同行评议数据质控与定量文献抽取。

## 好作品

本作品以详尽自洽的中文操作规范（`SKILL.md`）、两份专项技术参考（`references/{audit-protocol,calibration-guide}.md`）及五文件低耦合 Python 校验工具链（`scripts/run_skill_safe.py` + `scripts/scifig_verifier/{schema_types,media_ingestor,metrology_auditor,artifact_builder}.py`）协同构成四步非破坏性闭环：

1. **多源素材盘点与基线取证（`inspect`）**：离线遍历 `/input/` 内全部实供光栅图与 SVG 矢量图，自动输出分辨率、SHA-256、绘图区候选框、四边外边距墨迹、主色系中位 Hex、多子图白边提示、底部高对比比例尺线段候选、纯标准库三层 TIFF/OME-TIFF/ImageJ 物理像素尺寸解码及可选 `tesseract` 分区刻度坐标；同时无损抽取 CSV、TSV、Markdown、HTML、DOCX、PDF（含 `pdftotext` 退路与扫描件检测）及字典/列表型 JSON（含 `material.json` 内嵌表格与图注）中的全部表格与 `[Pnnn]` 逐字语料，生成 `<=5.4 KB` 的 `/app/work/stage1_brief.md` 并落盘首版诚实 `partial` 骨架以引导 Agent 完成视觉判读。另提供同步输出采样点与曲线起止端点的光栅/SVG 双模 `digitize` 命令。
2. **动态契约对齐与计量语义终检（`finalize` / `--case`）**：既可无损吸收 Agent 写入的 `/app/work/agent_analysis.json`（兼容 `chart_draft.json` 及 `reconstructed_data`/`subfigure`/`px`/`data_value` 等字段别名），也可独立完成确定性表-文-图注交叉核验：
   - **坐标轴与比例尺校验**：最小二乘拟合 `linear`/`log10` 锚点并输出 `±0.5 px` 物理误差界，采用 $R^2$ 与 NRMSE 双判据拦截线性/对数轴误标；统一审校 `scale_bars`，对缺像素图件保留标称长度同时强制阻断非空 `pixel_length` 编造。
   - **量纲缩放交叉核验与统计语义守恒**：基于 SI 量纲注册表按最小单位尺度缩放容限（避免 `5 nm` 与 `412 nm` 误判相等，同时精准认可 `412 nm == 0.412 µm` 并捕获 `0.048` vs `0.041 min^-1` 速率常数冲突），自动排除波长区间与比例尺误匹配，补齐图注与原表样本量 `n` 对账及 `table_only_text_silent` 全表覆盖条目；强制 `SD`/`SEM`/`SE`/`95% CI`/`IQR`/`MAD`/`range`/`none`/`not_applicable`/`unspecified` 误差棒规范与四级认知标签，拦截目测伪造四位小数及无干预依据的因果夸大。
   - **逐字引证回正与七件无损落盘**：优先保留 CSV 原始逗号行，对 `fidelity="verbatim"` 引文执行 `>=0.85` 近似对齐并拦截伪造引文；同步生成 7 份完整产物（Byte-0 优先排列 `case_id`/`status` 与全部 `dict`/`list` 契约根键且柔和压紧至 `<=18.5 KB` 并保底保留主峰读数的 `result.json`、7 节中文 `figure-report.md`、`figure-elements.json`、`axis-calibration.json`、`tables-extracted.json`、17 列 `reconstructed-data.csv` 与 12 列 `crosscheck-matrix.csv`）。
3. **零外依优先与异常降级**：纯 Python 3.10+ 标准库即可覆盖全部文本、表格、JSON、SVG、TIFF 元数据解码、最小二乘标定、交叉核验及正常/缺失/空目录/损坏图像四类稳健退出（零退出码、诚实状态码、绝不编造数据）；容器具备 `Pillow`/`numpy`/`pdfplumber`/`fitz`/`tesseract` 时自动启用增强视觉与 PDF 解析。

## 好效果

所有功能与边界检验均在本地隔离离线环境中完成（不含任何平台正式评测分数）：

- **12 项内置确定性自检（`--selftest`）全部通过**：逐一验证对数轴 OLS 拟合与误标拦截、ImageJ TIFF 比例尺解码、`>=0.85` 逐字引文回正与假引文拦截、小尺度 SI 单位与速率常数对比、SVG 曲线与端点数字化、`inspect(partial)->finalize(answered)` 生命周期、Byte-0 根键排序与 `list` 型契约 + `material.json` 内嵌表抽取、84×30 超大宽表柔和压紧至 `<=18.5 KB` 且保底留存 `>=3` 条主峰读数零省略号、波长范围/比例尺排除与 CSV 逗号保留、0 字节损坏图件诚实 `partial` 降级，以及缺失/空输入三态稳健退出。
- **多领域离线端到端实测验证**：在包内自带的固态电池循环 SVG 图+双表+缺像素 SEM 案例、催化动力学文本+双表案例及合成光催化紫外-可见光谱 SVG+双表案例上，命令行流水线均完整抽全原表、准确捕获正文与原表的数值偏差及跨单位等价关系、诚实登记未说明误差棒定义与缺像素比例尺缺口，并稳定产出全部 7 份结构化核验产物与严格合规的 `result.json`。正式对照增益以评测平台统一固定案例的实际运行轨迹为准。
