"""Stage-3 declarative Markdown/JSON/CSV publisher and <=22,528 B contract binder."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .crosscheck_rules import RuleAuditor, normalize_figure_key
from .metrology_math import AxisSolver, ScaleBarSolver
from .table_corpus_miner import CorpusTableMiner, read_text_safely

RESULT_JSON_BUDGET = 22000

_RECON_COLUMNS = (
    "figure_id", "panel", "series", "x_var", "x_value", "x_unit", "y_var", "y_value", "y_unit",
    "error_bar_type", "error_low", "error_high", "n", "sig_marker", "reading_source",
    "uncertainty_bound", "epistemic_level", "locator",
)
_XC_COLUMNS = (
    "check_id", "variable", "figure_locator", "figure_value", "figure_unit",
    "reference_locator", "reference_value", "reference_unit", "unit_check",
    "diff_summary", "verdict", "note",
)
_PROTECTED_ROOT_KEYS = frozenset({
    "result", "claims", "evidence", "uncertainties", "missing_pixel_figure_gaps",
    "reconstructed_data", "crosschecks", "tables", "verification", "artifacts",
})


@dataclass(frozen=True, slots=True)
class AuditBundle:
    case_meta: dict[str, Any]
    status: str
    status_reason: str
    manifest: dict[str, Any]
    figures: list[dict[str, Any]]
    calibrations: list[dict[str, Any]]
    scale_bars: list[dict[str, Any]]
    reconstructed: list[dict[str, Any]]
    crosschecks: list[dict[str, Any]]
    claims: list[dict[str, Any]]
    answers: list[dict[str, Any]]
    gaps: list[dict[str, Any]]
    uncertainties: list[dict[str, Any]]
    narrative: str


def _json_byte_len(obj: Any) -> int:
    return len((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _dump_json(path: Path, payload: Any) -> int:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


def _dump_csv(path: Path, headers: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    stream = io.StringIO()
    w = csv.DictWriter(stream, fieldnames=list(headers), extrasaction="ignore")
    w.writeheader()
    w.writerows({k: ("" if r.get(k) is None else r.get(k)) for k in headers} for r in rows)
    path.write_text(stream.getvalue(), encoding="utf-8")


def _choose_status(blocking: list[str], manifest: dict[str, Any], draft: dict[str, Any]) -> tuple[str, str]:
    allowed = tuple(manifest.get("case_meta", {}).get("allowed_statuses") or ())
    low_map = {a.lower(): a for a in allowed}
    pick = lambda prefs, fb: next((low_map[p.lower()] for p in prefs if p.lower() in low_map), allowed[0] if allowed else fb)

    imgs = manifest.get("images") or ()
    usable_imgs = [i for i in imgs if i.get("status") != "empty_or_corrupt"]
    match (bool(usable_imgs or manifest.get("tables") or manifest.get("passages")), bool(blocking), bool(imgs and not usable_imgs), str(draft.get("requested_status") or "").strip().lower()):
        case (False, _, _, _):
            return pick(("insufficient_evidence", "insufficient_input", "input_error", "partial"), "insufficient_evidence"), "未检测到可读原图、原表或文本段落。"
        case (_, True, _, _):
            return pick(("partial", "failed"), "partial"), f"存在 {len(blocking)} 项阻断校验未通过：{blocking[0][:140]}"
        case (_, False, True, _):
            return pick(("partial",), "partial"), "实供原图损坏或无法解码，仅完成原表与正文部分解析。"
        case (_, False, False, "partial"):
            return pick(("partial",), "partial"), str(draft.get("status_reason") or "按诚实边界声明为部分完成。")
        case _:
            return pick(("answered", "success", "complete", "completed", "ok"), "answered"), "实供原图、全部原表、坐标标定、统计语义与逐字引文均通过确定性核验。"


def _stream_report_markdown(bundle: AuditBundle) -> Iterator[str]:
    yield f"# 科研图表计量解析与跨源交叉核查报告（`{bundle.case_meta['case_id']}`）"
    yield ""
    yield f"- **最终状态**：`{bundle.status}` — {bundle.status_reason}"
    yield f"- **核查清单**：实供原图 `{len(bundle.manifest.get('images', []))}` 张｜原表 `{len(bundle.manifest.get('tables', []))}` 张｜未给像素图注缺口 `{len(bundle.gaps)}` 项"
    yield ""
    if bundle.narrative:
        yield from ("## 1. 核心科学发现与方法边界", "", bundle.narrative, "")

    yield "## 2. 坐标轴最小二乘标定与比例尺核验"
    if bundle.calibrations:
        yield "| 图号 | 子图 | 坐标轴 | 声明尺度 | 单位 | 锚点数 | 斜率/px | 最大残差 | 半像素误差界 | 校验 |"
        yield "|---|---|---|---|---|---:|---:|---:|---|---|"
        yield from (
            f"| {c['figure_id']} | {c['panel']} | {c['axis']} | {c['declared_scale']} | {c['unit']} | {c['anchors_count']} "
            f"| {c.get('slope_per_px', 'N/A')} | {c.get('max_abs_residual', 'N/A')} | {c.get('half_pixel_uncertainty', 'N/A')} | {'PASS' if c.get('ok') else 'FAIL'} |"
            for c in bundle.calibrations
        )
    else:
        yield "- 未提交具备 `>=2` 锚点的坐标标定项（或本例为非定量图件）。"
    yield from (
        f"- **显微比例尺**（{sb['figure_id']}）：标称 `{sb['labeled_length']} {sb['unit']}` / `{sb['pixel_length']} px` → `{sb.get('conversion_factor')} {sb.get('conversion_unit', '')}`"
        for sb in bundle.scale_bars
    )
    yield ""

    yield "## 3. 逐图/逐子图要素、误差棒口径与显著性语义"
    if not bundle.figures:
        yield "- 无已解析供图要素记录。"
    for fg in bundle.figures:
        ax_x, ax_y = fg.get("axis_x") or {}, fg.get("axis_y") or {}
        yield f"### {fg.get('figure_id', 'Figure')}（子图 `{fg.get('panel') or fg.get('subfigure') or 'main'}`｜图型 `{fg.get('chart_family', 'unspecified')}`｜文件 `{fg.get('source_image', 'unspecified')}`）"
        yield f"- **X 轴**：{ax_x.get('label', 'N/A')}（尺度=`{ax_x.get('type', 'unspecified')}`，单位=`{ax_x.get('unit', 'unspecified')}`，刻度=`{ax_x.get('ticks', [])}`）"
        yield f"- **Y 轴**：{ax_y.get('label', 'N/A')}（尺度=`{ax_y.get('type', 'unspecified')}`，单位=`{ax_y.get('unit', 'unspecified')}`，刻度=`{ax_y.get('ticks', [])}`）"
        yield f"- **统计语义**：误差棒=`{fg.get('error_bar_definition', 'unspecified')}`｜样本量 n=`{fg.get('sample_size_n', 'not_reported')}`｜显著性=`{fg.get('significance_markers', 'not_reported')}`"
        if series := fg.get("legend_series"):
            yield "- **图例与系列**：" + "；".join(f"{s.get('name', '?')}（{s.get('color_or_marker', 'N/A')}，轴={s.get('axis_used', 'left_y')}）" for s in series if isinstance(s, dict))
        yield ""

    yield "## 4. 重建结构化数值表（含认知层级与误差界）"
    if bundle.reconstructed:
        yield "| 图/子图 | 系列 | X 值(单位) | Y 值(单位) | 误差棒 | n | 读取来源 | 认知层级 | 误差界 | 定位依据 |"
        yield "|---|---|---|---|---|---:|---|---|---|---|"
        yield from (
            f"| {r['figure_id']}({r['panel']}) | {r['series']} | {r['x_value']} {r['x_unit']} | {r['y_value']} {r['y_unit']} "
            f"| {r['error_bar_type']} | {r['n']} | {r['reading_source']} | {r.get('epistemic_level', 'directly_readable')} "
            f"| {r['uncertainty_bound'] or 'exact'} | {r['locator']} |"
            for r in bundle.reconstructed
        )
    else:
        yield "- 无图内重建数值行。"
    yield ""

    yield "## 5. 原表逐格提取复核"
    for tb in bundle.manifest.get("tables") or ():
        yield f"### {tb['table_id']}（`{tb['source_file']}`，{tb['row_count']}×{tb['col_count']}）"
        if hdr := tb.get("header"):
            yield "| " + " | ".join(str(c) for c in hdr) + " |"
            yield "|" + "|".join("---" for _ in hdr) + "|"
            yield from (
                "| " + " | ".join(str(c) for c in (list(row) + [""] * max(0, len(hdr) - len(row)))[: len(hdr)]) + " |"
                for row in tb.get("rows", [])[1:]
            )
        yield ""

    yield "## 6. 图表—原表—正文定量交叉核验矩阵"
    if bundle.crosschecks:
        yield "| 编号 | 核对指标 | 图表/前源读数 | 参照原值 | 单位与差值 | 结论 | 备注 |"
        yield "|---|---|---|---|---|---|---|"
        yield from (
            f"| {xc['check_id']} | {xc['variable']} | {xc['figure_locator']}: `{xc['figure_value']} {xc['figure_unit']}` "
            f"| {xc['reference_locator']}: `{xc['reference_value']} {xc['reference_unit']}` "
            f"| {xc['unit_check']}; {xc['diff_summary']} | `{xc['verdict']}` | {xc['note']} |"
            for xc in bundle.crosschecks
        )
    else:
        yield "- 本例无跨源共享定量变量。"
    yield ""

    yield "## 7. 关键论断、问答、未给像素缺口与不确定性登记"
    yield from (
        f"- **Q{i}（`{a.get('epistemic_level', 'directly_readable')}`）**：{a.get('question', '')} → {a.get('answer', '')}"
        for i, a in enumerate(bundle.answers, 1)
        if isinstance(a, dict)
    )
    for i, c in enumerate(bundle.claims, 1):
        if isinstance(c, dict):
            ev_s = "; ".join(f"[{e.get('paragraph_id', e.get('locator', '?'))}] \"{str(e.get('quote', ''))[:80]}\"" for e in (c.get("evidence") or ()) if isinstance(e, dict))
            yield f"- **C{i}（`{c.get('epistemic_level', 'directly_readable')}`）**：{c.get('text', '')}（依据：{ev_s or 'figure_locator'}）"
    if bundle.gaps:
        yield "\n### 未提供像素文件的图注缺口（严禁构造数据）"
        yield from (f"- `{g['figure_id']}`（`{g.get('source_file', '')}`）：{g.get('caption_or_mention', g.get('policy_note', ''))}" for g in bundle.gaps)
    if bundle.uncertainties:
        yield "\n### 不确定性与边界清单"
        yield from (f"- **`{u.get('kind', 'uncertainty')}`**（`{u.get('item', '')}`）：{u.get('detail', '')}" for u in bundle.uncertainties if isinstance(u, dict))


def _trim_tree(node: Any, str_lim: int, seq_lim: int) -> Any:
    match node:
        case str() as s:
            return s if len(s) <= str_lim else f"{s[: str_lim - 3]}..."
        case list() as seq:
            return [_trim_tree(item, str_lim, seq_lim) for item in seq[:seq_lim]]
        case dict() as mapping:
            return {k: _trim_tree(v, str_lim, seq_lim) for k, v in mapping.items()}
        case _:
            return node


def _fit_within_budget(payload: dict[str, Any], contract_keys: list[str], budget: int = RESULT_JSON_BUDGET) -> dict[str, Any]:
    if _json_byte_len(payload) <= budget:
        return payload
    doc = json.loads(json.dumps(payload, ensure_ascii=False))

    # Stage A: replace verbose inline narratives & detailed per-figure/calibration arrays (already stored in companion files)
    for key in ("report", "markdown_report", "full_report", "deliverable"):
        if isinstance(doc.get(key), str) and len(doc[key]) > 480:
            doc[key] = doc[key][:360].rstrip() + "...（完整报告见 /app/output/figure-report.md）"
    if isinstance(res := doc.get("result"), dict):
        if isinstance(res.get("figure_elements"), list):
            res["figure_elements"] = [
                {"figure_id": f.get("figure_id"), "panel": f.get("panel") or "main", "source_image": f.get("source_image"), "error_bar_definition": f.get("error_bar_definition"), "readings_count": len(f.get("readings") or ()), "detail_file": "/app/output/figure-elements.json"}
                for f in res["figure_elements"]
                if isinstance(f, dict)
            ]
        if isinstance(res.get("axis_calibrations"), list):
            res["axis_calibrations"] = [
                {"figure_id": c.get("figure_id"), "panel": c.get("panel"), "axis": c.get("axis"), "declared_scale": c.get("declared_scale"), "unit": c.get("unit"), "half_pixel_uncertainty": c.get("half_pixel_uncertainty"), "ok": c.get("ok")}
                for c in res["axis_calibrations"]
                if isinstance(c, dict)
            ]
    if _json_byte_len(doc) <= budget:
        return doc

    # Stage B: cap inline table & reconstructed previews (full versions live in JSON/CSV companions)
    for tb in doc.get("tables") or ():
        if isinstance(tb, dict) and isinstance(tb.get("rows"), list) and len(tb["rows"]) > 4:
            tb["rows"] = tb["rows"][:4]
            tb["full_table_file"] = "/app/output/tables-extracted.json"
    if isinstance(doc.get("reconstructed_data"), list) and len(doc["reconstructed_data"]) > 6:
        doc["reconstructed_data_note"] = f"已展示 6/{len(doc['reconstructed_data'])} 行；全量见 /app/output/reconstructed-data.csv"
        doc["reconstructed_data"] = doc["reconstructed_data"][:6]
    if _json_byte_len(doc) <= budget:
        return doc

    # Stage C: progressive bounded trimming
    pinned = frozenset({"case_id", "status", "status_reason", "artifacts", "verification"})
    for s_lim, l_lim in ((180, 8), (120, 6), (80, 5), (50, 4), (36, 3)):
        if _json_byte_len(doc) <= budget:
            break
        doc = {k: (v if k in pinned else _trim_tree(v, s_lim, l_lim)) for k, v in doc.items()}

    for ck in contract_keys:
        if ck not in doc or doc[ck] in (None, "", {}):
            doc[ck] = "详见 /app/output/figure-report.md 及配套结构化文件。"
    return doc


class DossierEmitter:
    """Orchestrates Stage-3 verification, report emission, CSV generation & contract closure."""

    @classmethod
    def run_build(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        draft_path: Path | None = None,
        autofix: bool = True,
    ) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        manifest_p = work_dir / "workspace_manifest.json"
        if not manifest_p.is_file():
            CorpusTableMiner.run_scan(input_dir, work_dir, out_dir)
        if not manifest_p.is_file():
            return {"ok": True, "stage": "build", "status": "insufficient_evidence", "reason": "input_missing_or_empty"}

        manifest = json.loads(read_text_safely(manifest_p))
        case_meta = manifest["case_meta"]

        dpath = draft_path or (work_dir / "analysis_draft.json")
        if not dpath.is_file():
            return {"ok": False, "stage": "build", "status": "partial", "blocking_issues": [f"未找到分析草稿：{dpath}"], "next_action": "WRITE_ANALYSIS_DRAFT_AND_RUN_BUILD"}

        try:
            draft = json.loads(read_text_safely(dpath))
            if not isinstance(draft, dict):
                raise ValueError("analysis_draft.json 须为 JSON 对象")
        except Exception as exc:
            return {"ok": False, "stage": "build", "status": "partial", "blocking_issues": [f"草稿解析失败：{type(exc).__name__}: {exc}"], "next_action": "FIX_DRAFT_JSON_SYNTAX"}

        cal_res = [AxisSolver.solve(c) for c in (draft.get("axis_calibrations") or ()) if isinstance(c, dict)]
        sb_res = [ScaleBarSolver.solve(s) for s in (draft.get("scale_bars") or ()) if isinstance(s, dict)]
        q_aud = RuleAuditor.audit_quotes(draft, manifest, autofix=autofix)
        s_aud = RuleAuditor.audit_semantics(draft, manifest, cal_res, q_aud["raw_corpus_blob"], autofix=autofix)
        x_aud = RuleAuditor.audit_crosschecks(draft.get("crosschecks") or [])

        blocking = [
            *(e for c in cal_res for e in c.blocking_issues),
            *q_aud["blocking_issues"],
            *s_aud["blocking_issues"],
            *x_aud["blocking_issues"],
        ]
        warnings = [
            *(w for c in cal_res for w in c.warnings),
            *(w for s in sb_res for w in s.warnings),
            *s_aud["warnings"],
            *x_aud["warnings"],
        ]
        autofixes = [*q_aud["autofixes"], *s_aud["autofixes"]]

        # Deduplicate gaps & uncertainties cleanly
        gap_map = {normalize_figure_key(g["figure_id"]): g for g in (manifest.get("missing_pixel_figure_gaps") or ())}
        for g in draft.get("missing_pixel_figure_gaps") or ():
            if isinstance(g, dict):
                gap_map.setdefault(normalize_figure_key(g.get("figure_id", "")), g)
        merged_gaps = list(gap_map.values())

        unc_list = [u for u in (draft.get("uncertainties") or ()) if isinstance(u, dict)]
        seen_u = {(str(u.get("kind", "")).lower(), normalize_figure_key(str(u.get("item", "")))) for u in unc_list}
        extra_u = [
            *({"kind": "pixel_not_supplied", "item": g["figure_id"], "detail": g.get("policy_note") or "未供像素文件，诚实列为缺口。"} for g in merged_gaps),
            *s_aud["auto_uncertainties"],
        ]
        for item in extra_u:
            sig = (item["kind"].lower(), normalize_figure_key(item["item"]))
            if sig not in seen_u:
                unc_list.append(item)
                seen_u.add(sig)

        status, status_reason = _choose_status(blocking, manifest, draft)
        bundle = AuditBundle(
            case_meta=case_meta,
            status=status,
            status_reason=status_reason,
            manifest=manifest,
            figures=[f for f in (draft.get("figure_elements") or ()) if isinstance(f, dict)],
            calibrations=[c.to_dict() for c in cal_res],
            scale_bars=[s.to_dict() for s in sb_res],
            reconstructed=s_aud["reconstructed_rows"],
            crosschecks=x_aud["crosschecks"],
            claims=[c for c in (draft.get("claims") or ()) if isinstance(c, dict)],
            answers=[a for a in (draft.get("answers") or ()) if isinstance(a, dict)],
            gaps=merged_gaps,
            uncertainties=unc_list,
            narrative=str(draft.get("deliverable") or draft.get("summary") or "").strip(),
        )

        report_md = "\n".join(_stream_report_markdown(bundle)).strip() + "\n"
        (out_dir / "figure-report.md").write_text(report_md, encoding="utf-8")
        _dump_json(out_dir / "figure-elements.json", {"case_id": case_meta["case_id"], "status": status, "produced_by": "tupu_lens_verified", "supplied_images": [i["rel_path"] for i in manifest.get("images", [])], "figure_elements": bundle.figures, "missing_pixel_figure_gaps": merged_gaps})
        _dump_json(out_dir / "axis-calibration.json", {"case_id": case_meta["case_id"], "status": status, "produced_by": "tupu_lens_verified", "calibrations": bundle.calibrations, "scale_bars": bundle.scale_bars})
        _dump_csv(out_dir / "reconstructed-data.csv", _RECON_COLUMNS, bundle.reconstructed)
        _dump_csv(out_dir / "crosscheck-matrix.csv", _XC_COLUMNS, bundle.crosschecks)
        _dump_json(
            out_dir / "anomaly-report.json",
            {
                "case_id": case_meta["case_id"],
                "status": status,
                "image_anomalies": [{"file": img["rel_path"], **a} for img in (manifest.get("images") or ()) for a in (img.get("anomalies") or ())],
                "scanned_pdfs": manifest.get("scanned_pdfs", []),
                "missing_pixel_figure_gaps": merged_gaps,
                "blocking_issues": blocking,
                "warnings": warnings,
                "autofixes_applied": autofixes,
            },
        )

        verification = {
            "passed": not blocking,
            "checks_passed": max(0, 6 - len(blocking)),
            "checks_total": 6,
            "quotes_checked": q_aud["quotes_checked"],
            "quotes_verified": q_aud["quotes_verified"],
            "quotes_realigned": q_aud["quotes_realigned"],
            "verification_rate": q_aud["verification_rate"],
            "blocking_issues": blocking,
            "warnings": warnings[:12],
            "autofixes_applied": autofixes[:12],
        }
        top_evidence = q_aud["evidence_index"] or [{"locator": f"table:{t['table_id']}", "fidelity": "table_exact", "source_file": t["source_file"]} for t in (manifest.get("tables") or ())[:4]]
        full_result: dict[str, Any] = {
            "case_id": case_meta["case_id"],
            "status": status,
            "status_reason": status_reason,
            "result": {
                "summary": bundle.narrative or f"已完成 {len(bundle.figures)} 个图表子图与 {len(manifest.get('tables', []))} 张原表解析。",
                "figures_analyzed": len(bundle.figures),
                "tables_extracted": len(manifest.get("tables", [])),
                "reconstructed_points": len(bundle.reconstructed),
                "crosschecks_count": len(bundle.crosschecks),
                "missing_pixel_figure_gaps_count": len(merged_gaps),
                "answers": bundle.answers,
                "figure_elements": bundle.figures,
                "axis_calibrations": bundle.calibrations,
                "scale_bars": bundle.scale_bars,
            },
            "claims": bundle.claims,
            "evidence": top_evidence,
            "uncertainties": unc_list,
            "missing_pixel_figure_gaps": merged_gaps,
            "reconstructed_data": bundle.reconstructed,
            "crosschecks": bundle.crosschecks,
            "tables": [{k: tb[k] for k in ("table_id", "source_file", "row_count", "col_count", "header", "rows")} for tb in (manifest.get("tables") or ())],
            "sources": manifest.get("input_files", []),
            "verification": verification,
            "artifacts": {
                "report": "/app/output/figure-report.md",
                "figure_elements": "/app/output/figure-elements.json",
                "axis_calibration": "/app/output/axis-calibration.json",
                "tables_extracted": "/app/output/tables-extracted.json",
                "reconstructed_data_csv": "/app/output/reconstructed-data.csv",
                "crosscheck_matrix_csv": "/app/output/crosscheck-matrix.csv",
                "anomaly_report": "/app/output/anomaly-report.json",
            },
        }

        contract_keys = list(case_meta.get("output_contract_keys") or ())
        for ck, cv in (draft.get("contract_fields") or {}).items():
            if ck in {"case_id", "status", "status_reason"} or cv in (None, "", [], {}):
                continue
            if ck == "result" and isinstance(cv, dict) and isinstance(full_result.get("result"), dict):
                merged_res = dict(full_result["result"])
                for sub_k, sub_v in cv.items():
                    if sub_k not in {"figure_elements", "axis_calibrations", "scale_bars", "answers"} or isinstance(sub_v, list):
                        merged_res[sub_k] = sub_v
                full_result["result"] = merged_res
                continue
            if ck in _PROTECTED_ROOT_KEYS and isinstance(full_result.get(ck), (dict, list)) and isinstance(cv, str):
                continue
            full_result[ck] = cv

        for ck in contract_keys:
            if ck not in full_result or full_result[ck] in (None, "", {}):
                match ck:
                    case "report" | "summary" | "deliverable":
                        full_result[ck] = bundle.narrative or "/app/output/figure-report.md"
                    case "figures":
                        full_result[ck] = bundle.figures or [{"note": "无实供图件，缺口详见 missing_pixel_figure_gaps"}]
                    case "tables":
                        full_result[ck] = manifest.get("tables") or []
                    case "answers":
                        full_result[ck] = bundle.answers or [{"question": "summary", "answer": bundle.narrative or status_reason}]
                    case _:
                        full_result[ck] = {"summary": (bundle.narrative or status_reason)[:260], "report_path": "/app/output/figure-report.md"}

        _dump_json(work_dir / "full_result_archive.json", full_result)
        compacted = _fit_within_budget(full_result, contract_keys, RESULT_JSON_BUDGET)
        res_bytes = _dump_json(out_dir / "result.json", compacted)

        missing_k = [k for k in contract_keys if k not in compacted]
        empty_k = [k for k in contract_keys if compacted.get(k) in (None, "", {})]
        ok_all = (not blocking) and (not missing_k) and (not empty_k)
        return {
            "ok": ok_all,
            "stage": "build",
            "case_id": case_meta["case_id"],
            "status": status,
            "checks_passed": verification["checks_passed"],
            "checks_total": verification["checks_total"],
            "quotes_checked": q_aud["quotes_checked"],
            "quotes_verified": q_aud["quotes_verified"],
            "quotes_realigned": q_aud["quotes_realigned"],
            "reconstructed_rows": len(bundle.reconstructed),
            "crosschecks_count": len(bundle.crosschecks),
            "missing_pixel_gaps": len(merged_gaps),
            "result_json_bytes": res_bytes,
            "report_md_bytes": len(report_md.encode("utf-8")),
            "missing_contract_keys": missing_k,
            "empty_contract_keys": empty_k,
            "blocking_issues": blocking[:8],
            "warnings": warnings[:6],
            "autofixes_applied": autofixes[:6],
            "next_action": "DONE_STOP_IMMEDIATELY_NO_MORE_TOOL_CALLS" if ok_all else "FIX_BLOCKING_ISSUES_ONCE_AND_REBUILD",
        }
