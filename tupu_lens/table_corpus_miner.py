"""Stage-1 generator-pipeline table miner, verbatim corpus indexer, and v2 gap scanner."""

from __future__ import annotations

import csv
import html.parser
import io
import itertools
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .domain_types import ExtractedTableRecord, MissingFigureGap, PassageRecord
from .raster_svg_probe import IMAGE_EXTS, VisualMetrologyProbe

try:
    import fitz  # type: ignore
except ImportError:
    fitz = None

try:
    import pypdf  # type: ignore
except ImportError:
    pypdf = None

try:
    import pdfplumber  # type: ignore
except ImportError:
    pdfplumber = None

_TEXT_SUFFIX_SET = frozenset({".md", ".txt", ".tex", ".rst", ".html", ".htm", ".xml"})
_MD_RULE_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_SECRET_FILTER_RE = re.compile(r"(?:api[_-]?key|secret|token|password|bearer|asp_|cpk_|sk-[A-Za-z0-9]{10,})", re.IGNORECASE)
_FIG_MENTION_RE = re.compile(
    r"(?:\b(?:Extended\s+Data\s+)?Fig(?:ure)?\.?\s*|附图\s*|图\s*)([S]?\d+)(?:\s*\(?([a-hA-H])\)?)?",
    re.IGNORECASE,
)
_TBL_MENTION_RE = re.compile(r"(?:\bTable\.?\s*|附表\s*|表\s*)([S]?\d+)", re.IGNORECASE)
_CAPTION_RE = re.compile(
    r"^\s*[*_#>\-\s]*(Fig(?:ure)?\.?|Extended\s+Data\s+Fig(?:ure)?\.?|Table\.?|Scheme\.?|附图|图|附表|表)\s*([S]?\d+[a-hA-H]?)\s*[:.\-—]?\s*(.+)$",
    re.IGNORECASE,
)


def read_text_safely(path: Path) -> str:
    for codec in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        with suppress(UnicodeDecodeError):
            return path.read_text(encoding=codec)
    return path.read_bytes().decode("utf-8", errors="replace")


def squash_spaces(raw: str) -> str:
    return " ".join(str(raw or "").split())


@dataclass(slots=True)
class CaseEnvelope:
    case_id: str = "unknown-case"
    topic_title: str = "科研图表解析与定量交叉核验"
    task_instruction: str = ""
    output_contract: dict[str, Any] = field(default_factory=dict)
    allowed_statuses: tuple[str, ...] = ()
    case_json_present: bool = False

    @property
    def contract_keys(self) -> tuple[str, ...]:
        return tuple(self.output_contract.keys())

    def export_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "topic_title": self.topic_title,
            "task_instruction": self.task_instruction,
            "output_contract": dict(self.output_contract),
            "output_contract_keys": list(self.contract_keys),
            "allowed_statuses": list(self.allowed_statuses),
            "case_json_present": self.case_json_present,
        }


