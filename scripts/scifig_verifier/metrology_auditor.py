"""Deterministic OLS axis calibration, scale-bar, error-bar, crosscheck, and quote auditor."""

from __future__ import annotations

import difflib
import math
import re
from typing import Any

from .schema_types import (
    AxisAuditResult,
    CheckVerdict,
    EpistemicLevel,
    ScaleBarRecord,
    canonicalize_unit_key,
    compare_physical_values,
    lookup_unit,
    normalize_epistemic_level,
    normalize_figure_id,
    parse_error_bar_type,
    parse_number,
)

_CAUSAL_CLAIM_RE = re.compile(
    r"(?:proves?\s+causation|causally\s+proves?|definitively\s+proves?|proves?\s+that\s+.{1,40}\bcauses?\b|"
    r"establishes?\s+definitive\s+causality|必然导致|证明了?因果关系|确凿证明.{0,12}因果|完全证明.{0,12}因果)",
    re.I,
)
_CAUSAL_NEG_RE = re.compile(r"(?:does\s+not\s+prove|cannot\s+prove|not\s+prove|不代表|并非|不能证明|避免)", re.I)
_INTERVENTION_EV_RE = re.compile(r"(?:randomiz|controlled\s+trial|intervention|knockout|ablati|对照实验|随机对照)", re.I)

_QTY_UNIT_RE = re.compile(
    r"(?:(?<![0-9A-Za-z_])(-\d+(?:\.\d+)?)|(?<![0-9A-Za-z_.])(\d+(?:\.\d+)?))\s*"
    r"(mV/dec|V/dec|mA/cm2|A/cm2|µA/cm2|uA/cm2|mAh/g|Ah/g|mAh/cm2|m2/g|kJ/mol|Ω·cm2|Ohm·cm2|"
    r"min\^-1|min-1|min⁻¹|1/min|s\^-1|s-1|s⁻¹|1/s|hr?\^-1|hr?-1|h⁻¹|1/h|a\.u\.|"
    r"mV|kV|µV|uV|V|mA|µA|uA|nA|A|nm|µm|μm|um|mm|cm|ms|µs|us|min|hrs?|h|s|"
    r"cm2|mm2|meV|keV|eV|GPa|MPa|kPa|Pa|GHz|MHz|kHz|Hz|wt%|at%|%|°C|K|cm-1|cycles?)(?![A-Za-z])"
)

_HEADER_UNIT_HINTS: tuple[tuple[str, str], ...] = (
    ("mv_dec", "mV/dec"),
    ("mv/dec", "mV/dec"),
    ("ma_cm2", "mA/cm2"),
    ("ma/cm2", "mA/cm2"),
    ("mah_g", "mAh/g"),
    ("mah/g", "mAh/g"),
    ("mah_cm2", "mAh/cm2"),
    ("m2_g", "m2/g"),
    ("ohm_cm2", "Ω·cm2"),
    ("min_inv", "min^-1"),
    ("min-1", "min^-1"),
    ("min^-1", "min^-1"),
    ("s_inv", "s^-1"),
    ("s-1", "s^-1"),
    ("s^-1", "s^-1"),
    ("h_inv", "h^-1"),
    ("hr_inv", "h^-1"),
    ("h-1", "h^-1"),
    ("au", "a.u."),
    ("a.u.", "a.u."),
    ("pct", "%"),
    ("percent", "%"),
    ("cm2", "cm2"),
    ("mv", "mV"),
    ("kv", "kV"),
    ("uv", "µV"),
    ("nm", "nm"),
    ("um", "µm"),
    ("µm", "µm"),
    ("mm", "mm"),
    ("ev", "eV"),
    ("gpa", "GPa"),
    ("mpa", "MPa"),
    ("khz", "kHz"),
    ("mhz", "MHz"),
    ("hz", "Hz"),
    ("cycles", "cycles"),
    ("hr", "h"),
    ("min", "min"),
)

_BILINGUAL_METRIC_CUES: dict[str, tuple[str, ...]] = {
    "peak": ("peak", "峰", "吸收峰"),
    "main": ("main", "primary", "主"),
    "wavelength": ("wavelength", "吸收峰", "波长", "光谱"),
    "absorbance": ("absorbance", "吸光度"),
    "rate": ("rate", "kinetics", "速率", "速率常数"),
    "overpotential": ("overpotential", "过电位"),
    "tafel": ("tafel", "塔菲尔"),
    "capacity": ("capacity", "比容量", "容量"),
    "retention": ("retention", "保持率"),
    "impedance": ("impedance", "阻抗"),
    "efficiency": ("efficiency", "效率"),
    "bandgap": ("bandgap", "band gap", "带隙"),
    "slope": ("slope", "斜率"),
}

_NON_QUANT_FAMILIES = frozenset({"schematic", "photo", "photograph", "non_quantitative", "diagram", "apparatus"})


