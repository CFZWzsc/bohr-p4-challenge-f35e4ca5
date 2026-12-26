"""Deterministic OLS axis metrology, scale-bar math, and SI unit conversion."""

from __future__ import annotations

import math
import re
from statistics import fmean
from typing import Any, NamedTuple

from .domain_types import AxisAnchor, CalibrationOutcome, ScaleBarOutcome

_FLOAT_HEAD = re.compile(r"^[~≈]?\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)")


class LinearFitStats(NamedTuple):
    slope: float
    intercept: float
    max_abs_residual: float
    rmse: float
    nrmse: float
    r_squared: float


class UnitSpec(NamedTuple):
    family: str
    to_si: float
    offset: float = 0.0


def coerce_real(raw: Any) -> float | None:
    match raw:
        case bool() | None:
            return None
        case int() | float() as num:
            val = float(num)
            return val if math.isfinite(val) else None
        case _:
            cleaned = str(raw).strip().replace(",", "").replace("−", "-")
            if hit := _FLOAT_HEAD.match(cleaned):
                try:
                    val = float(hit.group(1))
                    return val if math.isfinite(val) else None
                except ValueError:
                    return None
            return None


def compute_ols(xs: tuple[float, ...], ys: tuple[float, ...]) -> LinearFitStats:
    mx, my = fmean(xs), fmean(ys)
    dx = tuple(x - mx for x in xs)
    dy = tuple(y - my for y in ys)
    sxx = sum(a * a for a in dx)
    if sxx <= 0.0:
        raise ValueError("Anchor pixel positions collapse to a single coordinate")
    slope = sum(a * b for a, b in zip(dx, dy)) / sxx
    intercept = my - slope * mx
    residuals = tuple(abs(y - (slope * x + intercept)) for x, y in zip(xs, ys))
    sse = sum(r * r for r in residuals)
    syy = sum(b * b for b in dy)
    rmse = math.sqrt(sse / len(xs))
    span = max(ys) - min(ys)
    r2 = 1.0 - (sse / syy) if syy > 0.0 else 1.0
    return LinearFitStats(
        slope=slope,
        intercept=intercept,
        max_abs_residual=max(residuals),
        rmse=rmse,
        nrmse=(rmse / span) if span > 0.0 else 0.0,
        r_squared=r2,
    )


