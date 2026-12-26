"""Semantic, statistical, epistemic, cross-check, and verbatim-quote rule auditor."""

from __future__ import annotations

import difflib
import re
from typing import Any

from .domain_types import (
    CalibrationOutcome,
    CrossCheckOutcome,
    EpistemicTier,
    ErrorBarKind,
    ReconstructedDatum,
)
from .metrology_math import UnitConverter, coerce_real
from .table_corpus_miner import squash_spaces

_CAUSAL_LEAP_RE = re.compile(
    r"(?:proves?\s+causation|causally\s+proves?|definitively\s+proves?\s+(?:that\s+)?\w+\s+causes?|"
    r"establishes?\s+definitive\s+causality|证明了?因果关系|必然导致|完全证明.{0,12}因果|直接证明.{0,10}引起)",
    re.IGNORECASE,
)
_INTERVENTION_RE = re.compile(r"(?:randomiz|controlled\s+trial|intervention|knockout|ablati|对照实验|随机)", re.IGNORECASE)
_FIG_NUM_RE = re.compile(r"([S]?\d+)", re.IGNORECASE)
_FOUR_DEC_RE = re.compile(r"^[+-]?\d+\.(\d+)$")


def normalize_figure_key(label: str) -> str:
    if hit := _FIG_NUM_RE.search(str(label or "")):
        return f"Figure {hit.group(1).upper()}"
    return str(label or "").strip()


def normalize_error_bar(raw_val: Any) -> tuple[str, bool]:
    text = squash_spaces(str(raw_val or ""))
    if not text:
        return ErrorBarKind.UNSPECIFIED.value, False
    low = text.lower()
    match low:
        case "sd" | "std" | "standard deviation" | "标准差":
            return ErrorBarKind.SD.value, True
        case "sem" | "standard error of the mean" | "标准误":
            return ErrorBarKind.SEM.value, True
        case "se" | "standard error":
            return ErrorBarKind.SE.value, True
        case "ci" | "95% ci" | "95% confidence interval" | "置信区间":
            return ErrorBarKind.CI95.value, True
        case "iqr" | "interquartile range" | "四分位距":
            return ErrorBarKind.IQR.value, True
        case "range" | "min-max":
            return ErrorBarKind.RANGE.value, True
        case "mad":
            return ErrorBarKind.MAD.value, True
        case "none" | "no error bars" | "无误差棒":
            return ErrorBarKind.NONE.value, True
        case "unspecified" | "not_reported" | "not reported" | "未说明" | "未报告":
            return ErrorBarKind.UNSPECIFIED.value, True
        case _:
            if re.search(r"\bsem\b|standard error of the mean|标准误", low):
                return ErrorBarKind.SEM.value, True
            if re.search(r"95%\s*ci|confidence interval|置信区间", low):
                return ErrorBarKind.CI95.value, True
            if re.search(r"\biqr\b|interquartile|四分位", low):
                return ErrorBarKind.IQR.value, True
            if re.search(r"\bsd\b|standard deviation|标准差", low):
                return ErrorBarKind.SD.value, True
            if re.search(r"\bnone\b|no error|无误差", low):
                return ErrorBarKind.NONE.value, True
            return ErrorBarKind.UNSPECIFIED.value, False


def normalize_epistemic_tier(raw: Any, fallback: str = EpistemicTier.DIRECTLY_READABLE.value) -> str:
    low = squash_spaces(str(raw or "")).lower()
    match low:
        case "directly_readable" | "reported" | "direct" | "直接可读" | "原文报告":
            return EpistemicTier.DIRECTLY_READABLE.value
        case "reasonable_inference" | "inferred" | "summary" | "synthesis" | "合理推断":
            return EpistemicTier.REASONABLE_INFERENCE.value
        case "undetermined" | "unknown" | "uncertain" | "无法确定":
            return EpistemicTier.UNDETERMINED.value
        case "not_applicable" | "na" | "n/a" | "不适用":
            return EpistemicTier.NOT_APPLICABLE.value
        case _:
            return fallback


def _compact_norm(text: str) -> str:
    s = str(text or "").lower().replace("−", "-").replace("–", "-").replace("—", "-").replace("μ", "µ")
    return re.sub(r"\s+", "", s)