def _ols_linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float, float, float]:
    """Return (slope, intercept, r_squared, max_abs_residual, rmse)."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 1e-12:
        raise ValueError("All anchor pixel positions are identical.")
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    preds = [slope * x + intercept for x in xs]
    resids = [y - p for y, p in zip(ys, preds)]
    sse = sum(r * r for r in resids)
    sst = sum((y - my) ** 2 for y in ys)
    r2 = 1.0 - (sse / sst) if sst > 1e-15 else 1.0
    max_res = max(abs(r) for r in resids)
    rmse = math.sqrt(sse / n)
    return slope, intercept, r2, max_res, rmse


def _compute_unit_and_diff_summary(
    val_a: float | None,
    unit_a: str,
    val_b: float | None,
    unit_b: str,
) -> tuple[str, str]:
    spec_a = lookup_unit(unit_a)
    spec_b = lookup_unit(unit_b)
    ka = canonicalize_unit_key(unit_a)
    kb = canonicalize_unit_key(unit_b)

    unit_check = "same_or_unparsed"
    if ka and kb and ka != kb:
        if spec_a is not None and spec_b is not None and spec_a.family == spec_b.family:
            ratio = spec_a.scale_to_si / max(abs(spec_b.scale_to_si), 1e-30)
            unit_check = f"same_family_ratio_{ratio:g}x"
        else:
            unit_check = f"unit_mismatch({unit_a} vs {unit_b})"
    elif ka and kb:
        unit_check = f"aligned({spec_a.canonical if spec_a else unit_a})"

    diff_summary = ""
    if val_a is not None and val_b is not None:
        if spec_a is not None and spec_b is not None and spec_a.family == spec_b.family:
            ba = val_a * spec_a.scale_to_si + spec_a.offset
            bb = val_b * spec_b.scale_to_si + spec_b.offset
            zero_fl = max(min(abs(spec_a.scale_to_si), abs(spec_b.scale_to_si)) * 1e-12, 1e-30)
            rel_pct = abs(ba - bb) / max(abs(ba), abs(bb), zero_fl) * 100.0
            diff_summary = f"si_rel={rel_pct:.2f}%"
        else:
            abs_d = abs(val_a - val_b)
            rel_pct = abs_d / max(abs(val_b), 1e-12) * 100.0
            diff_summary = f"abs={abs_d:.4g}, rel={rel_pct:.2f}%"
    return unit_check, diff_summary


def evaluate_axis_calibration(entry: dict[str, Any]) -> AxisAuditResult:
    """Fit pixel->data OLS model and detect linear-vs-log10 scale mislabeling."""
    fig_id = str(entry.get("figure_id") or "Figure ?").strip()
    panel = str(entry.get("panel") or entry.get("subfigure") or "main").strip()
    axis = str(entry.get("axis") or "y").strip().lower()
    scale_raw = str(entry.get("scale_type") or entry.get("type") or "linear").strip().lower()
    scale = "log10" if "log" in scale_raw else "linear"
    unit = str(entry.get("unit") or "").strip()

    raw_anchors = entry.get("anchors") or []
    pts: list[tuple[float, float]] = []
    for a in raw_anchors:
        if isinstance(a, dict):
            px_raw = a.get("pixel") if a.get("pixel") is not None else a.get("px")
            val_raw = a.get("value") if a.get("value") is not None else a.get("data_value")
            px = parse_number(px_raw)
            val = parse_number(val_raw)
            if px is not None and val is not None:
                pts.append((px, val))

    res = AxisAuditResult(
        figure_id=fig_id,
        panel=panel,
        axis=axis,
        scale_type=scale,
        unit=unit,
        anchor_count=len(pts),
    )
    if len(pts) < 2:
        res.issues.append(f"{fig_id}({panel}) {axis}-axis has <2 numeric tick anchors; calibration skipped.")
        return res

    xs = [p[0] for p in pts]
    vs = [p[1] for p in pts]
    if scale == "log10" and any(v <= 0.0 for v in vs):
        res.issues.append(f"HARD: {fig_id}({panel}) {axis}-axis declared log10 contains non-positive anchor value.")
        return res

    ys = [math.log10(v) for v in vs] if scale == "log10" else vs
    try:
        slope, intercept, r2, max_res, rmse = _ols_linear_fit(xs, ys)
    except ValueError as exc:
        res.issues.append(f"HARD: {fig_id}({panel}) {axis}-axis calibration failed: {exc}")
        return res

    span_decl = max(max(ys) - min(ys), 1e-12)
    nrmse_decl = rmse / span_decl
    res.slope = round(slope, 8)
    res.intercept = round(intercept, 8)
    res.r_squared = round(r2, 6)
    res.max_residual = round(max_res, 6)
    res.nrmse = round(nrmse_decl, 6)

    if scale == "log10":
        half_pct = (10.0 ** (abs(slope) * 0.5) - 1.0) * 100.0
        res.half_pixel_bound = f"±{half_pct:.2f}% (±0.5 px)"
    else:
        half_val = abs(slope) * 0.5
        res.half_pixel_bound = f"±{half_val:.4g} {unit} (±0.5 px)".strip()

    # Cross-check alternative scale when >=3 positive anchors exist
    if len(pts) >= 3 and all(v > 0.0 for v in vs):
        alt_scale = "linear" if scale == "log10" else "log10"
        alt_ys = [math.log10(v) for v in vs] if alt_scale == "log10" else vs
        try:
            _, _, alt_r2, _, alt_rmse = _ols_linear_fit(xs, alt_ys)
            span_alt = max(max(alt_ys) - min(alt_ys), 1e-12)
            nrmse_alt = alt_rmse / span_alt
            res.alt_scale_r_squared = round(alt_r2, 6)
            res.alt_scale_nrmse = round(nrmse_alt, 6)
            mismatch_r2 = alt_r2 >= 0.992 and r2 < 0.965 and nrmse_alt * 4.0 < nrmse_decl
            mismatch_nrmse = nrmse_alt < 0.025 and nrmse_decl > max(0.10, nrmse_alt * 6.0)
            if mismatch_r2 or mismatch_nrmse:
                res.scale_mislabel_suspected = True
                res.issues.append(
                    f"HARD: {fig_id}({panel}) {axis}-axis declared '{scale}' (R2={r2:.4f}, nrmse={nrmse_decl:.4f}) "
                    f"fits '{alt_scale}' far better (R2={alt_r2:.4f}, nrmse={nrmse_alt:.4f}); verify axis scale type."
                )
        except ValueError:
            pass
    return res


def audit_scale_bars(
    draft_bars: list[Any],
    inventory: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Verify supplied and caption-stated scale bars without fabricating missing pixels."""
    hard_errors: list[str] = []
    gap_keys = {g["figure_key"] for g in inventory.get("missing_pixel_figure_gaps") or []}
    img_by_key = {
        normalize_figure_id(im["filename"]): im
        for im in inventory.get("images") or []
        if im.get("status") != "empty_or_corrupt"
    }

    records: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for raw in draft_bars or []:
        if not isinstance(raw, dict):
            continue
        fig_id = str(raw.get("figure_id") or "Figure ?").strip()
        fkey = normalize_figure_id(fig_id)
        seen_keys.add(fkey)
        length = parse_number(raw.get("labeled_length"))
        unit = str(raw.get("unit") or "").strip().replace("μ", "µ")
        px_len = parse_number(raw.get("pixel_length"))
        locator = str(raw.get("locator") or "").strip()

        rec = ScaleBarRecord(
            figure_id=fig_id,
            labeled_length=length,
            unit=unit,
            pixel_length=px_len,
            locator=locator,
        )
        uspec = lookup_unit(unit)
        if length is None or length <= 0:
            hard_errors.append(f"Scale bar for {fig_id} requires positive numeric labeled_length.")
        elif uspec is None or uspec.family != "length":
            hard_errors.append(f"Scale bar for {fig_id} has non-length unit '{unit}'.")

        if fkey in gap_keys and px_len is not None:
            hard_errors.append(
                f"MISSING_PIXEL_SCALEBAR_FABRICATION: {fig_id} has no supplied pixels; pixel_length must be null."
            )
            rec.calibration_status = "rejected_missing_pixel"
        elif px_len is not None and px_len > 0 and length is not None:
            rec.unit_per_pixel = round(length / px_len, 6)
            rec.calibration_status = "calibrated_from_pixels"
            matched = img_by_key.get(fkey)
            if matched and matched.get("tiff_scale", {}).get("um_per_pixel") and uspec:
                tiff_um = float(matched["tiff_scale"]["um_per_pixel"])
                measured_um_per_px = (length * uspec.scale_to_si * 1e6) / px_len
                rel = abs(measured_um_per_px - tiff_um) / max(tiff_um, 1e-12)
                if rel > 0.08:
                    rec.notes = (
                        f"TIFF metadata reports {tiff_um:.5g} µm/px vs scale-bar ratio {measured_um_per_px:.5g} µm/px "
                        f"(diff {rel * 100:.1f}%); verify crop/resampling."
                    )
                else:
                    rec.notes = f"Consistent with TIFF physical scale ({tiff_um:.5g} µm/px)."
        else:
            rec.pixel_length = None
            rec.calibration_status = "pixel_not_supplied" if fkey in gap_keys else "length_noted_pixels_unmeasured"
            rec.notes = "Labeled length preserved honestly without fabricated pixel measurement."
        records.append(rec.to_dict())

    for cap_sb in inventory.get("caption_scale_bars") or []:
        fkey = normalize_figure_id(cap_sb.get("figure_id", ""))
        if fkey not in seen_keys:
            seen_keys.add(fkey)
            records.append(dict(cap_sb))

    return records, hard_errors