class UnitConverter:
    """Canonical physical unit family resolver supporting affine temperature and SI scaling."""

    _REGISTRY: dict[str, UnitSpec] = {
        # Voltage
        "v": UnitSpec("voltage", 1.0),
        "mv": UnitSpec("voltage", 1e-3),
        "uv": UnitSpec("voltage", 1e-6),
        "µv": UnitSpec("voltage", 1e-6),
        "kv": UnitSpec("voltage", 1e3),
        # Current & current density
        "a": UnitSpec("current", 1.0),
        "ma": UnitSpec("current", 1e-3),
        "ua": UnitSpec("current", 1e-6),
        "µa": UnitSpec("current", 1e-6),
        "a/cm2": UnitSpec("current_density", 1.0),
        "a cm-2": UnitSpec("current_density", 1.0),
        "ma/cm2": UnitSpec("current_density", 1e-3),
        "ma cm-2": UnitSpec("current_density", 1e-3),
        "ua/cm2": UnitSpec("current_density", 1e-6),
        "µa/cm2": UnitSpec("current_density", 1e-6),
        # Length & wavelength
        "m": UnitSpec("length", 1.0),
        "cm": UnitSpec("length", 1e-2),
        "mm": UnitSpec("length", 1e-3),
        "um": UnitSpec("length", 1e-6),
        "µm": UnitSpec("length", 1e-6),
        "nm": UnitSpec("length", 1e-9),
        "pm": UnitSpec("length", 1e-12),
        "a0": UnitSpec("length", 1e-10),
        # Time & inverse time
        "s": UnitSpec("time", 1.0),
        "ms": UnitSpec("time", 1e-3),
        "us": UnitSpec("time", 1e-6),
        "µs": UnitSpec("time", 1e-6),
        "min": UnitSpec("time", 60.0),
        "h": UnitSpec("time", 3600.0),
        "hr": UnitSpec("time", 3600.0),
        "s-1": UnitSpec("rate", 1.0),
        "s^-1": UnitSpec("rate", 1.0),
        "min-1": UnitSpec("rate", 1.0 / 60.0),
        "min^-1": UnitSpec("rate", 1.0 / 60.0),
        "h-1": UnitSpec("rate", 1.0 / 3600.0),
        "h^-1": UnitSpec("rate", 1.0 / 3600.0),
        # Mass
        "g": UnitSpec("mass", 1.0),
        "mg": UnitSpec("mass", 1e-3),
        "ug": UnitSpec("mass", 1e-6),
        "µg": UnitSpec("mass", 1e-6),
        "kg": UnitSpec("mass", 1e3),
        # Concentration
        "mol/l": UnitSpec("molarity", 1.0),
        "molar": UnitSpec("molarity", 1.0),
        "mmol/l": UnitSpec("molarity", 1e-3),
        "mm/l": UnitSpec("molarity", 1e-3),
        "umol/l": UnitSpec("molarity", 1e-6),
        "µmol/l": UnitSpec("molarity", 1e-6),
        # Thermoelectric / transport / electrochemistry
        "s/cm": UnitSpec("conductivity", 100.0),
        "s cm-1": UnitSpec("conductivity", 100.0),
        "ms/cm": UnitSpec("conductivity", 0.1),
        "ms cm-1": UnitSpec("conductivity", 0.1),
        "s/m": UnitSpec("conductivity", 1.0),
        "uv/k": UnitSpec("seebeck", 1e-6),
        "µv/k": UnitSpec("seebeck", 1e-6),
        "mv/k": UnitSpec("seebeck", 1e-3),
        "v/k": UnitSpec("seebeck", 1.0),
        "mv/dec": UnitSpec("tafel_slope", 1e-3),
        "v/dec": UnitSpec("tafel_slope", 1.0),
        "w/(m·k)": UnitSpec("thermal_cond", 1.0),
        "w/mk": UnitSpec("thermal_cond", 1.0),
        "w m-1 k-1": UnitSpec("thermal_cond", 1.0),
        "mw/(m·k)": UnitSpec("thermal_cond", 1e-3),
        "cm2/(v·s)": UnitSpec("mobility", 1e-4),
        "cm2 v-1 s-1": UnitSpec("mobility", 1e-4),
        "m2/(v·s)": UnitSpec("mobility", 1.0),
        "ohm": UnitSpec("resistance", 1.0),
        "ω": UnitSpec("resistance", 1.0),
        "kohm": UnitSpec("resistance", 1e3),
        "kω": UnitSpec("resistance", 1e3),
        "mohm": UnitSpec("resistance", 1e-3),
        "mω": UnitSpec("resistance", 1e-3),
        "k": UnitSpec("temperature", 1.0, 0.0),
        "°c": UnitSpec("temperature", 1.0, 273.15),
        "c": UnitSpec("temperature", 1.0, 273.15),
        "%": UnitSpec("percent", 1.0),
        "pct": UnitSpec("percent", 1.0),
        "zt": UnitSpec("dimensionless_zt", 1.0),
        "dimensionless": UnitSpec("dimensionless_zt", 1.0),
        "a.u.": UnitSpec("arbitrary", 1.0),
        "au": UnitSpec("arbitrary", 1.0),
    }

    @classmethod
    def canonicalize(cls, unit: str) -> str:
        s = str(unit or "").strip().lower()
        for src, dst in (("²", "2"), ("⁻²", "-2"), ("⁻¹", "-1"), ("μ", "µ"), ("Ω", "ω"), ("·", " "), ("*", " ")):
            s = s.replace(src, dst)
        return re.sub(r"\s+", " ", s)

    @classmethod
    def compare(
        cls,
        left_val: float | None,
        left_unit: str,
        right_val: float | None,
        right_unit: str,
    ) -> dict[str, Any]:
        lk, rk = cls.canonicalize(left_unit), cls.canonicalize(right_unit)
        if not lk or not rk or lk == rk:
            rel_pct = None
            abs_diff = None
            if left_val is not None and right_val is not None:
                abs_diff = abs(left_val - right_val)
                rel_pct = abs_diff / max(abs(right_val), 1e-12) * 100.0
            return {
                "relation": "same_or_unparsed",
                "compatible": True,
                "converted_rel_pct": rel_pct,
                "abs_diff": abs_diff,
            }

        lspec, rspec = cls._REGISTRY.get(lk), cls._REGISTRY.get(rk)
        if lspec is None or rspec is None or lspec.family != rspec.family:
            return {
                "relation": f"unit_mismatch ({left_unit} vs {right_unit})",
                "compatible": False,
                "converted_rel_pct": None,
                "abs_diff": None,
            }

        rel_pct = None
        abs_diff = None
        if left_val is not None and right_val is not None:
            l_si = left_val * lspec.to_si + lspec.offset
            r_si = right_val * rspec.to_si + rspec.offset
            abs_diff = abs(l_si - r_si)
            rel_pct = abs_diff / max(abs(r_si), 1e-12) * 100.0
        ratio = lspec.to_si / rspec.to_si
        return {
            "relation": f"same_family:{lspec.family}(ratio={ratio:g}x)",
            "compatible": True,
            "converted_rel_pct": rel_pct,
            "abs_diff": abs_diff,
        }