def _find_best_verbatim_snap(quote: str, passages: list[dict[str, Any]], min_ratio: float = 0.85) -> str | None:
    """Attempts to snap a slightly drifted quote (ratio >= 0.85) to an exact contiguous corpus slice."""
    target = squash_spaces(quote)
    if len(target) < 8:
        return None
    best_slice: str | None = None
    best_score = 0.0
    q_low = target.lower()
    q_len = len(target)

    for p in passages:
        body = squash_spaces(str(p.get("text") or ""))
        if len(body) < 8:
            continue
        b_low = body.lower()
        matcher = difflib.SequenceMatcher(None, q_low, b_low, autojunk=False)
        block = matcher.find_longest_match(0, len(q_low), 0, len(b_low))
        if block.size < max(6, int(q_len * 0.45)):
            continue
        start = max(0, block.b - block.a)
        end = min(len(body), start + q_len + 6)
        cand = body[start:end].strip()
        # Trim to word/sentence edge matching quote length closely
        if len(cand) > q_len:
            cand = body[start : min(len(body), start + q_len)].strip()
        ratio = difflib.SequenceMatcher(None, q_low, cand.lower(), autojunk=False).ratio()
        if ratio >= min_ratio and ratio > best_score and len(cand) >= 6:
            best_score = ratio
            best_slice = cand
    return best_slice