class _HtmlTableStream(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._state = 0  # 0=outside, 1=in_table, 2=in_cell
        self._grid: list[list[str]] = []
        self._row: list[str] = []
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        match (tag.lower(), self._state):
            case ("table", _):
                self._state, self._grid = 1, []
            case ("tr", 1 | 2):
                self._row = []
            case ("td" | "th", 1 | 2):
                self._state, self._buf = 2, []
            case _:
                pass

    def handle_endtag(self, tag: str) -> None:
        match (tag.lower(), self._state):
            case ("td" | "th", 2):
                self._state = 1
                self._row.append(squash_spaces("".join(self._buf)))
            case ("tr", 1 | 2):
                if any(self._row):
                    self._grid.append(self._row)
            case ("table", 1 | 2):
                self._state = 0
                if len(self._grid) >= 2:
                    self.tables.append(self._grid)
            case _:
                pass

    def handle_data(self, data: str) -> None:
        if self._state == 2:
            self._buf.append(data)


def _yield_markdown_tables(text: str) -> Iterator[list[list[str]]]:
    lines = text.splitlines()
    cursor, total = 0, len(lines)
    while cursor + 1 < total:
        if "|" in lines[cursor] and _MD_RULE_RE.match(lines[cursor + 1]):
            header = [cell.strip() for cell in lines[cursor].strip().strip("|").split("|")]
            body = list(itertools.takewhile(lambda ln: "|" in ln and bool(ln.strip()), lines[cursor + 2 :]))
            rows = [header, *([cell.strip() for cell in ln.strip().strip("|").split("|")] for ln in body)]
            if len(rows) >= 2:
                yield rows
            cursor += 2 + len(body)
        else:
            cursor += 1


def _yield_docx_content(path: Path) -> tuple[list[list[list[str]]], list[str]]:
    grids: list[list[list[str]]] = []
    paras: list[str] = []
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with suppress(Exception):
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return grids, paras
            xml_root = ET.fromstring(zf.read("word/document.xml"))
        grids = [
            rows
            for tbl in xml_root.findall(".//w:tbl", ns)
            if len(
                rows := [
                    row
                    for tr in tbl.findall(".//w:tr", ns)
                    if any(
                        row := [
                            squash_spaces("".join(t.text or "" for t in tc.findall(".//w:t", ns)))
                            for tc in tr.findall("./w:tc", ns)
                        ]
                    )
                ]
            ) >= 2
        ]
        paras = [
            txt
            for p in xml_root.findall(".//w:p", ns)
            if (txt := "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip())
        ]
    return grids, paras


def _yield_json_tables(node: Any, rel: str, trail: str = "") -> Iterator[tuple[str, list[list[str]]]]:
    def _records_to_grid(seq: list[Any]) -> list[list[str]] | None:
        dicts = [item for item in seq if isinstance(item, dict) and item]
        if len(dicts) < 2:
            return None
        cols = list(dict.fromkeys(str(k) for d in dicts for k in d.keys()))
        if not (2 <= len(cols) <= 24):
            return None
        return [cols, *([["" if d.get(k) is None else str(d.get(k)) for k in cols] for d in dicts[:200]])]

    match node:
        case list() as arr:
            if grid := _records_to_grid(arr):
                yield f"{rel}{trail}", grid
        case dict() as obj:
            for key, val in obj.items():
                match (key, val):
                    case ("tables" | "rows" | "data" | "records" | "measurements" | "table_data", list() as seq) if seq:
                        if isinstance(seq[0], dict) and isinstance(seq[0].get("rows"), list):
                            for idx, entry in enumerate(seq):
                                raw_r = entry.get("rows") or []
                                hdr = entry.get("header") or (raw_r[0] if raw_r else [])
                                if raw_r and isinstance(raw_r[0], list):
                                    combined = raw_r if raw_r[0] == hdr else [hdr, *raw_r]
                                    yield f"{rel}{trail}#{key}[{idx}]", [[str(c) for c in r] for r in combined]
                        elif grid := _records_to_grid(seq):
                            yield f"{rel}{trail}#{key}", grid
                    case (_, dict() as child) if len(trail) < 40:
                        yield from _yield_json_tables(child, rel, f"{trail}.{key}")
                    case _:
                        pass
        case _:
            pass


def _extract_pdf_bundle(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int | None, str, list[list[str]]]], bool]:
    pages: list[tuple[int, str]] = []
    tables: list[tuple[int | None, str, list[list[str]]]] = []
    if path.stat().st_size == 0:
        return pages, tables, True

    if fitz is not None:
        with suppress(Exception):
            doc = fitz.open(str(path))
            try:
                for pi in range(len(doc)):
                    pg = doc[pi]
                    pages.append((pi + 1, pg.get_text("text") or ""))
                    tf = pg.find_tables()
                    for tb in (list(tf.tables) if tf and getattr(tf, "tables", None) else ()):
                        grid = [[squash_spaces(c or "") for c in r] for r in (tb.extract() or ())]
                        if len(grid) >= 2 and any(any(r) for r in grid):
                            tables.append((pi + 1, "pdf_table", grid))
            finally:
                doc.close()
            return pages, tables, bool(pages) and sum(len(t.strip()) for _, t in pages) < 25

    if pdfplumber is not None:
        with suppress(Exception):
            with pdfplumber.open(str(path)) as pdf:
                for pi, pg in enumerate(pdf.pages, 1):
                    pages.append((pi, pg.extract_text() or ""))
                    for raw_t in pg.extract_tables() or ():
                        grid = [[squash_spaces(c or "") for c in r] for r in raw_t if r]
                        if len(grid) >= 2 and any(any(r) for r in grid):
                            tables.append((pi, "pdf_table_plumber", grid))

    if not pages and pypdf is not None:
        with suppress(Exception):
            reader = pypdf.PdfReader(str(path))
            pages = [(i, pg.extract_text() or "") for i, pg in enumerate(reader.pages, 1)]

    if not pages and (tool := shutil.which("pdftotext")):
        with suppress(Exception):
            proc = subprocess.run([tool, str(path), "-"], capture_output=True, text=True, timeout=20, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                pages = [(i, blk) for i, blk in enumerate(proc.stdout.split("\x0c"), 1) if blk.strip()]

    if not pages:
        with suppress(Exception):
            raw_latin = path.read_bytes().decode("latin-1", errors="ignore")
            if chunks := re.findall(r"\(([^()\\]{4,240})\)\s*Tj", raw_latin):
                pages = [(1, " ".join(chunks))]

    return pages, tables, (not pages) or sum(len(t.strip()) for _, t in pages) < 25


def _build_brief_lines(manifest: dict[str, Any]) -> Iterator[str]:
    meta = manifest["case_meta"]
    yield f"# 阶段一资产与素材简报（`{meta['case_id']}`）"
    yield ""
    yield f"- **任务主题**：{meta['topic_title']}"
    yield f"- **契约根键 ({len(meta['output_contract_keys'])})**：`{', '.join(meta['output_contract_keys']) or '(未声明)'}`"
    yield f"- **状态枚举**：`{', '.join(meta['allowed_statuses']) or 'answered | partial | insufficient_evidence | input_error'}`"
    if instr := squash_spaces(meta.get("task_instruction") or ""):
        yield f"- **任务说明**：{instr[:260]}"
    yield ""

    visuals = manifest["images"]
    yield f"## 1. 实供原图清单（{len(visuals)} 张）"
    if not visuals:
        yield "- （未提供原图文件）严禁编造图内数值，请诚实登记缺口。"
    for vis in visuals:
        dim = f"{vis['width_px']}x{vis['height_px']} px" if vis.get("width_px") else "无法解码"
        yield f"- `{vis['rel_path']}` | 格式=`{vis.get('format')}` | 状态=`{vis['status']}` | 尺寸=`{dim}` | 布局=`{vis['panel_layout_hint']}` | 绘图框=`{vis.get('plot_box_candidate_px')}`"
        if (boxes := vis.get("plot_boxes_px")) and len(boxes) >= 2:
            yield f"  - 多子图框坐标：{boxes}"
        if sc := vis.get("tiff_physical_scale"):
            yield f"  - TIFF 物理比例尺：`{sc['pixel_size']} {sc['unit_per_pixel']}`（{sc['source']}）"
        if cols := vis.get("series_color_clusters"):
            yield "  - 系列主色系：" + "、".join(f"{c['hex']}({c['share_pct']}%)" for c in cols[:4])
        if ticks := vis.get("svg_numeric_ticks"):
            yield "  - SVG 刻度锚点：[" + ", ".join(f"{t['text']}@({t['xy'][0]},{t['xy'][1]})" for t in ticks[:14]) + "]"
        if labels := vis.get("svg_text_nodes"):
            yield "  - SVG 文本标注：" + " | ".join(t["text"] for t in labels[:12])
        if paths := vis.get("svg_series_paths"):
            yield "  - SVG 曲线采样：" + "; ".join(f"{p['label']}({p['stroke']}, pts={p['points_count']}, sample={p['sample_xy_px'][:3]})" for p in paths[:4])
        if (ocr := vis.get("ocr_summary")) and ocr.get("tokens_count", 0) > 0:
            yield f"  - OCR({ocr['engine']}) 刻度：[" + ", ".join(f"{t['text']}@({t['center'][0]},{t['center'][1]}:{t['zone']})" for t in ocr.get("axis_tick_candidates", [])[:10]) + "]"
        if sbs := vis.get("scalebar_line_candidates_px"):
            yield "  - 比例尺候选线段：" + ", ".join(f"len={s['pixel_length']}px@y={s['y_px']}" for s in sbs)
        if anoms := vis.get("anomalies"):
            yield "  - 图像异常：" + "; ".join(f"{a['kind']}: {a['detail']}" for a in anoms)
    yield ""

    gaps = manifest["missing_pixel_figure_gaps"]
    yield f"## 2. 未给像素图注缺口（{len(gaps)} 项，严禁构造数值）"
    yield from (
        (f"- `{g['figure_id']}`（来源 `{g['source_file']}` `{','.join(g['paragraph_ids'])}`）：{squash_spaces(g['caption_or_mention'])[:150]}" for g in gaps)
        if gaps
        else ("- 无。",)
    )
    yield ""

    tbls = manifest["tables"]
    yield f"## 3. 原表全量抽取（{len(tbls)} 张，完整表在 `/app/output/tables-extracted.json`）"
    if not tbls:
        yield "- 无原表。"
    for tb in tbls[:8]:
        yield f"- `{tb['table_id']}`（`{tb['source_file']}`，{tb['row_count']}x{tb['col_count']}，`{tb['format']}`）：表头=`{' | '.join(tb['header'][:8])}`"
        yield from (f"  - R{ri}: {' | '.join(str(c) for c in row[:8])}" for ri, row in enumerate(tb["rows"][1:5], 1))
    yield ""

    yield "## 4. 原文逐字锚点索引（`[Pnnn]`）"
    text_only = (p for p in manifest["passages"] if not p["paragraph_id"].startswith("TBL-"))
    for p in itertools.islice(text_only, 16):
        pg = f" p.{p['page']}" if p.get("page") else ""
        yield f"- `[{p['paragraph_id']}]`（`{p['source_file']}{pg}`）：{squash_spaces(p['text'])[:210]}"


class CorpusTableMiner:
    """Stage-1 ingestor emitting workspace_manifest.json, tables-extracted.json & stage1_brief.md."""

    @staticmethod
    def load_case_envelope(input_dir: Path) -> CaseEnvelope:
        env = CaseEnvelope()
        cpath = input_dir / "case.json"
        if not cpath.is_file():
            return env
        with suppress(Exception):
            raw = json.loads(read_text_safely(cpath))
            if not isinstance(raw, dict):
                return env
            env.case_json_present = True
            env.case_id = str(raw.get("case_id") or raw.get("id") or env.case_id)
            env.topic_title = str(raw.get("topic_title") or raw.get("title") or env.topic_title)
            env.task_instruction = str(raw.get("task_instruction") or raw.get("instruction") or "")
            match raw.get("output_contract"):
                case dict() as spec:
                    env.output_contract = dict(spec)
                    if "|" in (st_spec := str(spec.get("status") or "")):
                        env.allowed_statuses = tuple(tok.strip() for tok in st_spec.split("|") if tok.strip())
                case list() as keys:
                    env.output_contract = {str(k): "required" for k in keys if str(k).strip()}
                case _:
                    pass
        return env

    @staticmethod
    def _discover_gaps(
        visuals: list[dict[str, Any]],
        fig_mentions: list[dict[str, Any]],
        captions: list[dict[str, Any]],
    ) -> tuple[list[MissingFigureGap], list[str]]:
        def _fig_num_from_name(fname: str) -> str | None:
            if hit := re.search(r"(?:fig(?:ure)?|img|panel|chart|plot|图)[_\-\s]*([S]?\d+)", fname, re.IGNORECASE):
                return hit.group(1).upper()
            if hit2 := re.search(r"(?:^|[_\-\s])([S]?\d+)(?:[_\-\s.]|$)", fname, re.IGNORECASE):
                return hit2.group(1).upper()
            return None

        usable = [v for v in visuals if v.get("status") != "empty_or_corrupt"]
        supplied = {num for v in usable if (num := _fig_num_from_name(str(v.get("file") or "")))}
        if len(usable) == 1 and not supplied and fig_mentions:
            supplied.add(str(fig_mentions[0]["figure_num"]).upper())

        cap_map = {
            m.group(1).upper(): cap["text"]
            for cap in captions
            if cap["kind"].startswith(("fig", "extended", "图", "附图")) and (m := re.match(r"([S]?\d+)", cap["label"], re.IGNORECASE))
        }
        gaps = [
            MissingFigureGap(
                figure_id=fm["figure_id"],
                source_file=fm["source_file"],
                paragraph_ids=tuple(fm["paragraph_ids"][:4]),
                caption_or_mention=cap_map.get(str(fm["figure_num"]).upper(), fm["sample_quote"])[:240],
            )
            for fm in fig_mentions
            if str(fm["figure_num"]).upper() not in supplied
        ]
        return gaps, sorted(supplied)

    @classmethod
    def _emit_empty_degradation(cls, env: CaseEnvelope, reason: str, work_dir: Path, out_dir: Path, missing_dir: bool) -> dict[str, Any]:
        status_val = "input_error" if missing_dir else "insufficient_evidence"
        if env.allowed_statuses:
            status_val = next(
                (c for c in ("insufficient_evidence", "insufficient_input", "input_error", "partial") if c in env.allowed_statuses),
                env.allowed_statuses[0],
            )
        payload: dict[str, Any] = {
            "case_id": env.case_id,
            "status": status_val,
            "status_reason": f"输入素材缺失或为空（{reason}），未构造任何图表或表格数据。",
            "result": {"summary": f"未检测到可解析材料（{reason}）。", "figures_analyzed": 0, "tables_extracted": 0},
            "claims": [],
            "evidence": [],
            "uncertainties": [{"kind": reason, "item": "/input", "detail": f"目录状态：{reason}；按诚实降级规范中止解析。"}],
            "missing_pixel_figure_gaps": [],
            "artifacts": {"tables_extracted": "/app/output/tables-extracted.json"},
            **{ck: f"not_available ({reason})" for ck in env.contract_keys if ck not in {"case_id", "status", "result", "claims", "evidence", "uncertainties"}},
        }
        (out_dir / "tables-extracted.json").write_text(json.dumps({"case_id": env.case_id, "table_count": 0, "tables": []}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (work_dir / "stage1_brief.md").write_text(f"# 阶段一资产与素材简报\n\n- 运行状态：`{status_val}`（`{reason}`）\n", encoding="utf-8")
        return {"ok": True, "stage": "scan", "status": status_val, "reason": reason, "images_count": 0, "tables_count": 0, "passages_count": 0, "missing_pixel_gaps": 0}

    @classmethod
    def run_scan(cls, input_dir: Path, work_dir: Path, out_dir: Path) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        exists = input_dir.is_dir()
        files = sorted(p for p in input_dir.rglob("*") if p.is_file()) if exists else []
        env = cls.load_case_envelope(input_dir) if exists else CaseEnvelope()

        material_files = [p for p in files if p.name.lower() not in {"case.json", "target-fields.json"}]
        empty_only = exists and not material_files and (not env.case_json_present or (env.case_id == "unknown-case" and not env.task_instruction and not env.contract_keys))
        if not exists or not files or empty_only:
            reason = "input_directory_missing" if not exists else ("input_directory_empty" if not files else "empty_case_without_materials")
            return cls._emit_empty_degradation(env, reason, work_dir, out_dir, missing_dir=not exists)

        visuals: list[dict[str, Any]] = []
        raw_tables: list[ExtractedTableRecord] = []
        passages: list[PassageRecord] = []
        captions: list[dict[str, Any]] = []
        fig_index: dict[str, dict[str, Any]] = {}
        tbl_mentions: set[str] = set()
        scanned_pdfs: list[str] = []

        def _ingest_text(rel: str, text: str, page: int | None = None) -> None:
            for block in (b.strip() for b in re.split(r"\n\s*\n+", text)):
                if len(block) < 8 or _SECRET_FILTER_RE.search(block):
                    continue
                pid = f"P{len(passages) + 1:03d}"
                passages.append(PassageRecord(pid, rel, page, block))
                captions.extend(
                    {"kind": m.group(1).strip().rstrip(".").lower(), "label": m.group(2).strip(), "paragraph_id": pid, "source_file": rel, "page": page, "text": ln.strip()[:340]}
                    for ln in block.splitlines()
                    if (m := _CAPTION_RE.match(ln))
                )
                for fm in _FIG_MENTION_RE.finditer(block):
                    num, sub = fm.group(1).upper(), (fm.group(2) or "").lower()
                    slot = fig_index.setdefault(f"Figure {num}", {"figure_id": f"Figure {num}", "figure_num": num, "subpanels_mentioned": [], "paragraph_ids": [], "sample_quote": block[:220], "source_file": rel})
                    if sub and sub not in slot["subpanels_mentioned"]:
                        slot["subpanels_mentioned"].append(sub)
                    if pid not in slot["paragraph_ids"]:
                        slot["paragraph_ids"].append(pid)
                tbl_mentions.update(f"Table {m.group(1).upper()}" for m in _TBL_MENTION_RE.finditer(block))

        def _push_table(rel: str, fmt: str, grid: list[list[str]], page: int | None = None) -> None:
            if not grid:
                return
            rows_t = tuple(tuple(str(c) for c in r) for r in grid)
            raw_tables.append(ExtractedTableRecord(f"T{len(raw_tables) + 1}", rel, fmt, page, rows_t[0], rows_t))

        for fp in files:
            rel, lname, ext = fp.relative_to(input_dir).as_posix(), fp.name.lower(), fp.suffix.lower()
            if ext in IMAGE_EXTS:
                visuals.append(VisualMetrologyProbe.inspect_visual_file(fp, rel))
                continue
            if lname in {"case.json", "target-fields.json"}:
                continue
            match ext:
                case ".csv" | ".tsv":
                    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(read_text_safely(fp)), delimiter="\t" if ext == ".tsv" else ",") if any(c.strip() for c in r)]
                    _push_table(rel, ext[1:], rows)
                case ".md" | ".txt":
                    txt = read_text_safely(fp)
                    _ingest_text(rel, txt)
                    if lname != "task.md":
                        for grid in _yield_markdown_tables(txt):
                            _push_table(rel, "markdown", grid)
                case ".html" | ".htm":
                    txt = read_text_safely(fp)
                    _ingest_text(rel, txt)
                    parser = _HtmlTableStream()
                    parser.feed(txt)
                    for grid in parser.tables:
                        _push_table(rel, "html_table", grid)
                case ".docx":
                    grids, paras = _yield_docx_content(fp)
                    for grid in grids:
                        _push_table(rel, "docx_table", grid)
                    if paras:
                        _ingest_text(rel, "\n\n".join(paras))
                case ".json":
                    with suppress(Exception):
                        parsed = json.loads(read_text_safely(fp))
                        for src_tag, grid in _yield_json_tables(parsed, rel):
                            _push_table(src_tag, "json_table", grid)
                        if len(blob := json.dumps(parsed, ensure_ascii=False)) <= 120000:
                            _ingest_text(rel, blob)
                case ".pdf":
                    pdf_pages, pdf_tbls, is_scan = _extract_pdf_bundle(fp)
                    if is_scan:
                        scanned_pdfs.append(rel)
                    for pg, txt in pdf_pages:
                        _ingest_text(rel, txt, page=pg)
                    for pg, fmt, grid in pdf_tbls:
                        _push_table(rel, fmt, grid, page=pg)
                case _ if ext in _TEXT_SUFFIX_SET:
                    _ingest_text(rel, read_text_safely(fp))
                case _:
                    pass

        passages.extend(
            PassageRecord(f"TBL-{tb.table_id}", tb.source_file, tb.page, "\n".join(" | ".join(r) for r in tb.rows[:60]))
            for tb in raw_tables
            if tb.rows
        )

        gaps, supplied_nums = cls._discover_gaps(visuals, list(fig_index.values()), captions)
        manifest: dict[str, Any] = {
            "case_meta": env.export_dict(),
            "runtime_capabilities": VisualMetrologyProbe.probe_capabilities(),
            "input_files": [p.relative_to(input_dir).as_posix() for p in files],
            "images": visuals,
            "supplied_figure_numbers": supplied_nums,
            "tables": [t.to_dict() for t in raw_tables],
            "passages": [p.to_dict() for p in passages],
            "captions": captions,
            "figure_mentions": list(fig_index.values()),
            "table_mentions": sorted(tbl_mentions),
            "scanned_pdfs": scanned_pdfs,
            "missing_pixel_figure_gaps": [g.to_dict() for g in gaps],
        }

        (work_dir / "workspace_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        brief_text = "\n".join(_build_brief_lines(manifest)).strip() + "\n"
        if len(raw_b := brief_text.encode("utf-8")) > 5400:
            brief_text = raw_b[:5340].decode("utf-8", errors="ignore").rstrip() + "\n\n...（完整清单见 `/app/work/workspace_manifest.json`）\n"
        (work_dir / "stage1_brief.md").write_text(brief_text, encoding="utf-8")

        (out_dir / "tables-extracted.json").write_text(
            json.dumps({"case_id": env.case_id, "table_count": len(raw_tables), "tables": manifest["tables"]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        early_payload: dict[str, Any] = {
            "case_id": env.case_id,
            "status": "partial",
            "status_reason": "已完成阶段一资产盘点与原表提取，待写入 /app/work/analysis_draft.json 并执行 build --autofix。",
            "result": {"stage": "stage1_scan_only", "images_found": [v["rel_path"] for v in visuals], "tables_extracted": len(raw_tables), "missing_pixel_figure_gaps": [g.figure_id for g in gaps]},
            "claims": [],
            "evidence": [],
            "uncertainties": [
                {"kind": "stage1_only", "item": "analysis_draft.json", "detail": "请先写入结构化分析草稿再执行阶段三 build --autofix。"},
                *({"kind": "pixel_not_supplied", "item": g.figure_id, "detail": g.policy_note} for g in gaps),
            ],
            "missing_pixel_figure_gaps": manifest["missing_pixel_figure_gaps"],
            **{ck: "pending_stage3_build" for ck in env.contract_keys if ck not in {"case_id", "status", "result", "claims", "evidence", "uncertainties"}},
        }
        (out_dir / "result.json").write_text(json.dumps(early_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        return {
            "ok": True,
            "stage": "scan",
            "case_id": env.case_id,
            "status": "partial",
            "images_count": len(visuals),
            "tables_count": len(raw_tables),
            "passages_count": len(passages),
            "missing_pixel_gaps": len(gaps),
            "brief_path": "/app/work/stage1_brief.md",
            "brief_bytes": len(brief_text.encode("utf-8")),
            "next_action": "READ_BRIEF_AND_WRITE_ANALYSIS_DRAFT",
        }