class AxisSolver:
    """Fits pixel-to-data axis calibration and traps linear/log10 scale misdeclarations."""

    @staticmethod
    def _normalize_scale(raw: Any) -> str:
        token = str(raw or "linear").strip().lower()
        match token:
            case "log" | "logarithmic" | "log_10" | "log10":
                return "log10"
            case "linear" | "lin":
                return "linear"
            case "not_applicable" | "na" | "n/a":
                return "not_applicable"
            case _:
                return token

    @classmethod
    def solve(cls, raw_entry: dict[str, Any]) -> CalibrationOutcome:
        fig_id = str(raw_entry.get("figure_id") or "Figure 1")
        panel = str(raw_entry.get("panel") or raw_entry.get("subfigure") or "main")
        axis_name = str(raw_entry.get("axis") or "y")
        declared = cls._normalize_scale(raw_entry.get("scale_type"))
        unit = str(raw_entry.get("unit") or "unspecified")

        anchors: list[AxisAnchor] = []
        for item in raw_entry.get("anchors") or ():
            if not isinstance(item, dict):
                continue
            px = coerce_real(item["pixel"] if "pixel" in item else item.get("px"))
            dv = coerce_real(item["value"] if "value" in item else item.get("data_value"))
            if px is not None and dv is not None:
                anchors.append(AxisAnchor(pixel=px, value=dv))

        if declared == "not_applicable":
            return CalibrationOutcome(
                figure_id=fig_id,
                panel=panel,
                axis=axis_name,
                declared_scale=declared,
                unit=unit,
                anchors=tuple(anchors),
                ok=True,
                warnings=("non_quantitative_axis_not_applicable",),
            )

        if len(anchors) < 2:
            return CalibrationOutcome(
                figure_id=fig_id,
                panel=panel,
                axis=axis_name,
                declared_scale=declared,
                unit=unit,
                anchors=tuple(anchors),
                ok=False,
                warnings=("insufficient_anchors_for_calibration (<2)",),
            )

        pxs = tuple(a.pixel for a in anchors)
        vals = tuple(a.value for a in anchors)

        if declared == "log10" and any(v <= 0.0 for v in vals):
            return CalibrationOutcome(
                figure_id=fig_id,
                panel=panel,
                axis=axis_name,
                declared_scale=declared,
                unit=unit,
                anchors=tuple(anchors),
                ok=False,
                blocking_issues=(
                    f"log_axis_nonpositive_anchor: {fig_id}({panel}) {axis_name} contains non-positive value for log10 scale",
                ),
            )

        try:
            lin_stats = compute_ols(pxs, vals)
        except ValueError as exc:
            return CalibrationOutcome(
                figure_id=fig_id,
                panel=panel,
                axis=axis_name,
                declared_scale=declared,
                unit=unit,
                anchors=tuple(anchors),
                ok=False,
                blocking_issues=(f"degenerate_axis_anchors: {exc}",),
            )

        log_stats: LinearFitStats | None = None
        if all(v > 0.0 for v in vals):
            try:
                log_stats = compute_ols(pxs, tuple(math.log10(v) for v in vals))
            except ValueError:
                log_stats = None

        active = log_stats if (declared == "log10" and log_stats is not None) else lin_stats
        if declared == "log10":
            rel_pct = (10.0 ** (0.5 * abs(active.slope)) - 1.0) * 100.0
            half_u = f"±{rel_pct:.2f}% (log10 decade/px={abs(active.slope):.5f})"
        else:
            half_u = f"±{0.5 * abs(active.slope):.4g} {unit}".strip()

        issues: list[str] = []
        diag: dict[str, float] = {}
        if len(anchors) >= 3 and log_stats is not None:
            diag = {
                "linear_nrmse": round(lin_stats.nrmse, 6),
                "log10_nrmse": round(log_stats.nrmse, 6),
            }
            match declared:
                case "linear" if log_stats.nrmse < 0.025 and lin_stats.nrmse > max(0.10, log_stats.nrmse * 6.0):
                    issues.append(
                        f"scale_mismatch_log_declared_linear: {fig_id}({panel}) {axis_name} fits log10 "
                        f"(nrmse={log_stats.nrmse:.4f}) vastly better than linear (nrmse={lin_stats.nrmse:.4f})"
                    )
                case "log10" if lin_stats.nrmse < 0.025 and log_stats.nrmse > max(0.10, lin_stats.nrmse * 6.0):
                    issues.append(
                        f"scale_mismatch_linear_declared_log: {fig_id}({panel}) {axis_name} fits linear "
                        f"(nrmse={lin_stats.nrmse:.4f}) vastly better than log10 (nrmse={log_stats.nrmse:.4f})"
                    )
                case _:
                    pass

        return CalibrationOutcome(
            figure_id=fig_id,
            panel=panel,
            axis=axis_name,
            declared_scale=declared,
            unit=unit,
            anchors=tuple(anchors),
            ok=(len(issues) == 0),
            slope_per_px=round(active.slope, 8),
            intercept=round(active.intercept, 8),
            max_abs_residual=round(active.max_abs_residual, 6),
            rmse=round(active.rmse, 6),
            r_squared=round(active.r_squared, 6),
            half_pixel_uncertainty=half_u,
            scale_diagnostics=diag,
            blocking_issues=tuple(issues),
        )