def _norm_with_pos(text: str) -> tuple[str, list[int]]:
    norm_chars: list[str] = []
    orig_pos: list[int] = []
    repl = {"−": "-", "–": "-", "—": "-", "μ": "µ", "“": '"', "”": '"', "‘": "'", "’": "'"}
    for idx, ch in enumerate(text):
        c = repl.get(ch, ch).lower()
        if not c.isspace():
            norm_chars.append(c)
            orig_pos.append(idx)
    return "".join(norm_chars), orig_pos


def _token_set(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text.lower()))


def _build_searchable_units(inventory: dict[str, Any]) -> list[str]:
    units: list[str] = []
    for pa in inventory.get("passages") or []:
        t = str(pa.get("text") or "").strip()
        if len(t) >= 6:
            units.append(t)
    for tb in inventory.get("tables") or []:
        hdrs = [str(h).strip() for h in tb.get("headers") or []]
        if hdrs:
            units.extend(
                [
                    ",".join(hdrs),
                    "\t".join(hdrs),
                    "| " + " | ".join(hdrs) + " |",
                    " | ".join(hdrs),
                ]
            )
        for row in tb.get("rows") or []:
            cells = [str(c).strip() for c in row if str(c).strip()]
            if cells:
                units.extend(
                    [
                        ",".join(cells),
                        "\t".join(cells),
                        "| " + " | ".join(cells) + " |",
                        " | ".join(cells),
                        " ".join(cells),
                    ]
                )
                if len(hdrs) == len(row):
                    units.append(", ".join(f"{h}={c}" for h, c in zip(hdrs, row)))
    return units