class RuleAuditor:
    """Runs all semantic, precision, v2 gap, cross-check, and verbatim-quote audits."""

    @classmethod
    def audit_quotes(
        cls,
        draft: dict[str, Any],
        manifest: dict[str, Any],
        autofix: bool = True,
    ) -> dict[str, Any]:
        passages = manifest.get("passages") or []
        tables = manifest.get("tables") or []

        chunks = [str(p.get("text") or "") for p in passages]
        for tb in tables:
            for row in tb.get("rows") or []:
                chunks.extend((" ".join(str(c) for c in row), "|".join(str(c) for c in row), ",".join(str(c) for c in row)))
        raw_blob = "\n".join(chunks)
        norm_blob = _compact_norm(raw_blob)

        checked = 0
        verified = 0
        snapped = 0
        blocking: list[str] = []
        autofixes: list[str] = []
        index_rows: list[dict[str, Any]] = []

        def _scan_list(ev_items: Any, owner: str) -> None:
            nonlocal checked, verified, snapped
            for ev in ev_items or ():
                if not isinstance(ev, dict):
                    continue
                fid = str(ev.get("fidelity") or "verbatim").strip().lower()
                quote = str(ev.get("quote") or "").strip()
                loc = str(ev.get("paragraph_id") or ev.get("locator") or ev.get("source_file") or "")
                if fid in {"visual_estimate", "pixel_calibrated", "figure_visual", "numeric_inference"}:
                    index_rows.append({"owner": owner, "locator": loc, "fidelity": fid, "quote_verified": None, "note": (quote or loc)[:140]})
                    continue
                if not quote:
                    continue
                checked += 1
                nq = _compact_norm(quote)
                if len(nq) >= 4 and nq in norm_blob:
                    verified += 1
                    ev["quote_verified"] = True
                    index_rows.append({"owner": owner, "locator": loc, "fidelity": "verbatim", "quote_verified": True, "quote": quote[:220]})
                    continue

                if autofix and (snapped_q := _find_best_verbatim_snap(quote, passages)):
                    if _compact_norm(snapped_q) in norm_blob:
                        ev["quote"] = snapped_q
                        ev["quote_verified"] = True
                        ev["autofix_realigned"] = True
                        verified += 1
                        snapped += 1
                        autofixes.append(f"quote_realigned({owner}): snapped drifted quote to exact corpus substring")
                        index_rows.append({"owner": owner, "locator": loc, "fidelity": "verbatim", "quote_verified": True, "quote": snapped_q[:220]})
                        continue

                ev["quote_verified"] = False
                blocking.append(f"quote_not_found_in_corpus ({owner}): '{quote[:80]}' absent from source text/tables")

        for i, c in enumerate(draft.get("claims") or (), 1):
            if isinstance(c, dict):
                _scan_list(c.get("evidence"), f"claim[{i}]")
        for i, a in enumerate(draft.get("answers") or (), 1):
            if isinstance(a, dict):
                _scan_list(a.get("evidence"), f"answer[{i}]")
        _scan_list(draft.get("evidence"), "top_evidence")

        return {
            "quotes_checked": checked,
            "quotes_verified": verified,
            "quotes_realigned": snapped,
            "verification_rate": round(verified / checked, 4) if checked else 1.0,
            "evidence_index": index_rows,
            "blocking_issues": blocking,
            "autofixes": autofixes,
            "raw_corpus_blob": raw_blob,
        }

    @classmethod
    def audit_semantics(
        cls,
        draft: dict[str, Any],
        manifest: dict[str, Any],
        calibrations: list[CalibrationOutcome],
        corpus_blob: str,
        autofix: bool = True,
    ) -> dict[str, Any]:
        blocking: list[str] = []
        warnings: list[str] = []
        autofixes: list[str] = []
        auto_uncertainties: list[dict[str, Any]] = []

        missing_keys = {normalize_figure_key(g["figure_id"]) for g in (manifest.get("missing_pixel_figure_gaps") or ())}
        cal_map: dict[tuple[str, str, str], CalibrationOutcome] = {}
        for cal in calibrations:
            fkey = normalize_figure_key(cal.figure_id)
            if fkey in missing_keys:
                blocking.append(f"fabricated_missing_pixel_figure: calibration submitted for missing-pixel {cal.figure_id}")
            cal_map[(fkey, cal.panel.lower(), cal.axis.lower())] = cal

        rows: list[ReconstructedDatum] = []
        seen_sigs: set[tuple[str, str, str, str, str]] = set()

        for idx, fig in enumerate(draft.get("figure_elements") or (), 1):
            if not isinstance(fig, dict):
                continue
            fig_id = str(fig.get("figure_id") or f"Figure {idx}")
            fkey = normalize_figure_key(fig_id)
            panel = str(fig.get("panel") or fig.get("subfigure") or "main")
            family = str(fig.get("chart_family") or "").strip().lower()

            if fkey in missing_keys:
                if fig.get("readings"):
                    blocking.append(
                        f"fabricated_missing_pixel_figure: {fig_id}({panel}) reports {len(fig['readings'])} readings without supplied pixels"
                    )
                continue

            if family in {"schematic", "photo"}:
                if fig.get("readings"):
                    warnings.append(f"non_quantitative_figure_readings: {fig_id}({panel}) is '{family}'; check whether numerical readings are explicitly printed")
                auto_uncertainties.append({
                    "kind": "non_quantitative_figure",
                    "item": f"{fig_id}({panel})",
                    "detail": f"该图属于非定量图件（{family}），坐标标定标记为 not_applicable，仅记录可见结构与文字标注。",
                })

            eb_norm, was_explicit = normalize_error_bar(fig.get("error_bar_definition") or fig.get("error_bars"))
            fig["error_bar_definition"] = eb_norm
            if eb_norm == ErrorBarKind.UNSPECIFIED.value:
                auto_uncertainties.append({
                    "kind": "error_bar_definition_unspecified",
                    "item": f"{fig_id}({panel})",
                    "detail": "原图与图注未明确说明误差棒口径（SD/SEM/95% CI/IQR），已诚实标为 unspecified。",
                })
                if not was_explicit:
                    warnings.append(f"error_bar_definition normalized to 'unspecified' for {fig_id}({panel})")
            if fig.get("sample_size_n") in (None, ""):
                fig["sample_size_n"] = "not_reported"

            ax_x = fig.get("axis_x") if isinstance(fig.get("axis_x"), dict) else {}
            ax_y = fig.get("axis_y") if isinstance(fig.get("axis_y"), dict) else {}

            for rd in fig.get("readings") or ():
                if not isinstance(rd, dict):
                    continue
                xv = rd["x_value"] if "x_value" in rd else rd.get("x")
                yv = rd["y_value"] if "y_value" in rd else rd.get("y")
                sig = (fig_id, str(rd.get("panel") or panel), str(rd.get("series") or "primary"), str(xv), str(yv))
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                rows.append(
                    ReconstructedDatum(
                        figure_id=fig_id,
                        panel=sig[1],
                        series=sig[2],
                        x_var=str(rd.get("x_var") or ax_x.get("label") or "x"),
                        x_value=xv,
                        x_unit=str(rd.get("x_unit") or ax_x.get("unit") or ""),
                        y_var=str(rd.get("y_var") or ax_y.get("label") or "y"),
                        y_value=yv,
                        y_unit=str(rd.get("y_unit") or ax_y.get("unit") or ""),
                        error_bar_type=str(rd.get("error_bar_type") or eb_norm),
                        error_low=rd.get("error_low", ""),
                        error_high=rd.get("error_high", ""),
                        n=rd.get("n", fig.get("sample_size_n", "not_reported")),
                        sig_marker=str(rd.get("sig_marker") or rd.get("significance") or ""),
                        reading_source=str(rd.get("reading_source") or rd.get("fidelity") or "visual_estimate"),
                        uncertainty_bound=str(rd.get("uncertainty_bound") or rd.get("uncertainty") or "").strip(),
                        epistemic_level=normalize_epistemic_tier(rd.get("epistemic_level"), EpistemicTier.DIRECTLY_READABLE.value),
                        locator=str(rd.get("locator") or rd.get("reading_basis") or f"{fig_id}({sig[1]})"),
                    )
                )

        # Merge standalone top-level reconstructed_data entries
        for rd in draft.get("reconstructed_data") or ():
            if not isinstance(rd, dict):
                continue
            fig_id = str(rd.get("figure_id") or "Figure 1")
            if normalize_figure_key(fig_id) in missing_keys:
                blocking.append(f"fabricated_missing_pixel_figure: reconstructed_data cites missing-pixel {fig_id}")
                continue
            xv = rd["x_value"] if "x_value" in rd else rd.get("x")
            yv = rd["y_value"] if "y_value" in rd else rd.get("y")
            sig = (fig_id, str(rd.get("panel") or "main"), str(rd.get("series") or "primary"), str(xv), str(yv))
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            rows.append(
                ReconstructedDatum(
                    figure_id=fig_id,
                    panel=sig[1],
                    series=sig[2],
                    x_var=str(rd.get("x_var") or "x"),
                    x_value=xv,
                    x_unit=str(rd.get("x_unit") or ""),
                    y_var=str(rd.get("y_var") or "y"),
                    y_value=yv,
                    y_unit=str(rd.get("y_unit") or ""),
                    error_bar_type=str(rd.get("error_bar_type") or "unspecified"),
                    error_low=rd.get("error_low", ""),
                    error_high=rd.get("error_high", ""),
                    n=rd.get("n", "not_reported"),
                    sig_marker=str(rd.get("sig_marker") or ""),
                    reading_source=str(rd.get("reading_source") or "visual_estimate"),
                    uncertainty_bound=str(rd.get("uncertainty_bound") or rd.get("uncertainty") or "").strip(),
                    epistemic_level=normalize_epistemic_tier(rd.get("epistemic_level"), EpistemicTier.DIRECTLY_READABLE.value),
                    locator=str(rd.get("locator") or f"{fig_id}({sig[1]})"),
                )
            )

        # Validate precision honesty & uncertainty bounds on reconstructed points
        repaired_rows: list[dict[str, Any]] = []
        for r_idx, datum in enumerate(rows, 1):
            d_dict = datum.to_dict()
            src = datum.reading_source.lower()
            fkey = normalize_figure_key(datum.figure_id)
            if src in {"visual_estimate", "pixel_calibrated", "numeric_inference"}:
                if not d_dict["uncertainty_bound"]:
                    cal = cal_map.get((fkey, datum.panel.lower(), "y")) or cal_map.get((fkey, "main", "y"))
                    if autofix and cal and cal.half_pixel_uncertainty:
                        d_dict["uncertainty_bound"] = f"calibrated {cal.half_pixel_uncertainty}"
                        autofixes.append(f"row[{r_idx}]: auto-bound calibrated half-pixel uncertainty")
                    else:
                        blocking.append(
                            f"missing_uncertainty_bound: {datum.figure_id}({datum.panel}) series={datum.series} lacks uncertainty_bound"
                        )
                if src == "visual_estimate":
                    for fld in ("x_value", "y_value"):
                        raw_s = str(d_dict.get(fld) or "").strip()
                        if (m_dec := _FOUR_DEC_RE.match(raw_s)) and len(m_dec.group(1).rstrip("0")) >= 4 and raw_s not in corpus_blob:
                            blocking.append(
                                f"fabricated_decimal_precision: visual_estimate {datum.figure_id}({datum.panel}) {fld}={raw_s} fabricates >=4 decimals absent from source"
                            )
            repaired_rows.append(d_dict)

        # Epistemic tier normalization + anti-causal-overextrapolation guard on claims/answers
        for idx, claim in enumerate(draft.get("claims") or (), 1):
            if not isinstance(claim, dict):
                continue
            tier = normalize_epistemic_tier(claim.get("epistemic_level") or claim.get("kind"), EpistemicTier.DIRECTLY_READABLE.value)
            claim["epistemic_level"] = tier
            txt = str(claim.get("text") or "")
            raw_kind = str(claim.get("kind") or tier).lower()
            if raw_kind in {"inferred", "reasonable_inference", "visual_trend", "correlation", "summary", "synthesis"} and _CAUSAL_LEAP_RE.search(txt):
                ev_blob = " ".join(str(e.get("quote") or "") for e in (claim.get("evidence") or ()) if isinstance(e, dict))
                if not _INTERVENTION_RE.search(ev_blob):
                    blocking.append(f"causal_overextrapolation: claim[{idx}] elevates visual/observational trend to unqualified causal proof")

        for ans in draft.get("answers") or ():
            if isinstance(ans, dict):
                ans["epistemic_level"] = normalize_epistemic_tier(ans.get("epistemic_level"), EpistemicTier.DIRECTLY_READABLE.value)

        return {
            "reconstructed_rows": repaired_rows,
            "blocking_issues": blocking,
            "warnings": warnings,
            "autofixes": autofixes,
            "auto_uncertainties": auto_uncertainties,
        }

    @classmethod
    def audit_crosschecks(cls, items: list[Any]) -> dict[str, Any]:
        audited: list[CrossCheckOutcome] = []
        blocking: list[str] = []
        warnings: list[str] = []

        for idx, raw in enumerate(items or (), 1):
            if not isinstance(raw, dict):
                continue
            cid = str(raw.get("check_id") or f"XC{idx:02d}")
            f_val = coerce_real(raw.get("figure_value"))
            r_val = coerce_real(raw.get("reference_value"))
            f_unit = str(raw.get("figure_unit") or "").strip()
            r_unit = str(raw.get("reference_unit") or "").strip()
            verdict = str(raw.get("verdict") or "consistent").strip().lower()
            f_loc = str(raw.get("figure_locator") or "").strip()
            r_loc = str(raw.get("reference_locator") or "").strip()
            note = str(raw.get("note") or "").strip()
            diff_text = str(raw.get("diff_summary") or "").strip()

            cmp_info = UnitConverter.compare(f_val, f_unit, r_val, r_unit)
            if not cmp_info["compatible"]:
                if verdict == "consistent":
                    blocking.append(f"unflagged_unit_mismatch: {cid} marks '{f_unit}' vs '{r_unit}' as consistent")
            elif cmp_info["converted_rel_pct"] is not None:
                rel_pct = float(cmp_info["converted_rel_pct"])
                abs_d = float(cmp_info["abs_diff"])
                if not diff_text:
                    diff_text = f"abs={abs_d:.4g}, rel={rel_pct:.2f}%"
                if rel_pct > 10.0 and verdict == "consistent":
                    if cmp_info["relation"].startswith("same_family:"):
                        blocking.append(
                            f"unflagged_unit_mismatch: {cid} compares {f_val} {f_unit} vs {r_val} {r_unit} (post-conversion diff={rel_pct:.1f}%) as consistent"
                        )
                    else:
                        blocking.append(
                            f"unflagged_numeric_discrepancy: {cid} figure={f_val} vs ref={r_val} ({rel_pct:.1f}% diff) marked consistent"
                        )
                elif cmp_info["relation"].startswith("same_family:") and rel_pct <= 10.0:
                    warnings.append(f"{cid}: unit scale differs ({f_unit} vs {r_unit}) but aligns after conversion ({rel_pct:.2f}%)")

            if verdict in {"discrepancy", "source_conflict"}:
                if not f_loc or not r_loc:
                    warnings.append(f"{cid}: bilateral conflict should cite both figure_locator and reference_locator")
                if f_val is None or r_val is None:
                    warnings.append(f"{cid}: bilateral conflict should preserve both numerical values side-by-side")

            audited.append(
                CrossCheckOutcome(
                    check_id=cid,
                    variable=str(raw.get("variable") or ""),
                    figure_locator=f_loc,
                    figure_value=raw.get("figure_value"),
                    figure_unit=f_unit,
                    reference_locator=r_loc,
                    reference_value=raw.get("reference_value"),
                    reference_unit=r_unit,
                    unit_check=cmp_info["relation"],
                    diff_summary=diff_text,
                    verdict=verdict,
                    note=note,
                )
            )

        return {"crosschecks": [c.to_dict() for c in audited], "blocking_issues": blocking, "warnings": warnings}