class ScaleBarSolver:
    """Audits microscopy scale-bar pixel-to-physical conversion factors."""

    @staticmethod
    def solve(raw_entry: dict[str, Any]) -> ScaleBarOutcome:
        fig_id = str(raw_entry.get("figure_id") or "Figure 1")
        labeled = coerce_real(raw_entry.get("labeled_length"))
        px_len = coerce_real(raw_entry.get("pixel_length"))
        unit = str(raw_entry.get("unit") or "").strip()

        if labeled is None or labeled <= 0.0 or not unit:
            return ScaleBarOutcome(
                figure_id=fig_id,
                labeled_length=labeled,
                pixel_length=px_len,
                unit=unit or "unspecified",
                conversion_factor=None,
                conversion_unit="",
                ok=False,
                warnings=("scale_bar_unlabeled: missing positive physical length or unit; conversion withheld",),
            )
        if px_len is None or px_len <= 0.0:
            return ScaleBarOutcome(
                figure_id=fig_id,
                labeled_length=labeled,
                pixel_length=px_len,
                unit=unit,
                conversion_factor=None,
                conversion_unit="",
                ok=False,
                warnings=("scale_bar_pixel_length_missing: pixel span absent; conversion withheld",),
            )
        return ScaleBarOutcome(
            figure_id=fig_id,
            labeled_length=labeled,
            pixel_length=px_len,
            unit=unit,
            conversion_factor=round(labeled / px_len, 8),
            conversion_unit=f"{unit}/px",
            ok=True,
        )