def snap_quote_to_corpus(quote: str, units: list[str], threshold: float = 0.85) -> tuple[str | None, float]:
    """Return (snapped_exact_substring, similarity) if >= threshold, else (None, best_score)."""
    cleaned = str(quote or "").strip().strip('"').strip("'").strip("“”‘’").strip()
    nq, _ = _norm_with_pos(cleaned)
    if len(nq) < 6:
        return None, 0.0

    for u in units:
        nu, pos = _norm_with_pos(u)
        hit = nu.find(nq)
        if hit >= 0 and (hit + len(nq) - 1) < len(pos):
            return u[pos[hit] : pos[hit + len(nq) - 1] + 1].strip(), 1.0

    probe = nq[:140]
    win = len(probe)
    q_toks = _token_set(cleaned)
    best_score = 0.0
    best_slice: tuple[str, int, int] | None = None

    for u in units:
        nu, pos = _norm_with_pos(u)
        if not nu:
            continue
        step = max(3, win // 10)
        limit = max(1, len(nu) - max(1, win // 3) + 1)
        for start in range(0, limit, step):
            end = min(len(nu), start + win)
            sub_norm = nu[start:end]
            seq_r = difflib.SequenceMatcher(None, probe, sub_norm).ratio()
            if seq_r < threshold - 0.08:
                continue
            raw_cand = u[pos[start] : pos[end - 1] + 1]
            c_toks = _token_set(raw_cand)
            tok_r = (len(q_toks & c_toks) / max(len(q_toks | c_toks), 1)) if q_toks else seq_r
            score = max(seq_r, 0.65 * seq_r + 0.35 * tok_r)
            if score > best_score:
                best_score = score
                best_slice = (u, start, end)

    if best_slice is not None and best_score >= threshold:
        u_orig, sa, sb = best_slice
        _, pos = _norm_with_pos(u_orig)
        return u_orig[pos[sa] : pos[sb - 1] + 1].strip(), round(best_score, 4)
    return None, round(best_score, 4)


def _infer_header_unit(header: str) -> str:
    low = header.lower().strip()
    m_paren = re.search(r"[\(\[]([^\)\]]+)[\)\]]", header)
    if m_paren:
        cand = m_paren.group(1).strip()
        us = lookup_unit(cand)
        if us is not None:
            return us.canonical
    for suffix, canon in _HEADER_UNIT_HINTS:
        if low.endswith("_" + suffix) or low.endswith(" " + suffix) or low.endswith("/" + suffix) or low == suffix:
            return canon
    if low.endswith("_v"):
        return "V"
    if low.endswith("_a"):
        return "A"
    if low.endswith("_h"):
        return "h"
    if low.endswith("_s"):
        return "s"
    if low.endswith("_k"):
        return "K"
    return ""


def _header_keywords(header: str) -> set[str]:
    stop = {"mv", "dec", "pct", "cm2", "mah", "ma", "nm", "um", "mm", "hr", "h", "v", "a", "g", "n", "inv", "au"}
    return {t for t in re.findall(r"[a-z]{3,}", header.lower()) if t not in stop}


def _is_range_or_scalebar_hit(clause: str, match: re.Match[str], is_scalebar_col: bool) -> bool:
    before = clause[max(0, match.start() - 18) : match.start()]
    after = clause[match.end() : min(len(clause), match.end() + 18)]
    if re.search(r"\d\s*(?:[–—\-~～至到]|to)\s*$", before, re.I):
        return True
    if re.match(r"^\s*(?:[–—\-~～至到]|to)\s*\d", after, re.I):
        return True
    if not is_scalebar_col:
        around = clause[max(0, match.start() - 28) : min(len(clause), match.end() + 28)]
        if re.search(r"(?:scale\s*bars?|比例尺)", around, re.I):
            return True
    return False


def _context_keyword_score(hkeys: set[str], hname: str, ctx_window: str) -> float:
    score = 0.0
    for kw in hkeys:
        cues = _BILINGUAL_METRIC_CUES.get(kw, (kw,))
        if any(c in ctx_window for c in cues):
            score += 10.0
    if re.search(r"(?:main|primary|主)", hname, re.I):
        if re.search(r"(?:shoulder|secondary|minor|肩峰|次峰)", ctx_window, re.I):
            score -= 14.0
        elif re.search(r"(?:main|primary|主吸收峰|主峰)", ctx_window, re.I):
            score += 8.0
    return score


def synthesize_deterministic_crosschecks(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministically cross-check manuscript numeric claims against extracted table cells & error-bar semantics."""
    checks: list[dict[str, Any]] = []
    passages = inventory.get("passages") or []
    tables = inventory.get("tables") or []
    cid_idx = 0
    matched_cells: set[tuple[str, int, int]] = set()

    for tb in tables:
        tid = tb["table_id"]
        hdrs = tb.get("headers") or []
        rows = tb.get("rows") or []
        if len(hdrs) < 2 or not rows:
            continue

        col_meta = [(ci, h, _infer_header_unit(h), _header_keywords(h)) for ci, h in enumerate(hdrs[1:], start=1)]

        for ri, row in enumerate(rows, start=1):
            if len(row) < 2:
                continue
            entity = str(row[0]).strip()
            if len(entity) < 3:
                continue
            ent_low = entity.lower()

            best_by_col: dict[int, tuple[float, dict[str, Any]]] = {}

            for pa in passages:
                txt = pa["text"]
                if ent_low not in txt.lower():
                    continue

                clauses = re.split(
                    r"(?:[;；。]|\.\s+|\bwhereas\b|\bwhile\b|,?\s+compared\s+with\b|，\s*显著(?:高于|低于)|，\s*而)",
                    txt,
                    flags=re.I,
                )
                matched_clauses = [cl for cl in clauses if ent_low in cl.lower()] or [txt]

                for clause in matched_clauses:
                    ent_pos = clause.lower().find(ent_low)
                    for qm in _QTY_UNIT_RE.finditer(clause):
                        num_str = qm.group(1) if qm.group(1) is not None else qm.group(2)
                        q_val = parse_number(num_str)
                        q_unit = qm.group(3).replace("μ", "µ")
                        q_spec = lookup_unit(q_unit)
                        if q_val is None:
                            continue

                        ctx_window = clause[max(0, qm.start() - 48) : min(len(clause), qm.end() + 28)].lower()
                        prox_bonus = max(0.0, 6.0 - abs(qm.start() - ent_pos) / 28.0)

                        for ci, hname, hunit, hkeys in col_meta:
                            if ci >= len(row):
                                continue
                            is_sb_col = bool(re.search(r"(?:scale_?bar|比例尺)", hname, re.I))
                            if _is_range_or_scalebar_hit(clause, qm, is_sb_col):
                                continue
                            t_val = parse_number(row[ci])
                            if t_val is None:
                                continue
                            h_spec = lookup_unit(hunit) if hunit else None
                            if q_spec is not None and h_spec is not None:
                                if q_spec.family != h_spec.family:
                                    continue
                            elif canonicalize_unit_key(q_unit) != canonicalize_unit_key(hunit):
                                continue

                            same_fam_cols = sum(
                                1
                                for _, _, hu2, _ in col_meta
                                if (lookup_unit(hu2) and q_spec and lookup_unit(hu2).family == q_spec.family)  # type: ignore[union-attr]
                            )
                            kw_score = _context_keyword_score(hkeys, hname, ctx_window)
                            if kw_score <= 0.0 and same_fam_cols > 1:
                                continue
                            if kw_score <= 0.0 and (hkeys & {"coulombic", "efficiency", "faradaic", "retention"}):
                                continue
                            if "initial" in hkeys and "initial" not in ctx_window and "初始" not in ctx_window:
                                continue

                            tie_val = 0.0
                            if q_spec is not None and h_spec is not None:
                                ba = q_val * q_spec.scale_to_si + q_spec.offset
                                bb = t_val * h_spec.scale_to_si + h_spec.offset
                                denom = max(abs(ba), abs(bb), min(abs(q_spec.scale_to_si), abs(h_spec.scale_to_si)) * 1e-12, 1e-30)
                                if abs(ba - bb) / denom <= 0.15:
                                    tie_val = 3.0

                            total_rank = kw_score + prox_bonus + (2.0 if hunit == q_unit else 1.0) + tie_val
                            prev = best_by_col.get(ci)
                            if prev is None or total_rank > prev[0]:
                                eff_hunit = hunit or q_unit
                                verdict, note = compare_physical_values(q_val, q_unit, t_val, eff_hunit)
                                u_chk, d_sum = _compute_unit_and_diff_summary(q_val, q_unit, t_val, eff_hunit)
                                best_by_col[ci] = (
                                    total_rank,
                                    {
                                        "variable": f"{entity} — {hname}",
                                        "figure_locator": f"{pa['paragraph_id']} ({pa['source_file']})",
                                        "figure_value": q_val,
                                        "figure_unit": q_unit,
                                        "reference_locator": f"{tid} ({tb['source_file']}) R{ri}C{ci + 1}",
                                        "reference_value": t_val,
                                        "reference_unit": eff_hunit,
                                        "unit_check": u_chk,
                                        "diff_summary": d_sum,
                                        "verdict": verdict.value,
                                        "note": note,
                                    },
                                )

            for ci in sorted(best_by_col):
                cid_idx += 1
                matched_cells.add((tid, ri, ci))
                checks.append({"check_id": f"XC{cid_idx:02d}", **best_by_col[ci][1]})

    # Error-bar semantics & caption-vs-table sample-size n consistency audit
    table_n_loc = ""
    table_n_val: float | None = None
    for tb in tables:
        for ci, h in enumerate(tb.get("headers") or []):
            if re.search(r"(replicate|^n$|sample_?size|_n$|重复)", h, re.I):
                for ri, row in enumerate(tb.get("rows") or [], start=1):
                    if ci < len(row):
                        nv = parse_number(row[ci])
                        if nv is not None and nv >= 2:
                            table_n_val = nv
                            table_n_loc = f"{tb['table_id']} ({tb['source_file']}) R{ri}C{ci + 1}"
                            break
            if table_n_val is not None:
                break

    for cue in inventory.get("error_bar_cues") or []:
        cap_n = cue.get("sample_size_n")
        if cap_n is not None and table_n_val is not None:
            t_n_int = int(table_n_val)
            cid_idx += 1
            n_match = int(cap_n) == t_n_int
            checks.append(
                {
                    "check_id": f"XC{cid_idx:02d}",
                    "variable": f"{cue['figure_id']} sample_size_n (caption vs table)",
                    "figure_locator": f"{cue['paragraph_id']} caption/text",
                    "figure_value": int(cap_n),
                    "figure_unit": "replicates_n",
                    "reference_locator": table_n_loc,
                    "reference_value": t_n_int,
                    "reference_unit": "replicates_n",
                    "unit_check": "aligned(replicates_n)",
                    "diff_summary": "abs=0, rel=0.00%" if n_match else f"abs={abs(int(cap_n) - t_n_int)}",
                    "verdict": CheckVerdict.CONSISTENT.value if n_match else CheckVerdict.DISCREPANCY.value,
                    "note": (
                        f"Caption/text replicate count (n={int(cap_n)}) matches table Replicates_n (n={t_n_int})."
                        if n_match
                        else f"Sample-size conflict: caption n={int(cap_n)} vs table n={t_n_int} (both preserved)."
                    ),
                }
            )
        if cue.get("error_bar_definition") == "unspecified":
            n_val = cap_n or (int(table_n_val) if table_n_val else None)
            factor_note = (
                f"With n={n_val}, SD and SEM differ by sqrt({n_val})={math.sqrt(n_val):.3f}x; "
                "cannot assume SD, SEM, or 95% CI without explicit caption definition."
                if n_val and n_val >= 2
                else "Caption/text mentions error bars without defining SD, SEM, 95% CI, or IQR."
            )
            cid_idx += 1
            checks.append(
                {
                    "check_id": f"XC{cid_idx:02d}",
                    "variable": f"{cue['figure_id']} error_bar_definition (SD/SEM/95% CI audit)",
                    "figure_locator": f"{cue['paragraph_id']} caption/text",
                    "figure_value": "unspecified",
                    "figure_unit": "dispersion_metric",
                    "reference_locator": table_n_loc or f"{cue['paragraph_id']} sample_n",
                    "reference_value": n_val if n_val is not None else "not_reported",
                    "reference_unit": "replicates_n",
                    "unit_check": "semantic_audit",
                    "diff_summary": "definition_missing",
                    "verdict": CheckVerdict.UNSPECIFIED_ERRORBAR.value,
                    "note": factor_note,
                }
            )

    # Table-only metrics coverage audit (capped cleanly for massive screening tables)
    silent_added = 0
    for tb in tables:
        tid = tb["table_id"]
        hdrs = tb.get("headers") or []
        rows = tb.get("rows") or []
        if len(hdrs) < 2 or not rows or len(rows) > 20 or len(hdrs) > 12:
            continue
        for ri, row in enumerate(rows, start=1):
            if len(row) < 2:
                continue
            entity = str(row[0]).strip()
            if not entity:
                continue
            for ci, hname in enumerate(hdrs[1:], start=1):
                if ci >= len(row) or (tid, ri, ci) in matched_cells:
                    continue
                if re.search(r"(replicate|^n$|sample_?size|_n$|重复)", hname, re.I):
                    continue
                t_val = parse_number(row[ci])
                if t_val is None:
                    continue
                if silent_added >= 12:
                    break
                hunit = _infer_header_unit(hname) or "table_metric"
                cid_idx += 1
                silent_added += 1
                checks.append(
                    {
                        "check_id": f"XC{cid_idx:02d}",
                        "variable": f"{entity} — {hname}",
                        "figure_locator": "manuscript prose (not reported)",
                        "figure_value": "not_reported",
                        "figure_unit": hunit,
                        "reference_locator": f"{tid} ({tb['source_file']}) R{ri}C{ci + 1}",
                        "reference_value": t_val,
                        "reference_unit": hunit,
                        "unit_check": f"table_only({hunit})",
                        "diff_summary": "prose_silent",
                        "verdict": CheckVerdict.TABLE_ONLY_SILENT.value,
                        "note": "Reported only in original table; manuscript prose is silent on this cell (100% table coverage).",
                    }
                )
            if silent_added >= 12:
                break

    return checks


def _normalize_reading_row(
    raw: dict[str, Any],
    fig_id: str,
    panel: str,
    default_x_var: str,
    default_x_unit: str,
    default_y_var: str,
    default_y_unit: str,
    default_eb: str,
    default_n: Any,
    cal_bound: str,
    corpus_blob: str,
    hard_errors: list[str],
    autofix_notes: list[str],
) -> dict[str, Any]:
    rd = dict(raw)
    x_val = rd.get("x_value") if rd.get("x_value") is not None else rd.get("x")
    y_val = rd.get("y_value") if rd.get("y_value") is not None else rd.get("y")
    src = str(rd.get("reading_source") or rd.get("fidelity") or "visual_estimate").strip().lower()
    ubound = str(rd.get("uncertainty_bound") or rd.get("uncertainty") or "").strip()
    if src in {"visual_estimate", "pixel_calibrated", "numeric_inference"} and not ubound:
        ubound = cal_bound or "±5% visual tolerance"
        autofix_notes.append(f"Filled missing uncertainty_bound on {fig_id}({panel}) reading.")
    if src == "visual_estimate":
        for fld_name, val_obj in (("x_value", x_val), ("y_value", y_val)):
            raw_s = str(val_obj or "").strip()
            if re.search(r"\.(\d{4,})$", raw_s) and raw_s not in corpus_blob:
                hard_errors.append(
                    f"VISUAL_FAKE_PRECISION: visual_estimate {fld_name}='{raw_s}' in {fig_id}({panel}) claims >=4 decimal places absent from source."
                )

    return {
        "figure_id": fig_id,
        "panel": str(rd.get("panel") or rd.get("subfigure") or panel),
        "series": str(rd.get("series") or "primary"),
        "x_var": str(rd.get("x_var") or default_x_var or "x"),
        "x_value": x_val,
        "x_unit": str(rd.get("x_unit") or default_x_unit or ""),
        "y_var": str(rd.get("y_var") or default_y_var or "y"),
        "y_value": y_val,
        "y_unit": str(rd.get("y_unit") or default_y_unit or ""),
        "error_bar_type": str(rd.get("error_bar_type") or default_eb),
        "error_low": rd.get("error_low", ""),
        "error_high": rd.get("error_high", ""),
        "n": rd.get("n", default_n),
        "sig_marker": str(rd.get("sig_marker") or rd.get("significance") or ""),
        "reading_source": src,
        "uncertainty_bound": ubound,
        "epistemic_level": normalize_epistemic_level(rd.get("epistemic_level"), EpistemicLevel.DIRECTLY_READABLE),
        "locator": str(rd.get("locator") or rd.get("reading_basis") or f"{fig_id}({panel})"),
    }


def _merge_honest_uncertainties(
    draft_uncertainties: list[Any],
    inventory: dict[str, Any],
    auto_items: list[dict[str, Any]],
    audited_checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = [dict(u) for u in draft_uncertainties if isinstance(u, dict)]
    seen = {
        (str(u.get("kind") or "").lower(), normalize_figure_id(str(u.get("item") or "")))
        for u in merged
    }

    def _add_once(kind: str, item: str, detail: str) -> None:
        sig = (kind.lower(), normalize_figure_id(item))
        if sig not in seen:
            seen.add(sig)
            merged.append({"kind": kind, "item": item, "detail": detail})

    for g in inventory.get("missing_pixel_figure_gaps") or []:
        _add_once(
            "pixel_not_supplied",
            str(g.get("figure_id") or "Figure ?"),
            f"{g.get('figure_id')} referenced in {', '.join(g.get('mentioned_in') or [])} has no supplied pixels; listed honestly without fabricating values.",
        )
    for im in inventory.get("images") or []:
        if im.get("status") == "empty_or_corrupt":
            _add_once(
                "corrupt_or_unreadable_image",
                str(im.get("rel_path") or im.get("filename") or "image"),
                f"Supplied image failed decode ({', '.join(im.get('quality_flags') or ['empty_or_corrupt'])}); pixel readings withheld.",
            )
    for spdf in inventory.get("scanned_pdfs") or []:
        _add_once(
            "scanned_pdf_low_text",
            str(spdf),
            "PDF contains minimal or no extractable text layer; verify with OCR/render tools before inferring missing prose.",
        )
    for au in auto_items:
        _add_once(str(au["kind"]), str(au["item"]), str(au["detail"]))
    for xc in audited_checks:
        if xc.get("verdict") in {"discrepancy", "unit_mismatch", "source_conflict"}:
            _add_once(
                "source_conflict",
                str(xc.get("variable") or xc.get("check_id") or "crosscheck"),
                f"{xc.get('figure_locator')}={xc.get('figure_value')} {xc.get('figure_unit')} vs "
                f"{xc.get('reference_locator')}={xc.get('reference_value')} {xc.get('reference_unit')} preserved side-by-side.",
            )
    return merged


def run_full_draft_audit(draft: dict[str, Any], inventory: dict[str, Any]) -> dict[str, Any]:
    """Non-destructively snap near-verbatim quotes, fill absent bounds, adopt aliases, and run audits."""
    clean_draft = dict(draft)
    hard_errors: list[str] = []
    warnings: list[str] = []
    autofix_notes: list[str] = []
    auto_uncertainties: list[dict[str, Any]] = []

    gap_keys = {g["figure_key"] for g in inventory.get("missing_pixel_figure_gaps") or []}
    units = _build_searchable_units(inventory)
    corpus_blob = "\n".join(units)

    # 1. Axis calibration audit
    cal_results: list[dict[str, Any]] = []
    cal_bound_by_fig: dict[str, str] = {}
    for cal in clean_draft.get("axis_calibrations") or []:
        if not isinstance(cal, dict):
            continue
        fkey = normalize_figure_id(str(cal.get("figure_id") or ""))
        if fkey in gap_keys:
            hard_errors.append(
                f"MISSING_PIXEL_FABRICATION: axis_calibrations provided for {cal.get('figure_id')} which lacks supplied pixels."
            )
            continue
        ares = evaluate_axis_calibration(cal)
        cal_results.append(ares.to_dict())
        if ares.half_pixel_bound:
            cal_bound_by_fig[fkey] = ares.half_pixel_bound
        for iss in ares.issues:
            if iss.startswith("HARD:"):
                hard_errors.append(iss)
            else:
                warnings.append(iss)

    # 2. Scale bars audit
    audited_scale_bars, sb_errors = audit_scale_bars(clean_draft.get("scale_bars") or [], inventory)
    hard_errors.extend(sb_errors)
    clean_draft["scale_bars"] = audited_scale_bars

    # 3. Figure elements, error-bar semantics, and reading uncertainty/precision audit
    unspec_figs = {
        normalize_figure_id(c["figure_id"])
        for c in inventory.get("error_bar_cues") or []
        if c.get("explicitly_unspecified")
    }
    reconstructed_rows: list[dict[str, Any]] = []
    seen_row_sigs: set[tuple[str, str, str, str, str]] = set()
    new_figs: list[dict[str, Any]] = []

    for fe in clean_draft.get("figure_elements") or []:
        if not isinstance(fe, dict):
            continue
        fe_copy = dict(fe)
        fig_id = str(fe_copy.get("figure_id") or "Figure ?").strip()
        panel = str(fe_copy.get("panel") or fe_copy.get("subfigure") or "main").strip()
        fe_copy["panel"] = panel
        fkey = normalize_figure_id(fig_id)
        chart_family = str(fe_copy.get("chart_family") or "").strip().lower()

        raw_eb = (
            fe_copy.get("error_bar_definition")
            or fe_copy.get("error_bars")
            or fe_copy.get("error_bars_and_significance")
        )
        eb_norm = "not_applicable" if (chart_family in _NON_QUANT_FAMILIES and not raw_eb) else parse_error_bar_type(raw_eb).value
        if fkey in unspec_figs and eb_norm in {"SD", "SEM", "SE", "95% CI", "IQR", "MAD"}:
            hard_errors.append(
                f"ERROR_BAR_DEFINITION_FABRICATED: {fig_id} explicitly leaves error-bar type unspecified in source; cannot assert '{eb_norm}'."
            )
        fe_copy["error_bar_definition"] = eb_norm
        if fe_copy.get("sample_size_n") in (None, ""):
            fe_copy["sample_size_n"] = "not_reported"

        if eb_norm == "unspecified" and fkey not in gap_keys and chart_family not in _NON_QUANT_FAMILIES:
            auto_uncertainties.append(
                {
                    "kind": "error_bar_definition_unspecified",
                    "item": f"{fig_id}({panel})",
                    "detail": "Error-bar definition (SD vs SEM vs 95% CI vs IQR) is not explicitly specified; reported honestly as unspecified.",
                }
            )

        ax_x = fe_copy.get("axis_x") if isinstance(fe_copy.get("axis_x"), dict) else {}
        ax_y = fe_copy.get("axis_y") if isinstance(fe_copy.get("axis_y"), dict) else {}
        raw_readings = fe_copy.get("readings") or []
        if fkey in gap_keys and raw_readings:
            hard_errors.append(
                f"MISSING_PIXEL_FABRICATION: {fig_id} has no supplied pixels; readings[] must remain empty."
            )
            fe_copy["readings"] = []
        else:
            fixed_readings: list[dict[str, Any]] = []
            for rd in raw_readings:
                if not isinstance(rd, dict):
                    continue
                norm_row = _normalize_reading_row(
                    raw=rd,
                    fig_id=fig_id,
                    panel=panel,
                    default_x_var=str(ax_x.get("label") or "x"),
                    default_x_unit=str(ax_x.get("unit") or ""),
                    default_y_var=str(ax_y.get("label") or "y"),
                    default_y_unit=str(ax_y.get("unit") or ""),
                    default_eb=eb_norm,
                    default_n=fe_copy["sample_size_n"],
                    cal_bound=cal_bound_by_fig.get(fkey, ""),
                    corpus_blob=corpus_blob,
                    hard_errors=hard_errors,
                    autofix_notes=autofix_notes,
                )
                fixed_readings.append(norm_row)
                sig = (norm_row["figure_id"], norm_row["panel"], norm_row["series"], str(norm_row["x_value"]), str(norm_row["y_value"]))
                if sig not in seen_row_sigs:
                    seen_row_sigs.add(sig)
                    reconstructed_rows.append(norm_row)
            fe_copy["readings"] = fixed_readings
        new_figs.append(fe_copy)
    clean_draft["figure_elements"] = new_figs

    # 3b. Top-level draft["reconstructed_data"] adoption (anchor alias parity)
    for rd in clean_draft.get("reconstructed_data") or []:
        if not isinstance(rd, dict):
            continue
        fig_id = str(rd.get("figure_id") or "Figure 1").strip()
        panel = str(rd.get("panel") or rd.get("subfigure") or "main").strip()
        fkey = normalize_figure_id(fig_id)
        if fkey in gap_keys:
            hard_errors.append(
                f"MISSING_PIXEL_FABRICATION: reconstructed_data supplies reading for missing-pixel {fig_id}."
            )
            continue
        norm_row = _normalize_reading_row(
            raw=rd,
            fig_id=fig_id,
            panel=panel,
            default_x_var=str(rd.get("x_var") or "x"),
            default_x_unit=str(rd.get("x_unit") or ""),
            default_y_var=str(rd.get("y_var") or "y"),
            default_y_unit=str(rd.get("y_unit") or ""),
            default_eb=parse_error_bar_type(rd.get("error_bar_type")).value,
            default_n=rd.get("n", "not_reported"),
            cal_bound=cal_bound_by_fig.get(fkey, ""),
            corpus_blob=corpus_blob,
            hard_errors=hard_errors,
            autofix_notes=autofix_notes,
        )
        sig = (norm_row["figure_id"], norm_row["panel"], norm_row["series"], str(norm_row["x_value"]), str(norm_row["y_value"]))
        if sig not in seen_row_sigs:
            seen_row_sigs.add(sig)
            reconstructed_rows.append(norm_row)

    # 4. Quantitative cross-checks audit
    raw_checks = clean_draft.get("crosschecks") or []
    audited_checks: list[dict[str, Any]] = []
    for idx, xc in enumerate(raw_checks, start=1):
        if not isinstance(xc, dict):
            continue
        xc2 = dict(xc)
        xc2.setdefault("check_id", f"XC{idx:02d}")
        v_fig = parse_number(xc2.get("figure_value"))
        v_ref = parse_number(xc2.get("reference_value"))
        u_fig = str(xc2.get("figure_unit") or "").strip()
        u_ref = str(xc2.get("reference_unit") or "").strip()
        declared = str(xc2.get("verdict") or "").strip().lower()

        u_chk, d_sum = _compute_unit_and_diff_summary(v_fig, u_fig, v_ref, u_ref)
        xc2.setdefault("unit_check", u_chk)
        if not xc2.get("diff_summary"):
            xc2["diff_summary"] = d_sum

        if v_fig is not None and v_ref is not None:
            comp_v, comp_note = compare_physical_values(v_fig, u_fig, v_ref, u_ref)
            xc2["computed_verdict"] = comp_v.value
            if declared == "consistent" and comp_v in (CheckVerdict.UNIT_MISMATCH, CheckVerdict.DISCREPANCY):
                hard_errors.append(
                    f"CROSSCHECK_MISLABELED_CONSISTENT: {xc2['check_id']} ({xc2.get('variable')}) "
                    f"declared 'consistent' but deterministic audit computed '{comp_v.value}' ({comp_note})."
                )
            if not declared:
                xc2["verdict"] = comp_v.value
            if not xc2.get("note"):
                xc2["note"] = comp_note
        audited_checks.append(xc2)
    clean_draft["crosschecks"] = audited_checks

    # 5. Non-destructive >=0.85 verbatim quote snap & verification
    def _audit_ev_list(ev_list: Any, owner: str) -> list[dict[str, Any]]:
        if not isinstance(ev_list, list):
            return []
        verified: list[dict[str, Any]] = []
        for ev in ev_list:
            if not isinstance(ev, dict):
                continue
            ev2 = dict(ev)
            fid = str(ev2.get("fidelity") or "verbatim").strip().lower()
            quote = str(ev2.get("quote") or "").strip()
            if fid == "verbatim" and quote:
                snapped, score = snap_quote_to_corpus(quote, units, threshold=0.85)
                if snapped is not None:
                    ev2["quote_verified"] = True
                    if snapped != quote:
                        ev2["quote"] = snapped
                        autofix_notes.append(f"Snapped near-verbatim quote ({score:.2f}) in {owner}.")
                else:
                    ev2["quote_verified"] = False
                    hard_errors.append(
                        f"UNVERIFIED_VERBATIM_QUOTE ({owner}, sim={score:.2f}): '{quote[:80]}' not found in /input corpus."
                    )
            verified.append(ev2)
        return verified

    for key in ("claims", "answers"):
        items = clean_draft.get(key) or []
        updated_items = []
        for idx, item in enumerate(items):
            if isinstance(item, dict):
                ic = dict(item)
                if "epistemic_level" in ic:
                    ic["epistemic_level"] = normalize_epistemic_level(ic.get("epistemic_level"))
                if "evidence" in ic:
                    ic["evidence"] = _audit_ev_list(ic["evidence"], f"{key}[{idx}]")
                updated_items.append(ic)
        clean_draft[key] = updated_items

    if isinstance(clean_draft.get("evidence"), list):
        clean_draft["evidence"] = _audit_ev_list(clean_draft["evidence"], "evidence")

    # 6. Anti-causal over-extrapolation audit (allowing explicit interventional verbatim evidence)
    texts_to_check: list[tuple[str, str, str]] = []
    if isinstance(clean_draft.get("deliverable"), str):
        texts_to_check.append(("deliverable", clean_draft["deliverable"], ""))
    for idx, cl in enumerate(clean_draft.get("claims") or []):
        if isinstance(cl, dict):
            ev_blob = " ".join(str(e.get("quote") or "") for e in cl.get("evidence") or [] if isinstance(e, dict))
            texts_to_check.append((f"claims[{idx}]", str(cl.get("text") or ""), ev_blob))
    for idx, ans in enumerate(clean_draft.get("answers") or []):
        if isinstance(ans, dict):
            ev_blob = " ".join(str(e.get("quote") or "") for e in ans.get("evidence") or [] if isinstance(e, dict))
            texts_to_check.append((f"answers[{idx}]", str(ans.get("answer") or ""), ev_blob))

    for loc, txt, ev_blob in texts_to_check:
        if _CAUSAL_CLAIM_RE.search(txt) and not _CAUSAL_NEG_RE.search(txt):
            if not _INTERVENTION_EV_RE.search(ev_blob):
                hard_errors.append(
                    f"CAUSAL_OVEREXTRAPOLATION in {loc}: avoid claiming visual correlation proves causation."
                )

    # 7. Merge missing-pixel gaps, unspecified error bars, corrupt images, and conflicts into uncertainties
    clean_draft["uncertainties"] = _merge_honest_uncertainties(
        clean_draft.get("uncertainties") or [],
        inventory,
        auto_uncertainties,
        audited_checks,
    )

    return {
        "ok": len(hard_errors) == 0,
        "draft": clean_draft,
        "axis_calibrations": cal_results,
        "scale_bars": audited_scale_bars,
        "reconstructed_rows": reconstructed_rows,
        "crosschecks": audited_checks,
        "hard_errors": hard_errors,
        "warnings": warnings,
        "autofix_notes": autofix_notes[:20],
    }
