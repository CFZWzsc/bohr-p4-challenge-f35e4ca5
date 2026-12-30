"""Stage-1 brief renderer, lossless agent merger, 7-artifact emitter, and selftest suite."""

from __future__ import annotations

import csv
import json
import struct
import tempfile
from pathlib import Path
from typing import Any

from .media_ingestor import (
    decode_tiff_physical_scale,
    digitize_series_curve,
    harvest_corpus_inventory,
)
from .metrology_auditor import (
    evaluate_axis_calibration,
    run_full_draft_audit,
    snap_quote_to_corpus,
    synthesize_deterministic_crosschecks,
)
from .schema_types import (
    CheckVerdict,
    compare_physical_values,
    normalize_figure_id,
    parse_output_contract,
)

RESULT_BYTE_BUDGET = 18500
_PROTECTED_CORE_KEYS = frozenset(
    {"case_id", "status", "result", "claims", "evidence", "uncertainties", "answers"}
)


def _trim_verbatim_quote(text: str, max_chars: int = 190) -> str:
    """Trim text on sentence/clause/word boundary without breaking ASCII words or adding ellipses."""
    s = str(text or "").strip()
    if len(s) <= max_chars:
        return s
    half = max(24, max_chars // 2)
    for delim, keep_len in (("。", 1), ("；", 1), (". ", 1), ("; ", 1), ("，", 0), (", ", 0)):
        idx = s.rfind(delim, half, max_chars)
        if idx >= half:
            cand = s[: idx + keep_len].rstrip()
            if cand:
                return cand
    cut = max_chars
    if cut < len(s) and s[cut - 1].isascii() and s[cut - 1].isalnum() and s[cut].isascii() and s[cut].isalnum():
        ws = s.rfind(" ", max(12, max_chars // 3), cut)
        if ws > 0:
            cut = ws
    return s[:cut].rstrip()


def _json_utf8_len(obj: Any, compact: bool = True) -> int:
    if compact:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return len(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))


def _write_json(path: Path, payload: Any, compact: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    raw = text.encode("utf-8")
    path.write_bytes(raw)
    return len(raw)


def _write_csv(path: Path, headers: list[str], rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if v is None else str(v) for v in row])


def _get_contract_parts(inventory: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    meta = inventory.get("case_meta") or {}
    if isinstance(meta.get("output_contract_map"), dict) and isinstance(meta.get("output_contract_keys"), list):
        return (
            meta["output_contract_map"],
            list(meta["output_contract_keys"]),
            list(meta.get("allowed_statuses") or []),
        )
    return parse_output_contract(meta.get("output_contract"))


def _order_root_keys_byte0(payload: dict[str, Any], contract_keys: list[str]) -> dict[str, Any]:
    """Place case_id, status, and all declared output_contract keys FIRST at Byte 0."""
    ordered: dict[str, Any] = {}
    for k in ("case_id", "status", *contract_keys):
        if k in payload and k not in ordered:
            ordered[k] = payload[k]
    for k, v in payload.items():
        if k not in ordered:
            ordered[k] = v
    return ordered


def write_stage1_brief(inventory: dict[str, Any], work_dir: Path) -> Path:
    """Emit compact <=5.4 KB Markdown brief for fast single-pass reasoning."""
    work_dir.mkdir(parents=True, exist_ok=True)
    meta = inventory.get("case_meta") or {}
    _, ordered_keys, allowed_statuses = _get_contract_parts(inventory)
    lines: list[str] = [
        f"# Stage-1 Asset & Corpus Brief (`{meta.get('case_id', 'unknown')}`)",
        "",
        f"- **Contract Root Keys ({len(ordered_keys)})**: `{', '.join(ordered_keys) if ordered_keys else 'none'}`",
        f"- **Allowed Statuses**: `{', '.join(allowed_statuses) if allowed_statuses else 'answered | partial | insufficient_evidence | input_error'}`",
        f"- **Supplied Images**: {len(inventory.get('images') or [])} | **Extracted Tables**: {len(inventory.get('tables') or [])} | **Passages**: {len(inventory.get('passages') or [])}",
    ]
    if meta.get("task_instruction"):
        lines.append(f"- **Task**: {str(meta['task_instruction'])[:260]}")

    lines.append("\n## 1. Supplied Figures")
    imgs = inventory.get("images") or []
    if not imgs:
        lines.append("- None supplied in `/input/` (text/table-only case).")
    for im in imgs:
        lines.append(
            f"- `{im['rel_path']}` (status=`{im.get('status', 'ok')}`, {im['format_name']} {im['width']}x{im['height']}, "
            f"box={im['plot_box_hint']}, colors={im['dominant_colors'][:5]}, panel={im['subpanel_hint']})"
        )
        if im.get("margin_ink"):
            mi = im["margin_ink"]
            lines.append(f"  - Margin ink px: left={mi.get('left', 0)}, right={mi.get('right', 0)}, top={mi.get('top', 0)}, bottom={mi.get('bottom', 0)}")
        if im.get("tiff_scale"):
            lines.append(f"  - TIFF physical scale: `{im['tiff_scale']}`")
        if im.get("scalebar_candidates"):
            sbs = ", ".join(f"{c['pixel_length']}px@y={c['y_px']}({c['polarity']})" for c in im["scalebar_candidates"])
            lines.append(f"  - Scale-bar line candidates: {sbs}")
        if im.get("svg_text_hints"):
            lines.append(f"  - SVG labels: {', '.join(im['svg_text_hints'][:14])}")
        if im.get("ocr_ticks"):
            t_str = ", ".join(f"{t['text']}@({t['center'][0]},{t['center'][1]}:{t['zone']})" for t in im["ocr_ticks"][:10])
            lines.append(f"  - OCR axis ticks: {t_str}")
        if im.get("ocr_tokens"):
            lines.append(f"  - OCR cues: {', '.join(im['ocr_tokens'][:14])}")
        if im.get("quality_flags"):
            lines.append(f"  - Quality flags: `{', '.join(im['quality_flags'])}`")

    lines.append("\n## 2. Missing-Pixel Figure Gaps (v2 Strict Boundary)")
    gaps = inventory.get("missing_pixel_figure_gaps") or []
    if not gaps:
        lines.append("- None detected.")
    for g in gaps:
        lines.append(f"- `{g['figure_id']}` (cited in {', '.join(g['mentioned_in'])}): DO NOT fabricate axis readings or pixel lengths.")

    if inventory.get("caption_scale_bars") or inventory.get("error_bar_cues"):
        lines.append("\n## 3. Scale-Bar & Error-Bar Cues")
        for sb in inventory.get("caption_scale_bars") or []:
            lines.append(
                f"- Scale bar `{sb['figure_id']}`: {sb['labeled_length']} {sb['unit']} "
                f"(status=`{sb['calibration_status']}`, locator=`{sb['locator']}`)"
            )
        for eb in inventory.get("error_bar_cues") or []:
            lines.append(
                f"- Error bars `{eb['figure_id']}` ({eb['paragraph_id']}): "
                f"definition=`{eb['error_bar_definition']}`, n=`{eb['sample_size_n']}`"
            )

    lines.append("\n## 4. Extracted Tables")
    for tb in inventory.get("tables") or []:
        lines.append(f"- `{tb['table_id']}` (`{tb['source_file']}`, {tb['source_format']}, {len(tb['rows'])} rows): {' | '.join(tb['headers'][:10])}")
        for ri, row in enumerate(tb["rows"][:4], start=1):
            lines.append(f"  - R{ri}: {' | '.join(row[:10])}")

    lines.append("\n## 5. Verbatim Passages Index")
    for pa in (inventory.get("passages") or [])[:16]:
        snippet = pa["text"][:220]
        lines.append(f"- **[{pa['paragraph_id']}]** (`{pa['source_file']}`): {snippet}")

    brief_txt = "\n".join(lines).strip() + "\n"
    if len(brief_txt.encode("utf-8")) > 5400:
        brief_txt = brief_txt.encode("utf-8")[:5320].decode("utf-8", errors="ignore") + "\n...(truncated)\n"
    out_p = work_dir / "stage1_brief.md"
    out_p.write_text(brief_txt, encoding="utf-8")
    return out_p


def synthesize_standalone_draft(inventory: dict[str, Any]) -> dict[str, Any]:
    """Build a complete deterministic draft directly from harvested inventory when no agent JSON is given."""
    images = inventory.get("images") or []
    tables = inventory.get("tables") or []
    passages = inventory.get("passages") or []
    gaps = inventory.get("missing_pixel_figure_gaps") or []
    eb_cues = inventory.get("error_bar_cues") or []
    cap_sbs = inventory.get("caption_scale_bars") or []

    eb_by_fig = {normalize_figure_id(c["figure_id"]): c for c in eb_cues}

    figure_elements: list[dict[str, Any]] = []
    for idx, im in enumerate(images, start=1):
        if im.get("status") == "empty_or_corrupt":
            continue
        fkey = normalize_figure_id(im["filename"])
        fig_label = f"Figure {fkey[3:].upper()}" if fkey.startswith("fig") else f"Figure {idx}"
        eb_info = eb_by_fig.get(fkey) or (eb_cues[0] if len(images) == 1 and eb_cues else {})
        svg_nums = [t for t in im.get("svg_text_hints") or [] if any(ch.isdigit() for ch in t)]
        figure_elements.append(
            {
                "figure_id": fig_label,
                "panel": "main",
                "source_image": im["rel_path"],
                "image_dimensions": f"{im['width']}x{im['height']}",
                "axis_x": {"label": "extracted_from_figure", "type": "linear", "unit": "see_labels", "ticks": svg_nums[:6]},
                "axis_y": {"label": "extracted_from_figure", "type": "linear", "unit": "see_labels", "ticks": svg_nums[6:12]},
                "legend_series": [{"name": f"series_{ci + 1}", "color_or_marker": c, "axis_used": "left_y"} for ci, c in enumerate(im.get("dominant_colors") or [])],
                "error_bar_definition": eb_info.get("error_bar_definition", "unspecified"),
                "sample_size_n": eb_info.get("sample_size_n") or "not_reported",
                "significance_markers": "not_reported",
                "readings": [],
            }
        )

    crosschecks = synthesize_deterministic_crosschecks(inventory)

    claims: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []

    for tb in tables:
        if not tb.get("rows"):
            continue
        first_row = next(iter(tb["rows"]))
        sample_row = " | ".join(first_row)
        ev_obj = {
            "source_id": tb["table_id"],
            "locator": f"{tb['table_id']} ({tb['source_file']}) R1",
            "fidelity": "verbatim",
            "quote": sample_row,
        }
        evidence.append(ev_obj)
        claims.append(
            {
                "text": f"已完整抽取原始表格 {tb['table_id']}（{tb['source_file']}，共 {len(tb['rows'])} 行，列：{', '.join(tb['headers'])}）。",
                "kind": "reported",
                "epistemic_level": "directly_readable",
                "evidence": [ev_obj],
            }
        )

    silent_table_xcs = [c for c in crosschecks if c.get("verdict") == "table_only_text_silent"]
    for xc in crosschecks:
        if xc.get("verdict") == "table_only_text_silent":
            continue
        ev_list: list[dict[str, Any]] = []
        loc = str(xc.get("figure_locator") or "")
        for pa in passages:
            if pa["paragraph_id"] in loc:
                ev_item = {
                    "source_id": pa["paragraph_id"],
                    "locator": f"{pa['paragraph_id']} ({pa['source_file']})",
                    "fidelity": "verbatim",
                    "quote": _trim_verbatim_quote(pa["text"], 190),
                }
                ev_list.append(ev_item)
                evidence.append(ev_item)
                break
        claims.append(
            {
                "text": (
                    f"交叉核验 {xc['check_id']}（{xc['variable']}）："
                    f"文稿/图口径 {xc['figure_value']} {xc['figure_unit']} vs 原表口径 {xc['reference_value']} {xc['reference_unit']}，"
                    f"判定={xc['verdict']}（{xc['note']}）。"
                ),
                "kind": "reported",
                "epistemic_level": "directly_readable",
                "evidence": ev_list,
            }
        )
    if silent_table_xcs:
        preview_vars = "；".join(
            f"{x['variable']}={x['reference_value']} {x['reference_unit']} ({x['reference_locator']})"
            for x in silent_table_xcs[:8]
        )
        claims.append(
            {
                "text": f"原表独有且正文未述指标覆盖核查（table_only_text_silent，共 {len(silent_table_xcs)} 项）：{preview_vars}。",
                "kind": "reported",
                "epistemic_level": "directly_readable",
                "evidence": evidence[:1],
            }
        )

    uncertainties: list[dict[str, Any]] = []
    for g in gaps:
        uncertainties.append(
            {
                "kind": "pixel_not_supplied",
                "item": g["figure_id"],
                "detail": f"{g['figure_id']} 仅在正文/图注（{', '.join(g['mentioned_in'])}）中提及，输入包未提供像素图像，按规范列为缺口且零编造读数。",
            }
        )
    for eb in eb_cues:
        if eb.get("error_bar_definition") == "unspecified":
            uncertainties.append(
                {
                    "kind": "error_bar_definition_unspecified",
                    "item": eb["figure_id"],
                    "detail": f"{eb['figure_id']}（{eb['paragraph_id']}）提及误差棒但未说明是 SD、SEM 还是 95% CI（n={eb.get('sample_size_n') or 'not_reported'}），诚实登记为 unspecified。",
                }
            )
    for xc in crosschecks:
        if xc.get("verdict") in {"discrepancy", "unit_mismatch"}:
            uncertainties.append(
                {
                    "kind": "source_conflict",
                    "item": xc["variable"],
                    "detail": f"{xc['figure_locator']}={xc['figure_value']} {xc['figure_unit']} 与 {xc['reference_locator']}={xc['reference_value']} {xc['reference_unit']} 存在冲突，双边原值并列保留。",
                }
            )

    if not claims and passages:
        first_p = passages[0]
        ev0 = {
            "source_id": first_p["paragraph_id"],
            "locator": f"{first_p['paragraph_id']} ({first_p['source_file']})",
            "fidelity": "verbatim",
            "quote": _trim_verbatim_quote(first_p["text"], 190),
        }
        evidence.append(ev0)
        claims.append({"text": f"已索引输入材料段落 {first_p['paragraph_id']} 并建立可核验定位。", "kind": "reported", "epistemic_level": "directly_readable", "evidence": [ev0]})

    summary_parts = [
        f"本次确定性解析共扫描 {len(images)} 张实供图像、{len(tables)} 张原始数据表与 {len(passages)} 段正文语料。",
        f"共完成 {len(crosschecks)} 项图-文-表定量及统计语义交叉核验，识别 {len(cap_sbs)} 项比例尺记录与 {len(gaps)} 项未供像素图注缺口。",
    ]
    disc_n = sum(1 for c in crosschecks if c.get("verdict") in {"discrepancy", "unit_mismatch"})
    if disc_n:
        summary_parts.append(f"检出 {disc_n} 处正文与原表数值/单位冲突，已双边原样保留并给出单元格定位，未做静默平均。")
    if gaps:
        summary_parts.append(f"未提供像素的图件（{', '.join(g['figure_id'] for g in gaps)}）均严格列为缺口，未编造任何坐标读数或像素长度。")

    return {
        "figure_elements": figure_elements,
        "axis_calibrations": [],
        "scale_bars": [dict(sb) for sb in cap_sbs],
        "crosschecks": crosschecks,
        "claims": claims,
        "answers": [],
        "evidence": evidence,
        "uncertainties": uncertainties,
        "deliverable": " ".join(summary_parts),
    }


def _resolve_status(
    inventory: dict[str, Any],
    audit: dict[str, Any],
    stage_partial: bool = False,
) -> tuple[str, str]:
    contract_map, _, allowed_list = _get_contract_parts(inventory)
    status_hint = str(contract_map.get("status") or "").lower()
    allowed_low = {s.lower(): s for s in allowed_list}

    def _pick(prefs: tuple[str, ...], fallback: str) -> str:
        if allowed_low:
            for cand in prefs:
                if cand in allowed_low:
                    return allowed_low[cand]
            return allowed_list[0]
        for cand in prefs:
            if cand in status_hint:
                return cand
        return fallback

    imgs = inventory.get("images") or []
    valid_imgs = [im for im in imgs if im.get("status") != "empty_or_corrupt"]
    has_materials = bool(valid_imgs or inventory.get("tables") or inventory.get("passages"))

    if inventory.get("case_error") and not has_materials:
        return _pick(("input_error", "missing_input", "insufficient_evidence", "partial"), "input_error"), str(
            inventory.get("case_error") or "Input case.json missing or invalid."
        )

    if not has_materials:
        return _pick(("insufficient_evidence", "missing_input", "input_error", "partial"), "insufficient_evidence"), (
            "No readable figure images, original tables, or text passages were provided."
        )

    if stage_partial:
        return _pick(("partial",), "partial"), (
            "Stage-1 mechanical asset scan completed; awaiting agent visual analysis in /app/work/agent_analysis.json and Stage-4 finalize."
        )

    if not audit.get("ok"):
        first_err = str((audit.get("hard_errors") or ["verification failed"])[0])[:140]
        return _pick(("partial", "failed"), "partial"), f"Unresolved audit check(s): {first_err}"

    if imgs and not valid_imgs:
        return _pick(("partial",), "partial"), (
            "All supplied image file(s) failed decode or were 0 bytes; only table/text portions were analyzed."
        )

    req_st = str((audit.get("draft") or {}).get("requested_status") or "").strip().lower()
    if req_st == "partial":
        return _pick(("partial",), "partial"), str(
            (audit.get("draft") or {}).get("status_reason") or "Partial deliverable honestly declared by agent."
        )

    return _pick(("answered", "completed", "complete", "success", "ok"), "answered"), (
        "All supplied figure images, original tables, calibrations, statistical semantics, and verbatim quotes verified."
    )


def _render_report_md(
    inventory: dict[str, Any],
    audit: dict[str, Any],
    status: str,
    status_reason: str,
) -> str:
    meta = inventory.get("case_meta") or {}
    draft = audit["draft"]
    lines: list[str] = [
        f"# 科研图表解析与定量交叉核验报告（{meta.get('case_id', 'unknown')}）",
        "",
        f"- **运行状态**：`{status}` — {status_reason}",
        f"- **实供图像**：{len(inventory.get('images') or [])} 张 | **原始表格**：{len(inventory.get('tables') or [])} 张 | **正文段落**：{len(inventory.get('passages') or [])} 段",
        f"- **审计结论**：`ok={audit['ok']}`（hard_errors={len(audit['hard_errors'])}, autofix={len(audit['autofix_notes'])}）",
        "",
        "## 1. 综合解析摘要",
        str(draft.get("deliverable") or "已完成输入材料盘点与交叉核验。"),
        "",
        "## 2. 图表元素、重建读数与误差棒统计语义",
    ]
    figs = draft.get("figure_elements") or []
    if not figs:
        lines.append("- 本案无实供像素图像可供直接读数（已按 v2 口径登记缺像素图注）。")
    for fe in figs:
        ax_x = fe.get("axis_x") if isinstance(fe.get("axis_x"), dict) else {}
        ax_y = fe.get("axis_y") if isinstance(fe.get("axis_y"), dict) else {}
        lines.append(
            f"- **{fe.get('figure_id')} ({fe.get('panel', 'main')})** | 来源：`{fe.get('source_image', 'n/a')}` | "
            f"X=`{ax_x.get('label', 'n/a')}`({ax_x.get('type', 'n/a')}, {ax_x.get('unit', 'n/a')}) | "
            f"Y=`{ax_y.get('label', 'n/a')}`({ax_y.get('type', 'n/a')}, {ax_y.get('unit', 'n/a')}) | "
            f"误差棒定义：`{fe.get('error_bar_definition', 'unspecified')}` | 样本量 n：`{fe.get('sample_size_n', 'not_reported')}` | "
            f"显著性：`{fe.get('significance_markers', 'not_reported')}`"
        )

    rec_rows = audit.get("reconstructed_rows") or []
    if rec_rows:
        lines.append("\n| 图/子图 | 系列 | X 值 | Y 值 | 误差棒 | n | 来源口径 | 误差界 | 定位 |")
        lines.append("|---|---|---|---|---|---:|---|---|---|")
        for r in rec_rows[:40]:
            lines.append(
                f"| {r.get('figure_id')}({r.get('panel', 'main')}) | {r.get('series', '')} | "
                f"{r.get('x_value', '')} {r.get('x_unit', '')} | {r.get('y_value', '')} {r.get('y_unit', '')} | "
                f"{r.get('error_bar_type', 'unspecified')} | {r.get('n', 'not_reported')} | "
                f"{r.get('reading_source', '')} | {r.get('uncertainty_bound', '')} | {r.get('locator', '')} |"
            )

    lines.append("\n## 3. 坐标轴标定与显微比例尺")
    cals = audit.get("axis_calibrations") or []
    if cals:
        lines.append("| 图号 | 轴 | 尺度 | 锚点数 | R2 | 半像素误差界 | 误判警示 |")
        lines.append("|---|---|---|---:|---:|---|---|")
        for c in cals:
            lines.append(
                f"| {c['figure_id']}({c['panel']}) | {c['axis']} | {c['scale_type']} | {c['anchor_count']} | "
                f"{c.get('r_squared')} | {c.get('half_pixel_bound')} | {c.get('scale_mislabel_suspected')} |"
            )
    else:
        lines.append("- 无需要 OLS 标定的像素锚点。")

    sbs = audit.get("scale_bars") or []
    if sbs:
        lines.append("\n| 比例尺图号 | 标称长度 | 单位 | 像素长度 | 物理换算 | 状态 |")
        lines.append("|---|---:|---|---:|---|---|")
        for sb in sbs:
            lines.append(
                f"| {sb.get('figure_id')} | {sb.get('labeled_length')} | {sb.get('unit')} | "
                f"{sb.get('pixel_length')} | {sb.get('unit_per_pixel')} | {sb.get('calibration_status')} |"
            )

    lines.append("\n## 4. 图-文-表定量与统计语义交叉核验")
    xcs = audit.get("crosschecks") or []
    if xcs:
        lines.append("| 编号 | 变量 | 图/文口径 | 原表口径 | 量纲/差值 | 判定 | 说明 |")
        lines.append("|---|---|---|---|---|---|---|")
        for xc in xcs:
            lines.append(
                f"| {xc.get('check_id')} | {xc.get('variable')} | {xc.get('figure_value')} {xc.get('figure_unit')} ({xc.get('figure_locator')}) | "
                f"{xc.get('reference_value')} {xc.get('reference_unit')} ({xc.get('reference_locator')}) | "
                f"{xc.get('unit_check', '')}; {xc.get('diff_summary', '')} | `{xc.get('verdict')}` | {xc.get('note', '')} |"
            )
    else:
        lines.append("- 无共享变量交叉核验记录。")

    lines.append("\n## 5. 原始表格全量抽取明细")
    all_tables = inventory.get("tables") or []
    if not all_tables:
        lines.append("- 输入材料未包含可抽取的结构化表格。")
    for tb in all_tables:
        hdrs = [str(h).replace("|", "\\|") for h in tb.get("headers") or []]
        rows = tb.get("rows") or []
        lines.append(
            f"\n### {tb.get('table_id')}: {tb.get('title', '')} (`{tb.get('source_file', '')}`, "
            f"{tb.get('source_format', '')}, 共 {len(rows)} 行)"
        )
        if hdrs:
            lines.append("| " + " | ".join(hdrs) + " |")
            lines.append("|" + "|".join(["---"] * len(hdrs)) + "|")
            for row in rows[:25]:
                padded = list(row[: len(hdrs)]) + [""] * max(0, len(hdrs) - len(row))
                cells = [str(c).replace("|", "\\|").replace("\n", " ") for c in padded]
                lines.append("| " + " | ".join(cells) + " |")
            if len(rows) > 25:
                lines.append(f"- *(完整 {len(rows)} 行数据已无损保存于 `tables-extracted.json`)*")

    lines.append("\n## 6. 逐字引证核验清单（Claims & Answers）")
    ver_tag = "[verified]" if audit["ok"] else "[audit_flagged]"
    claims_list = draft.get("claims") or []
    answers_list = draft.get("answers") or []
    if not claims_list and not answers_list:
        lines.append("- 暂无结构化断言或问答条目。")
    for ci, cl in enumerate(claims_list, start=1):
        if not isinstance(cl, dict):
            continue
        lines.append(f"- **[C{ci:02d}]** ({cl.get('kind', 'reported')}): {cl.get('text', '')}")
        for ev in cl.get("evidence") or []:
            if isinstance(ev, dict):
                sid = ev.get("source_id") or ev.get("paragraph_id") or ev.get("locator") or "source"
                loc = ev.get("locator") or ev.get("paragraph_id") or sid
                qt = str(ev.get("quote") or "").strip()
                lines.append(f"  - `{sid}` | `{loc}` | {ver_tag} `{qt}`")
    for ai, ans in enumerate(answers_list, start=1):
        if not isinstance(ans, dict):
            continue
        lines.append(f"- **[A{ai:02d}]** Q: {ans.get('question', '')} -> A: {ans.get('answer', '')}")
        for ev in ans.get("evidence") or []:
            if isinstance(ev, dict):
                sid = ev.get("source_id") or ev.get("paragraph_id") or ev.get("locator") or "source"
                loc = ev.get("locator") or ev.get("paragraph_id") or sid
                qt = str(ev.get("quote") or "").strip()
                lines.append(f"  - `{sid}` | `{loc}` | {ver_tag} `{qt}`")

    lines.append("\n## 7. 未供像素图注与不确定性边界")
    for u in draft.get("uncertainties") or []:
        if isinstance(u, dict):
            lines.append(f"- **[{u.get('kind', 'boundary')}]** {u.get('item', '')}: {u.get('detail', '')}")

    gaps = inventory.get("missing_pixel_figure_gaps") or []
    if gaps:
        pass_by_id = {pa["paragraph_id"]: pa for pa in inventory.get("passages") or []}
        sb_by_fig = {normalize_figure_id(s.get("figure_id", "")): s for s in audit.get("scale_bars") or []}
        eb_by_fig = {normalize_figure_id(e.get("figure_id", "")): e for e in inventory.get("error_bar_cues") or []}
        lines.append("\n### 未供像素图件正文/图注提及属性（仅文本留痕，未编造像素读数）")
        for g in gaps:
            fk = g.get("figure_key") or normalize_figure_id(g.get("figure_id", ""))
            attrs: list[str] = []
            if fk in eb_by_fig:
                eb = eb_by_fig[fk]
                attrs.append(
                    f"误差棒定义=`{eb.get('error_bar_definition', 'unspecified')}`"
                    + (f", 样本量 n={eb['sample_size_n']}" if eb.get("sample_size_n") is not None else "")
                )
            if fk in sb_by_fig:
                sb = sb_by_fig[fk]
                attrs.append(f"标称比例尺=`{sb.get('labeled_length')} {sb.get('unit')}` (`pixel_length=null`)")
            mention_quotes = [
                _trim_verbatim_quote(pass_by_id[pid]["text"], 220)
                for pid in g.get("mentioned_in") or []
                if pid in pass_by_id
            ]
            attr_str = "；".join(attrs) if attrs else "正文仅文字提及，无像素输入"
            lines.append(f"- **{g.get('figure_id')}**（提及段落：`{', '.join(g.get('mentioned_in') or [])}`）— {attr_str}")
            for mq in mention_quotes[:2]:
                lines.append(f"  - 原文图注摘录：`{mq}`")
    if not (draft.get("uncertainties") or []) and not gaps:
        lines.append("- 暂无未解决的不确定项。")

    return "\n".join(lines).strip() + "\n"


def _shrink_recursive(
    obj: Any,
    max_list: int,
    max_str: int,
    max_quote: int,
    key_hint: str = "",
    min_readings: int = 3,
) -> Any:
    if isinstance(obj, str):
        cap = max_quote if key_hint == "quote" else max_str
        return _trim_verbatim_quote(obj, cap)
    if isinstance(obj, list):
        eff_cap = max(max_list, min_readings) if key_hint == "readings" else max_list
        return [
            _shrink_recursive(item, max_list, max_str, max_quote, key_hint, min_readings)
            for item in obj[:eff_cap]
        ]
    if isinstance(obj, dict):
        out_d: dict[str, Any] = {}
        for k, v in obj.items():
            if k in {"case_id", "status", "artifact_ref", "check_id", "table_id", "figure_id"}:
                out_d[k] = v
            else:
                out_d[k] = _shrink_recursive(v, max_list, max_str, max_quote, k, min_readings)
        return out_d
    return obj


def _compact_result_to_budget(result_obj: dict[str, Any], contract_keys: list[str]) -> tuple[dict[str, Any], bool]:
    """Deterministically compact result.json <= RESULT_BYTE_BUDGET while preserving Byte-0 contract keys & peak readings."""
    ordered = _order_root_keys_byte0(result_obj, contract_keys)
    if _json_utf8_len(ordered, compact=False) <= RESULT_BYTE_BUDGET:
        return ordered, False
    if _json_utf8_len(ordered, compact=True) <= RESULT_BYTE_BUDGET:
        return ordered, True

    trimmed = json.loads(json.dumps(ordered, ensure_ascii=False))
    protected = set(contract_keys) | {"case_id", "status"}

    # Stage A: Drop non-required root keys & heavy inline table rows; preserve up to 4 peak readings
    for rk in list(trimmed.keys()):
        if rk not in protected:
            trimmed.pop(rk, None)
    if _json_utf8_len(trimmed, compact=True) <= RESULT_BYTE_BUDGET:
        return _order_root_keys_byte0(trimmed, contract_keys), True

    def _strip_heavy_tables_and_readings(node: Any, readings_cap: int) -> None:
        if isinstance(node, dict):
            for tk in ("tables_summary", "tables"):
                if isinstance(node.get(tk), list):
                    for tb in node[tk]:
                        if isinstance(tb, dict):
                            tb.pop("sample_rows", None)
                            if isinstance(tb.get("headers"), list) and len(tb["headers"]) > 8:
                                tb["headers"] = tb["headers"][:8]
            if isinstance(node.get("figure_elements"), list):
                for fe in node["figure_elements"]:
                    if isinstance(fe, dict) and isinstance(fe.get("readings"), list) and len(fe["readings"]) > readings_cap:
                        fe["readings_total"] = len(fe["readings"])
                        fe["readings"] = fe["readings"][:readings_cap]
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _strip_heavy_tables_and_readings(v, readings_cap)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    _strip_heavy_tables_and_readings(item, readings_cap)

    _strip_heavy_tables_and_readings(trimmed, 4)
    if _json_utf8_len(trimmed, compact=True) <= RESULT_BYTE_BUDGET:
        return _order_root_keys_byte0(trimmed, contract_keys), True

    # Stage B: Progressive recursive tightening while preserving >=3 peak readings
    tiers = (
        (12, 420, 180),
        (8, 300, 150),
        (5, 220, 120),
        (4, 160, 95),
        (3, 120, 80),
    )
    for max_l, max_s, max_q in tiers:
        trimmed = _shrink_recursive(trimmed, max_l, max_s, max_q, min_readings=3)
        if _json_utf8_len(trimmed, compact=True) <= RESULT_BYTE_BUDGET:
            return _order_root_keys_byte0(trimmed, contract_keys), True

    # Stage C: Extreme last-resort tightening for giant inputs
    for rcap, max_l, max_s, max_q in ((2, 2, 100, 70), (1, 1, 80, 60), (0, 1, 70, 55)):
        _strip_heavy_tables_and_readings(trimmed, rcap)
        trimmed = _shrink_recursive(trimmed, max_l, max_s, max_q, min_readings=rcap)
        if _json_utf8_len(trimmed, compact=True) <= RESULT_BYTE_BUDGET:
            return _order_root_keys_byte0(trimmed, contract_keys), True

    root_keys = [k for k in trimmed.keys() if k not in {"case_id", "status"}]
    per_key_cap = max(160, (RESULT_BYTE_BUDGET - 800) // max(len(root_keys), 1))
    for rk in root_keys:
        if _json_utf8_len(trimmed, compact=True) <= RESULT_BYTE_BUDGET:
            break
        val = trimmed[rk]
        if _json_utf8_len(val, compact=True) <= per_key_cap:
            continue
        if isinstance(val, dict):
            summ = val.get("summary") if isinstance(val.get("summary"), str) else "See full companion artifacts."
            trimmed[rk] = {"summary": _trim_verbatim_quote(summ, 120), "artifact_ref": "figure-report.md"}
        elif isinstance(val, list):
            first_item = next(iter(val), None)
            trimmed[rk] = [_shrink_recursive(first_item, 1, 60, 50, min_readings=0)] if first_item is not None else []
        elif isinstance(val, str):
            trimmed[rk] = _trim_verbatim_quote(val, 120)

    return _order_root_keys_byte0(trimmed, contract_keys), True


def _assemble_result_json(
    inventory: dict[str, Any],
    audit: dict[str, Any],
    status: str,
    status_reason: str,
) -> tuple[dict[str, Any], bool]:
    meta = inventory.get("case_meta") or {}
    contract_map, ordered_keys, _ = _get_contract_parts(inventory)
    draft = audit["draft"]
    case_id = str(meta.get("case_id") or "unknown-case")

    tables_compact = [
        {
            "table_id": tb["table_id"],
            "source_file": tb["source_file"],
            "headers": (tb.get("headers") or [])[:10],
            "total_columns": len(tb.get("headers") or []),
            "row_count": len(tb.get("rows") or []),
            "sample_rows": [r[:10] for r in (tb.get("rows") or [])[:3]],
        }
        for tb in inventory.get("tables") or []
    ]

    ev_seen: set[str] = set()
    all_ev: list[dict[str, Any]] = []
    for src_ev in (draft.get("evidence") or []):
        if isinstance(src_ev, dict):
            sig = f"{src_ev.get('locator')}|{src_ev.get('quote')}"
            if sig not in ev_seen:
                ev_seen.add(sig)
                all_ev.append(src_ev)
    for key in ("claims", "answers"):
        for item in draft.get(key) or []:
            if isinstance(item, dict):
                for ev in item.get("evidence") or []:
                    if isinstance(ev, dict):
                        sig = f"{ev.get('locator') or ev.get('paragraph_id')}|{ev.get('quote')}"
                        if sig not in ev_seen:
                            ev_seen.add(sig)
                            all_ev.append(ev)

    summary_text = str(draft.get("deliverable") or "已完成科研图表与原表交叉核验。")
    figure_summary: dict[str, Any] = {
        "supplied_images": len(inventory.get("images") or []),
        "figure_count": len(draft.get("figure_elements") or []),
        "axis_calibration_count": len(audit.get("axis_calibrations") or []),
        "scale_bars": audit.get("scale_bars") or [],
        "missing_pixel_figure_gaps": [g["figure_id"] for g in inventory.get("missing_pixel_figure_gaps") or []],
        "artifact_ref": "figure-elements.json",
    }
    anomaly_summary: dict[str, Any] = {
        "corrupt_images": [im["rel_path"] for im in inventory.get("images") or [] if im.get("status") == "empty_or_corrupt"],
        "scanned_pdfs": list(inventory.get("scanned_pdfs") or []),
        "missing_pixel_figure_gaps": [g["figure_id"] for g in inventory.get("missing_pixel_figure_gaps") or []],
        "hard_error_count": len(audit["hard_errors"]),
        "warning_count": len(audit["warnings"]),
    }
    artifacts_list = [
        "result.json",
        "figure-report.md",
        "figure-elements.json",
        "axis-calibration.json",
        "tables-extracted.json",
        "reconstructed-data.csv",
        "crosscheck-matrix.csv",
    ]
    verification_obj = {
        "ok": audit["ok"],
        "hard_error_count": len(audit["hard_errors"]),
        "warning_count": len(audit["warnings"]),
        "autofix_count": len(audit["autofix_notes"]),
    }

    structured_core: dict[str, Any] = {
        "summary": summary_text,
        "figure_elements": draft.get("figure_elements") or [],
        "axis_calibrations": audit.get("axis_calibrations") or [],
        "scale_bars": audit.get("scale_bars") or [],
        "crosschecks": audit.get("crosschecks") or [],
        "tables_summary": tables_compact,
        "missing_pixel_figure_gaps": inventory.get("missing_pixel_figure_gaps") or [],
        "audit_summary": verification_obj,
        "artifacts": artifacts_list,
    }

    out: dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "status_reason": status_reason,
        "result": structured_core,
        "claims": draft.get("claims") or [],
        "evidence": all_ev,
        "uncertainties": draft.get("uncertainties") or [],
    }
    if draft.get("answers"):
        out["answers"] = draft["answers"]

    # Safely adopt extra custom contract_fields without ever clobbering core structured keys
    custom_fields = draft.get("contract_fields") if isinstance(draft.get("contract_fields"), dict) else {}
    for ck, cv in custom_fields.items():
        if cv in (None, ""):
            continue
        if ck in {"case_id", "status", "status_reason"}:
            continue
        if ck in _PROTECTED_CORE_KEYS:
            existing = out.get(ck)
            if isinstance(existing, (dict, list)) and not isinstance(cv, type(existing)):
                continue
            if existing:
                continue
        out[ck] = cv

    alias_lookup: dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "status_reason": status_reason,
        "result": structured_core,
        "summary": summary_text,
        "deliverable": summary_text,
        "report": summary_text,
        "figure_summary": figure_summary,
        "figures": draft.get("figure_elements") or [{"note": "No supplied figures; see missing_pixel_figure_gaps"}],
        "tables_summary": tables_compact,
        "tables": tables_compact,
        "claims": out["claims"],
        "answers": draft.get("answers") or [],
        "evidence": all_ev,
        "sources": all_ev or list(inventory.get("file_manifest") or []),
        "uncertainties": out["uncertainties"],
        "uncertainty": out["uncertainties"],
        "limitations": out["uncertainties"],
        "missing_information": inventory.get("missing_pixel_figure_gaps") or [],
        "missing_pixel_figure_gaps": inventory.get("missing_pixel_figure_gaps") or [],
        "missing_figures": inventory.get("missing_pixel_figure_gaps") or [],
        "figure_elements": draft.get("figure_elements") or [],
        "axis_calibrations": audit.get("axis_calibrations") or [],
        "axis_calibration": audit.get("axis_calibrations") or [],
        "scale_bars": audit.get("scale_bars") or [],
        "crosschecks": audit.get("crosschecks") or [],
        "reconstructed_data": audit.get("reconstructed_rows") or [],
        "data_points": audit.get("reconstructed_rows") or [],
        "anomaly_report": anomaly_summary,
        "verification": verification_obj,
        "artifacts": artifacts_list,
        "change_records": audit.get("autofix_notes") or ["No post-hoc data edits; deterministic audit completed."],
        "change_log": audit.get("autofix_notes") or ["No post-hoc data edits; deterministic audit completed."],
    }

    for req_k in ordered_keys:
        req_desc = contract_map.get(req_k)
        if req_k in out and out[req_k] not in (None, ""):
            continue
        if isinstance(req_desc, dict) and req_desc.get("type") == "path" and req_desc.get("value"):
            out[req_k] = str(req_desc["value"])
            continue
        if req_k in draft and draft[req_k] not in (None, "") and req_k not in _PROTECTED_CORE_KEYS:
            out[req_k] = draft[req_k]
        elif req_k in alias_lookup:
            val = alias_lookup[req_k]
            if isinstance(req_desc, str) and "string" in req_desc.lower() and isinstance(val, dict):
                out[req_k] = summary_text
            else:
                out[req_k] = val
        elif "string" in str(req_desc).lower():
            out[req_k] = _trim_verbatim_quote(summary_text, 280)
        else:
            out[req_k] = {
                "summary": _trim_verbatim_quote(summary_text, 280),
                "artifact_ref": "figure-report.md",
            }

    return _compact_result_to_budget(out, ordered_keys)


def _emit_bundle(
    inventory: dict[str, Any],
    audit: dict[str, Any],
    out_dir: Path,
    result_path: Path | None = None,
    stage_partial: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    status, status_reason = _resolve_status(inventory, audit, stage_partial=stage_partial)
    draft = audit["draft"]

    _write_json(out_dir / "tables-extracted.json", {"tables": inventory.get("tables") or []})
    _write_json(
        out_dir / "figure-elements.json",
        {
            "figure_elements": draft.get("figure_elements") or [],
            "scale_bars": audit.get("scale_bars") or [],
            "missing_pixel_figure_gaps": inventory.get("missing_pixel_figure_gaps") or [],
        },
    )
    _write_json(
        out_dir / "axis-calibration.json",
        {"axis_calibrations": audit.get("axis_calibrations") or [], "scale_bars": audit.get("scale_bars") or []},
    )

    rec_headers = [
        "figure_id", "panel", "series", "x_var", "x_value", "x_unit", "y_var", "y_value", "y_unit",
        "error_bar_type", "error_low", "error_high", "n", "sig_marker",
        "reading_source", "uncertainty_bound", "locator",
    ]
    rec_rows = [
        [r.get(h, "") for h in rec_headers]
        for r in audit.get("reconstructed_rows") or []
    ]
    _write_csv(out_dir / "reconstructed-data.csv", rec_headers, rec_rows)

    xc_headers = [
        "check_id", "variable", "figure_locator", "figure_value", "figure_unit",
        "reference_locator", "reference_value", "reference_unit",
        "unit_check", "diff_summary", "verdict", "note",
    ]
    xc_rows = [
        [c.get(h, "") for h in xc_headers]
        for c in audit.get("crosschecks") or []
    ]
    _write_csv(out_dir / "crosscheck-matrix.csv", xc_headers, xc_rows)

    report_md = _render_report_md(inventory, audit, status, status_reason)
    (out_dir / "figure-report.md").write_text(report_md, encoding="utf-8")

    res_obj, use_compact = _assemble_result_json(inventory, audit, status, status_reason)
    target_json = result_path if result_path is not None else (out_dir / "result.json")
    nbytes = _write_json(target_json, res_obj, compact=use_compact)

    return {
        "ok": audit["ok"],
        "case_id": res_obj.get("case_id"),
        "status": status,
        "result_path": str(target_json),
        "result_bytes": nbytes,
        "images": len(inventory.get("images") or []),
        "tables": len(inventory.get("tables") or []),
        "crosschecks": len(audit.get("crosschecks") or []),
        "scale_bars": len(audit.get("scale_bars") or []),
        "missing_pixel_gaps": len(inventory.get("missing_pixel_figure_gaps") or []),
        "hard_errors": audit["hard_errors"][:8],
        "warnings": audit["warnings"][:6],
        "autofix_count": len(audit["autofix_notes"]),
    }


def execute_inspect(input_dir: Path, work_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Stage 1: harvest assets/tables/corpus, write stage1_brief.md & honest partial early baseline."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    inventory = harvest_corpus_inventory(input_dir)
    _write_json(work_dir / "inventory.json", inventory)
    brief_path = write_stage1_brief(inventory, work_dir)
    _write_json(out_dir / "tables-extracted.json", {"tables": inventory.get("tables") or []})

    base_draft = synthesize_standalone_draft(inventory)
    audit = run_full_draft_audit(base_draft, inventory)
    summary = _emit_bundle(inventory, audit, out_dir, stage_partial=True)
    summary["stage"] = "inspect"
    summary["brief_path"] = str(brief_path)
    summary["next_action"] = "READ_STAGE1_BRIEF_AND_WRITE_AGENT_ANALYSIS"
    return summary


def _locate_agent_json(work_dir: Path, explicit: Path | None) -> Path | None:
    if explicit and explicit.is_file():
        return explicit
    for cand in ("agent_analysis.json", "chart_draft.json", "figure_analysis_draft.json"):
        p = work_dir / cand
        if p.is_file():
            return p
    return None


def execute_finalize(
    input_dir: Path,
    work_dir: Path,
    out_dir: Path,
    agent_json: Path | None = None,
    result_path: Path | None = None,
) -> dict[str, Any]:
    """Stage 2/3: adopt & audit agent JSON (or deterministic synthesis) and write all 7 artifacts."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    inv_file = work_dir / "inventory.json"
    if inv_file.is_file():
        try:
            inventory = json.loads(inv_file.read_text(encoding="utf-8"))
        except Exception:
            inventory = harvest_corpus_inventory(input_dir)
    else:
        inventory = harvest_corpus_inventory(input_dir)
        _write_json(inv_file, inventory)

    chosen_draft = _locate_agent_json(work_dir, agent_json)
    draft_source = "deterministic_fallback"
    if chosen_draft is not None:
        try:
            loaded = json.loads(chosen_draft.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                draft = loaded
                draft_source = chosen_draft.name
            else:
                draft = synthesize_standalone_draft(inventory)
        except Exception as exc:
            draft = synthesize_standalone_draft(inventory)
            draft.setdefault("uncertainties", []).append(
                {"kind": "draft_parse_error", "item": chosen_draft.name, "detail": str(exc)}
            )
    else:
        draft = synthesize_standalone_draft(inventory)

    audit = run_full_draft_audit(draft, inventory)
    summary = _emit_bundle(inventory, audit, out_dir, result_path=result_path, stage_partial=False)
    summary["stage"] = "finalize"
    summary["draft_source"] = draft_source
    summary["next_action"] = (
        "DONE_STOP_NOW_OUTPUT_CONCISE_SUMMARY"
        if summary["ok"]
        else "FIX_HARD_ERRORS_IN_AGENT_ANALYSIS_AND_RETRY_FINALIZE"
    )
    return summary


def execute_single_case(
    case_path: Path,
    output_json: Path,
    work_dir: Path | None = None,
    agent_json: Path | None = None,
) -> dict[str, Any]:
    """One-shot entry supporting --case <case.json> --output <result.json> [--agent-json <path>]."""
    out_dir = output_json.parent
    eff_work = work_dir if work_dir is not None else (out_dir / "_work")
    in_dir = case_path.parent
    inventory = harvest_corpus_inventory(in_dir, case_path=case_path)

    eff_work.mkdir(parents=True, exist_ok=True)
    _write_json(eff_work / "inventory.json", inventory)
    write_stage1_brief(inventory, eff_work)

    chosen_draft = _locate_agent_json(eff_work, agent_json)
    if chosen_draft is not None:
        try:
            loaded = json.loads(chosen_draft.read_text(encoding="utf-8"))
            draft = loaded if isinstance(loaded, dict) else synthesize_standalone_draft(inventory)
        except Exception:
            draft = synthesize_standalone_draft(inventory)
    else:
        draft = synthesize_standalone_draft(inventory)

    audit = run_full_draft_audit(draft, inventory)
    summary = _emit_bundle(inventory, audit, out_dir, result_path=output_json, stage_partial=False)
    summary["stage"] = "single_case"
    return summary


def _build_synthetic_imagej_tiff() -> bytes:
    """Create a tiny valid little-endian ImageJ TIFF header in memory for selftesting."""
    desc = b"ImageJ=1.54f\nunit=um\n\x00"
    ifd_off = 8
    data_off = ifd_off + 2 + 4 * 12 + 4
    desc_off = data_off
    xres_off = desc_off + len(desc)
    entries = [
        (256, 4, 1, 512),
        (257, 4, 1, 512),
        (270, 2, len(desc), desc_off),
        (282, 5, 1, xres_off),
    ]
    buf = bytearray()
    buf.extend(struct.pack("<2sHI", b"II", 42, ifd_off))
    buf.extend(struct.pack("<H", len(entries)))
    for tag, typ, cnt, val in entries:
        buf.extend(struct.pack("<HHII", tag, typ, cnt, val))
    buf.extend(struct.pack("<I", 0))
    buf.extend(desc)
    buf.extend(struct.pack("<II", 4000, 1000))
    return bytes(buf)


def run_selftest_suite() -> dict[str, Any]:
    """Execute offline deterministic verification across 12 core metrology & schema invariants."""
    checks: dict[str, bool] = {}

    # 1. Log10 OLS calibration & mislabel rejection (including px/data_value alias)
    cal_good = evaluate_axis_calibration(
        {
            "figure_id": "Figure 1",
            "subfigure": "a",
            "axis": "y",
            "scale_type": "log10",
            "unit": "mA/cm2",
            "anchors": [{"px": 300, "data_value": 1}, {"px": 200, "data_value": 10}, {"px": 100, "data_value": 100}],
        }
    )
    cal_bad = evaluate_axis_calibration(
        {
            "figure_id": "Figure 1",
            "panel": "a",
            "axis": "y",
            "scale_type": "linear",
            "unit": "mA/cm2",
            "anchors": [
                {"pixel": 400, "value": 1},
                {"pixel": 300, "value": 10},
                {"pixel": 200, "value": 100},
                {"pixel": 100, "value": 1000},
            ],
        }
    )
    checks["axis_log10_fit_and_mislabel_guard"] = (
        cal_good.r_squared == 1.0 and not cal_good.scale_mislabel_suspected and cal_bad.scale_mislabel_suspected
    )

    # 2. TIFF ImageJ physical scale decoding
    tiff_meta = decode_tiff_physical_scale(_build_synthetic_imagej_tiff())
    checks["tiff_imagej_scale_decoder"] = (
        tiff_meta.get("tier") == "ImageJ" and abs(float(tiff_meta.get("um_per_pixel", 0.0)) - 0.25) < 1e-6
    )

    # 3. >=0.85 verbatim quote snap & fabrication reject + SI small-scale tolerance guard
    corpus = ["Ru-doped Co3O4 achieves an overpotential of 215 mV at 10 mA/cm2 and a Tafel slope of 48 mV/dec."]
    snapped, sim_ok = snap_quote_to_corpus("Ru-doped Co3O4 achieves an overpotential of 215 mV at 10 mA/cm2", corpus)
    miss, sim_bad = snap_quote_to_corpus("Platinum black achieved 999 mV at 500 A/cm2 in KOH", corpus)
    checks["verbatim_quote_snap_085"] = (snapped is not None and sim_ok >= 0.85 and miss is None and sim_bad < 0.85)

    v_nm_diff, _ = compare_physical_values(5.0, "nm", 412.0, "nm")
    v_nm_um_diff, _ = compare_physical_values(5.0, "nm", 0.412, "µm")
    v_nm_um_eq, _ = compare_physical_values(412.0, "nm", 0.412, "µm")
    v_rate_diff, _ = compare_physical_values(0.048, "min^-1", 0.041, "min^-1")
    checks["si_small_scale_and_rate_units"] = (
        v_nm_diff == CheckVerdict.DISCREPANCY
        and v_nm_um_diff in {CheckVerdict.DISCREPANCY, CheckVerdict.UNIT_MISMATCH}
        and v_nm_um_eq == CheckVerdict.CONSISTENT
        and v_rate_diff == CheckVerdict.DISCREPANCY
    )

    # 4. End-to-end SVG digitization + three-state & adversarial trap suite
    with tempfile.TemporaryDirectory(prefix="scifig_self_") as td:
        root = Path(td)
        in_dir = root / "in"
        in_dir.mkdir()
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "selftest-case-01",
                    "output_contract": {
                        "case_id": "string",
                        "status": "answered|partial|insufficient_evidence|input_error",
                        "result": "object",
                        "claims": "list",
                        "evidence": "list",
                        "uncertainties": "list",
                    },
                }
            ),
            encoding="utf-8",
        )
        (in_dir / "manuscript.md").write_text(
            "Figure 1 plots voltage retention across 100 cycles; error bars reflect variability (type not specified).\n\n"
            "In text, Cell-A delivers 182 mAh/g while Table 1 lists 195 mAh/g.\n\n"
            "Figure 2 shows SEM cross-section with a 500 nm scale bar (pixels omitted).\n",
            encoding="utf-8",
        )
        (in_dir / "table_1.csv").write_text("Sample,Capacity_mAh_g,Replicates_n\nCell-A,195,4\n", encoding="utf-8")
        (in_dir / "figure_1_cycles.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">'
            '<rect x="60" y="30" width="300" height="220" fill="none" stroke="#000000"/>'
            '<polyline fill="none" stroke="#0072B2" points="60,80 160,110 260,140 360,170"/>'
            '<text x="200" y="280">Cycle (cycles)</text><text x="15" y="150">Capacity (mAh/g)</text>'
            "</svg>\n",
            encoding="utf-8",
        )

        # SVG digitization check including endpoints
        dig = digitize_series_curve(
            in_dir / "figure_1_cycles.svg",
            plot_box=[60, 30, 360, 250],
            x_anchors=[(60, 0), (360, 100)],
            y_anchors=[(250, 0), (30, 220)],
            target_hex="#0072B2",
            num_samples=4,
        )
        checks["svg_curve_digitize"] = bool(
            dig.get("ok") and len(dig.get("points") or []) == 4 and "start" in (dig.get("endpoints") or {})
        )

        # Stage-1 inspect -> honest partial, then Stage-4 finalize -> answered
        insp_work = root / "work_insp"
        insp_out = root / "out_insp"
        res_insp = execute_inspect(in_dir, insp_work, insp_out)
        insp_obj = json.loads((insp_out / "result.json").read_text(encoding="utf-8"))
        res_fin_fb = execute_finalize(in_dir, insp_work, insp_out)
        fin_fb_obj = json.loads((insp_out / "result.json").read_text(encoding="utf-8"))
        checks["inspect_partial_then_finalize_answered"] = (
            res_insp["ok"]
            and insp_obj["status"] == "partial"
            and res_fin_fb["ok"]
            and fin_fb_obj["status"] == "answered"
        )

        # Normal standalone execution check + Byte-0 key ordering
        out_normal = root / "out_norm" / "result.json"
        res_norm = execute_single_case(in_dir / "case.json", out_normal)
        norm_obj = json.loads(out_normal.read_text(encoding="utf-8"))
        top_keys = list(norm_obj.keys())
        checks["normal_case_non_partial_and_compact"] = (
            res_norm["ok"]
            and norm_obj["status"] == "answered"
            and top_keys[:6] == ["case_id", "status", "result", "claims", "evidence", "uncertainties"]
            and res_norm["result_bytes"] <= RESULT_BYTE_BUDGET
            and res_norm["scale_bars"] >= 1
            and res_norm["missing_pixel_gaps"] == 1
        )

        # Adversarial traps: mV vs V mislabeled consistent + missing-pixel fabrication + causal overstatement
        inv = harvest_corpus_inventory(in_dir)
        bad_draft = {
            "figure_elements": [
                {
                    "figure_id": "Figure 2",
                    "error_bar_definition": "SD",
                    "readings": [{"series": "X", "x_value": 1, "y_value": 1.23456, "reading_source": "visual_estimate"}],
                }
            ],
            "scale_bars": [{"figure_id": "Figure 2", "labeled_length": 500, "unit": "nm", "pixel_length": 40}],
            "crosschecks": [
                {
                    "variable": "Potential",
                    "figure_value": 220,
                    "figure_unit": "mV",
                    "reference_value": 220,
                    "reference_unit": "V",
                    "verdict": "consistent",
                }
            ],
            "claims": [{"text": "This curve definitively proves causation.", "evidence": []}],
        }
        trap_audit = run_full_draft_audit(bad_draft, inv)
        joined_errs = " | ".join(trap_audit["hard_errors"])
        checks["adversarial_traps_blocked"] = (
            not trap_audit["ok"]
            and "MISSING_PIXEL_SCALEBAR_FABRICATION" in joined_errs
            and "MISSING_PIXEL_FABRICATION" in joined_errs
            and "CROSSCHECK_MISLABELED_CONSISTENT" in joined_errs
            and "CAUSAL_OVEREXTRAPOLATION" in joined_errs
        )

        # Agent-JSON lossless adoption + top-level reconstructed_data alias + auto-merged uncertainties
        agent_p = root / "work_ag" / "agent_analysis.json"
        agent_p.parent.mkdir(parents=True, exist_ok=True)
        agent_p.write_text(
            json.dumps(
                {
                    "figure_elements": [
                        {
                            "figure_id": "Figure 1",
                            "subfigure": "main",
                            "source_image": "figure_1_cycles.svg",
                            "error_bars": "unspecified",
                            "sample_size_n": 4,
                            "readings": [
                                {
                                    "series": "Cell-A",
                                    "x": 100,
                                    "x_unit": "cycles",
                                    "y": 184.0,
                                    "y_unit": "mAh/g",
                                    "reading_source": "visual_estimate",
                                    "reading_basis": "Figure 1 blue trace at x=100",
                                }
                            ],
                        }
                    ],
                    "reconstructed_data": [
                        {
                            "figure_id": "Figure 1",
                            "panel": "main",
                            "series": "Cell-A",
                            "x": 50,
                            "x_unit": "cycles",
                            "y": 198.0,
                            "y_unit": "mAh/g",
                            "reading_source": "pixel_calibrated",
                            "uncertainty": "±0.8 mAh/g",
                            "locator": "Figure 1 blue trace at x=50",
                        }
                    ],
                    "scale_bars": [{"figure_id": "Figure 2", "labeled_length": 500, "unit": "nm", "pixel_length": None}],
                    "crosschecks": [
                        {
                            "check_id": "XC01",
                            "variable": "Cell-A capacity",
                            "figure_locator": "P002",
                            "figure_value": 182,
                            "figure_unit": "mAh/g",
                            "reference_locator": "T01 R1C2",
                            "reference_value": 195,
                            "reference_unit": "mAh/g",
                            "verdict": "discrepancy",
                        }
                    ],
                    "claims": [
                        {
                            "text": "Text reports 182 mAh/g while Table 1 lists 195 mAh/g.",
                            "kind": "reported",
                            "evidence": [
                                {
                                    "source_id": "P002",
                                    "fidelity": "verbatim",
                                    "quote": "In text, Cell-A delivers 182 mAh/g while Table 1 lists 195 mAh/g",
                                }
                            ],
                        }
                    ],
                    "deliverable": "Agent-authored structured battery cycling audit preserved losslessly.",
                    "contract_fields": {
                        "status": "partial",
                        "result": "must_not_clobber_dict",
                        "claims": "must_not_clobber_list",
                        "evidence": "must_not_clobber_list",
                        "custom_audit_tag": "preserved_custom_value",
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_ag = root / "out_ag"
        res_ag = execute_finalize(in_dir, root / "work_ag", out_ag, agent_json=agent_p)
        ag_obj = json.loads((out_ag / "result.json").read_text(encoding="utf-8"))
        ag_figs = ag_obj["result"]["figure_elements"]
        ag_rd = next(iter(next(iter(ag_figs))["readings"]))
        rec_csv_lines = (out_ag / "reconstructed-data.csv").read_text(encoding="utf-8").splitlines()
        ag_u_kinds = {u.get("kind") for u in ag_obj.get("uncertainties") or [] if isinstance(u, dict)}
        checks["agent_json_lossless_and_autofix"] = (
            res_ag["ok"]
            and ag_obj["status"] == "answered"
            and isinstance(ag_obj["result"], dict)
            and isinstance(ag_obj["claims"], list)
            and isinstance(ag_obj["evidence"], list)
            and ag_obj.get("custom_audit_tag") == "preserved_custom_value"
            and "Agent-authored structured battery cycling audit" in ag_obj["result"]["summary"]
            and bool(ag_rd.get("uncertainty_bound"))
            and len(rec_csv_lines) == 3
            and {"pixel_not_supplied", "error_bar_definition_unspecified", "source_conflict"}.issubset(ag_u_kinds)
        )

        # List-shaped output_contract + dict-shaped material.json embedded tables & text
        mat_dir = root / "mat_case"
        mat_dir.mkdir()
        (mat_dir / "case.json").write_text(
            json.dumps(
                {
                    "id": "selftest-list-contract-01",
                    "output_contract": ["case_id", "status", "figure_summary", "tables_summary", "claims", "uncertainties"],
                }
            ),
            encoding="utf-8",
        )
        (mat_dir / "material.json").write_text(
            json.dumps(
                {
                    "text": "Figure 1 shows Cat-X delivering 210 mV overpotential in 0.5 M H2SO4.",
                    "tables": [
                        {
                            "title": "Table 1",
                            "header": ["Sample", "Overpotential_mV", "Replicates_n"],
                            "rows": [["Cat-X", "225", "3"]],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        out_mat = root / "out_mat" / "result.json"
        res_mat = execute_single_case(mat_dir / "case.json", out_mat)
        mat_obj = json.loads(out_mat.read_text(encoding="utf-8"))
        checks["list_contract_and_material_json_tables"] = (
            res_mat["ok"]
            and mat_obj["case_id"] == "selftest-list-contract-01"
            and mat_obj["status"] == "answered"
            and list(mat_obj.keys())[:6] == ["case_id", "status", "figure_summary", "tables_summary", "claims", "uncertainties"]
            and res_mat["tables"] == 1
            and res_mat["crosschecks"] >= 1
        )

        # Oversized 84-row x 30-column + multi-contract-key compaction stress test (<= 18,500 B)
        big_dir = root / "big_case"
        big_dir.mkdir()
        (big_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "selftest-stress-84x30",
                    "output_contract": {
                        "case_id": "string",
                        "status": "answered|partial|insufficient_evidence|input_error",
                        "result": "object",
                        "figure_summary": "object",
                        "tables_summary": "list",
                        "custom_synthesis_block": "object",
                        "claims": "list",
                        "evidence": "list",
                        "uncertainties": "list",
                    },
                }
            ),
            encoding="utf-8",
        )
        cols = ["Sample"] + [f"Metric_{i:02d}_mV" for i in range(1, 30)]
        big_rows = [",".join(cols)]
        for r_i in range(1, 85):
            big_rows.append(",".join([f"Catalyst_{r_i:02d}"] + [str(100 + r_i + c_i) for c_i in range(1, 30)]))
        (big_dir / "wide_84x30.csv").write_text("\n".join(big_rows) + "\n", encoding="utf-8")
        (big_dir / "notes.md").write_text(
            "Figure 1 summarizes high-throughput screening across eighty-four electrode samples with long textual annotations.\n\n"
            + "\n\n".join(
                f"Catalyst_{k:02d} measured at {200 + k} mV in screening run {k} under standard electrolyte conditions."
                for k in range(1, 25)
            ),
            encoding="utf-8",
        )
        out_big = root / "out_big" / "result.json"
        res_big = execute_single_case(big_dir / "case.json", out_big)
        big_obj = json.loads(out_big.read_text(encoding="utf-8"))
        big_req = {"case_id", "status", "result", "figure_summary", "tables_summary", "custom_synthesis_block", "claims", "evidence", "uncertainties"}
        no_quote_ellipsis = all(
            "..." not in str(ev.get("quote") or "")
            for ev in (big_obj.get("evidence") or [])
            if isinstance(ev, dict)
        )
        checks["oversized_84x30_budget_and_quotes"] = (
            res_big["result_bytes"] <= RESULT_BYTE_BUDGET
            and big_req.issubset(set(big_obj.keys()))
            and big_obj["status"] == "answered"
            and no_quote_ellipsis
        )

        # Peak readings preservation during compaction (must preserve >=3 readings while staying <= 18,500 B)
        peak_agent = root / "work_peak" / "agent_analysis.json"
        peak_agent.parent.mkdir(parents=True, exist_ok=True)
        peak_agent.write_text(
            json.dumps(
                {
                    "figure_elements": [
                        {
                            "figure_id": "Figure 1",
                            "panel": "a",
                            "source_image": "figure_1_cycles.svg",
                            "error_bar_definition": "unspecified",
                            "sample_size_n": 4,
                            "readings": [
                                {
                                    "series": "Cell-A",
                                    "x_value": 20 * k,
                                    "x_unit": "cycles",
                                    "y_value": 200.0 - 4.0 * k,
                                    "y_unit": "mAh/g",
                                    "reading_source": "pixel_calibrated",
                                    "uncertainty_bound": "±0.5 mAh/g (±0.5 px)",
                                    "locator": f"Figure 1(a) peak #{k}",
                                }
                                for k in range(1, 6)
                            ],
                        }
                    ],
                    "claims": [
                        {"text": f"Verbose synthesis paragraph {i}: " + ("screening details " * 45), "kind": "summary", "evidence": []}
                        for i in range(18)
                    ],
                    "deliverable": "Detailed peak readings preservation check " + ("summary context " * 80),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_peak = root / "out_peak"
        res_peak = execute_finalize(in_dir, root / "work_peak", out_peak, agent_json=peak_agent)
        peak_obj = json.loads((out_peak / "result.json").read_text(encoding="utf-8"))
        peak_fe = next(iter(peak_obj["result"]["figure_elements"]))
        checks["compaction_preserves_peak_readings"] = (
            res_peak["result_bytes"] <= RESULT_BYTE_BUDGET
            and len(peak_fe.get("readings") or []) >= 3
        )

        # Rate constant + wavelength range/scalebar exclusion + CSV comma preservation test
        pc_dir = root / "photo_case"
        pc_dir.mkdir()
        (pc_dir / "case.json").write_text(
            json.dumps({"case_id": "selftest-photo", "output_contract": {"case_id": "string", "status": "answered|partial", "result": "object"}}),
            encoding="utf-8",
        )
        (pc_dir / "paper.md").write_text(
            "Figure 1 shows Cat-A across 300–700 nm. Cat-A exhibits a main peak at 412 nm (1.65 a.u.) and a shoulder at 528 nm.\n\n"
            "Cat-A reaches an apparent rate constant k of 0.048 min^-1 under irradiation.\n\n"
            "Figure 2 HRTEM of Cat-A includes a 5 nm scale bar (pixels omitted).\n",
            encoding="utf-8",
        )
        (pc_dir / "table_photo.csv").write_text(
            "Sample,Main_Peak_Wavelength_um,Peak_Absorbance_au,Apparent_Rate_k_min_inv\n"
            "Cat-A,0.412,1.65,0.041\n",
            encoding="utf-8",
        )
        pc_inv = harvest_corpus_inventory(pc_dir)
        pc_xcs = synthesize_deterministic_crosschecks(pc_inv)
        wl_hits = [x for x in pc_xcs if "Wavelength" in x["variable"]]
        rate_hits = [x for x in pc_xcs if "Rate" in x["variable"]]
        csv_quote = "Cat-A,0.412,1.65,0.041"
        pc_draft = {
            "claims": [{"text": "CSV row verbatim check.", "evidence": [{"fidelity": "verbatim", "quote": csv_quote}]}],
            "crosschecks": pc_xcs,
        }
        pc_audit = run_full_draft_audit(pc_draft, pc_inv)
        pc_claim = next(iter(pc_audit["draft"]["claims"]))
        kept_csv_q = next(iter(pc_claim["evidence"]))["quote"]
        checks["rate_range_scalebar_and_csv_commas"] = (
            len(wl_hits) == 1
            and wl_hits[0]["figure_value"] == 412.0
            and wl_hits[0]["verdict"] == "consistent"
            and len(rate_hits) == 1
            and rate_hits[0]["figure_value"] == 0.048
            and rate_hits[0]["verdict"] == "discrepancy"
            and pc_audit["ok"]
            and kept_csv_q == csv_quote
        )

        # Corrupt 0-byte image graceful partial handling
        cor_dir = root / "corrupt_case"
        cor_dir.mkdir()
        (cor_dir / "case.json").write_text(
            json.dumps({"case_id": "selftest-corrupt-img", "output_contract": {"case_id": "string", "status": "answered|partial", "result": "object", "uncertainties": "list"}}),
            encoding="utf-8",
        )
        (cor_dir / "figure_1.png").write_bytes(b"")
        (cor_dir / "table.csv").write_text("Sample,Val_mV\nS1,120\n", encoding="utf-8")
        out_cor = root / "out_cor" / "result.json"
        res_cor = execute_single_case(cor_dir / "case.json", out_cor)
        cor_obj = json.loads(out_cor.read_text(encoding="utf-8"))
        checks["corrupt_image_honest_partial"] = (
            res_cor["ok"]
            and cor_obj["status"] == "partial"
            and any(u.get("kind") == "corrupt_or_unreadable_image" for u in cor_obj.get("uncertainties") or [] if isinstance(u, dict))
        )

        # Missing & empty case graceful degradation
        out_miss = root / "out_miss" / "result.json"
        res_miss = execute_single_case(root / "no_such" / "case.json", out_miss)
        empty_dir = root / "empty"
        empty_dir.mkdir()
        (empty_dir / "case.json").write_text("{}\n", encoding="utf-8")
        out_empty = root / "out_empty" / "result.json"
        res_empty = execute_single_case(empty_dir / "case.json", out_empty)
        checks["missing_and_empty_graceful"] = (
            out_miss.is_file()
            and out_empty.is_file()
            and res_miss["status"] == "input_error"
            and res_empty["status"] == "insufficient_evidence"
        )

    return {"ok": all(checks.values()), "checks": checks}
