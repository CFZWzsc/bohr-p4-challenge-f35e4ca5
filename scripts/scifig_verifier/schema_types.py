"""Domain data structures, enums, and SI dimensional unit registry."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class AxisScale(str, Enum):
    LINEAR = "linear"
    LOG10 = "log10"
    BROKEN = "broken"
    DUAL_Y = "dual_y"
    CATEGORICAL = "categorical"


class ErrorBarType(str, Enum):
    SD = "SD"
    SEM = "SEM"
    CI95 = "95% CI"
    IQR = "IQR"
    RANGE = "range"
    NONE = "none"
    UNSPECIFIED = "unspecified"


class EvidenceOrigin(str, Enum):
    TABLE_EXACT = "table_exact"
    EXPLICIT_LABEL = "explicit_label_printed"
    PIXEL_CALIBRATED = "pixel_calibrated"
    VISUAL_ESTIMATE = "visual_estimate"


class CheckVerdict(str, Enum):
    CONSISTENT = "consistent"
    UNIT_MISMATCH = "unit_mismatch"
    DISCREPANCY = "discrepancy"
    INCOMPARABLE = "incomparable_metric"
    UNSPECIFIED_ERRORBAR = "error_bar_unspecified"
    MISSING_PIXEL = "missing_pixel_gap"


@dataclass(frozen=True, slots=True)
class UnitSpec:
    family: str
    scale_to_si: float
    canonical: str
    offset: float = 0.0


# Table-driven SI dimensional registry (keys are compact normalized strings)
UNIT_TABLE: dict[str, UnitSpec] = {
    # Electric potential (base: V)
    "v": UnitSpec("potential", 1.0, "V"),
    "mv": UnitSpec("potential", 1e-3, "mV"),
    "uv": UnitSpec("potential", 1e-6, "µV"),
    "µv": UnitSpec("potential", 1e-6, "µV"),
    "kv": UnitSpec("potential", 1e3, "kV"),
    # Tafel slope (base: mV/dec)
    "mv/dec": UnitSpec("tafel_slope", 1.0, "mV/dec"),
    "mvdec-1": UnitSpec("tafel_slope", 1.0, "mV/dec"),
    "mv/decade": UnitSpec("tafel_slope", 1.0, "mV/dec"),
    "v/dec": UnitSpec("tafel_slope", 1e3, "V/dec"),
    # Electric current (base: A)
    "a": UnitSpec("current", 1.0, "A"),
    "ma": UnitSpec("current", 1e-3, "mA"),
    "ua": UnitSpec("current", 1e-6, "µA"),
    "µa": UnitSpec("current", 1e-6, "µA"),
    "na": UnitSpec("current", 1e-9, "nA"),
    # Current density (base: A/m2)
    "ma/cm2": UnitSpec("current_density", 10.0, "mA/cm2"),
    "macm-2": UnitSpec("current_density", 10.0, "mA/cm2"),
    "a/cm2": UnitSpec("current_density", 1e4, "A/cm2"),
    "acm-2": UnitSpec("current_density", 1e4, "A/cm2"),
    "ua/cm2": UnitSpec("current_density", 1e-2, "µA/cm2"),
    "µa/cm2": UnitSpec("current_density", 1e-2, "µA/cm2"),
    "ma/m2": UnitSpec("current_density", 1e-3, "mA/m2"),
    "a/m2": UnitSpec("current_density", 1.0, "A/m2"),
    # Specific capacity (base: mAh/g)
    "mah/g": UnitSpec("specific_capacity", 1.0, "mAh/g"),
    "mahg-1": UnitSpec("specific_capacity", 1.0, "mAh/g"),
    "ah/g": UnitSpec("specific_capacity", 1e3, "Ah/g"),
    "mah/cm2": UnitSpec("areal_capacity", 1.0, "mAh/cm2"),
    # Length (base: m)
    "pm": UnitSpec("length", 1e-12, "pm"),
    "angstrom": UnitSpec("length", 1e-10, "Å"),
    "å": UnitSpec("length", 1e-10, "Å"),
    "nm": UnitSpec("length", 1e-9, "nm"),
    "um": UnitSpec("length", 1e-6, "µm"),
    "µm": UnitSpec("length", 1e-6, "µm"),
    "mm": UnitSpec("length", 1e-3, "mm"),
    "cm": UnitSpec("length", 1e-2, "cm"),
    "m": UnitSpec("length", 1.0, "m"),
    # Area (base: m2)
    "nm2": UnitSpec("area", 1e-18, "nm2"),
    "um2": UnitSpec("area", 1e-12, "µm2"),
    "µm2": UnitSpec("area", 1e-12, "µm2"),
    "mm2": UnitSpec("area", 1e-6, "mm2"),
    "cm2": UnitSpec("area", 1e-4, "cm2"),
    "m2": UnitSpec("area", 1.0, "m2"),
    # Specific surface area
    "m2/g": UnitSpec("specific_area", 1.0, "m2/g"),
    "m2g-1": UnitSpec("specific_area", 1.0, "m2/g"),
    # Time (base: s)
    "ns": UnitSpec("time", 1e-9, "ns"),
    "us": UnitSpec("time", 1e-6, "µs"),
    "µs": UnitSpec("time", 1e-6, "µs"),
    "ms": UnitSpec("time", 1e-3, "ms"),
    "s": UnitSpec("time", 1.0, "s"),
    "sec": UnitSpec("time", 1.0, "s"),
    "min": UnitSpec("time", 60.0, "min"),
    "h": UnitSpec("time", 3600.0, "h"),
    "hr": UnitSpec("time", 3600.0, "h"),
    "hrs": UnitSpec("time", 3600.0, "h"),
    "day": UnitSpec("time", 86400.0, "d"),
    "days": UnitSpec("time", 86400.0, "d"),
    # Mass (base: kg)
    "ng": UnitSpec("mass", 1e-12, "ng"),
    "ug": UnitSpec("mass", 1e-9, "µg"),
    "µg": UnitSpec("mass", 1e-9, "µg"),
    "mg": UnitSpec("mass", 1e-6, "mg"),
    "g": UnitSpec("mass", 1e-3, "g"),
    "kg": UnitSpec("mass", 1.0, "kg"),
    # Energy (base: eV)
    "mev": UnitSpec("energy", 1e-3, "meV"),
    "ev": UnitSpec("energy", 1.0, "eV"),
    "kev": UnitSpec("energy", 1e3, "keV"),
    "kj/mol": UnitSpec("molar_energy", 1.0, "kJ/mol"),
    "j/mol": UnitSpec("molar_energy", 1e-3, "J/mol"),
    # Concentration (base: M)
    "nm_conc": UnitSpec("molarity", 1e-9, "nM"),
    "umol/l": UnitSpec("molarity", 1e-6, "µM"),
    "µm_conc": UnitSpec("molarity", 1e-6, "µM"),
    "mmol/l": UnitSpec("molarity", 1e-3, "mM"),
    "mol/l": UnitSpec("molarity", 1.0, "M"),
    "m_conc": UnitSpec("molarity", 1.0, "M"),
    # Resistance / impedance (base: Ohm)
    "mohm": UnitSpec("resistance", 1e-3, "mΩ"),
    "ohm": UnitSpec("resistance", 1.0, "Ω"),
    "ω": UnitSpec("resistance", 1.0, "Ω"),
    "kohm": UnitSpec("resistance", 1e3, "kΩ"),
    "ohmcm2": UnitSpec("area_resistance", 1.0, "Ω·cm2"),
    "ωcm2": UnitSpec("area_resistance", 1.0, "Ω·cm2"),
    # Frequency (base: Hz)
    "hz": UnitSpec("frequency", 1.0, "Hz"),
    "khz": UnitSpec("frequency", 1e3, "kHz"),
    "mhz": UnitSpec("frequency", 1e6, "MHz"),
    "ghz": UnitSpec("frequency", 1e9, "GHz"),
    # Kinetic rate constant (base: s^-1)
    "s-1": UnitSpec("rate_constant", 1.0, "s^-1"),
    "1/s": UnitSpec("rate_constant", 1.0, "s^-1"),
    "/s": UnitSpec("rate_constant", 1.0, "s^-1"),
    "min-1": UnitSpec("rate_constant", 1.0 / 60.0, "min^-1"),
    "1/min": UnitSpec("rate_constant", 1.0 / 60.0, "min^-1"),
    "/min": UnitSpec("rate_constant", 1.0 / 60.0, "min^-1"),
    "h-1": UnitSpec("rate_constant", 1.0 / 3600.0, "h^-1"),
    "hr-1": UnitSpec("rate_constant", 1.0 / 3600.0, "h^-1"),
    "1/h": UnitSpec("rate_constant", 1.0 / 3600.0, "h^-1"),
    "/h": UnitSpec("rate_constant", 1.0 / 3600.0, "h^-1"),
    # Wavenumber (base: cm-1)
    "cm-1": UnitSpec("wavenumber", 1.0, "cm-1"),
    "cm^-1": UnitSpec("wavenumber", 1.0, "cm-1"),
    # Pressure / stress (base: Pa)
    "pa": UnitSpec("pressure", 1.0, "Pa"),
    "kpa": UnitSpec("pressure", 1e3, "kPa"),
    "mpa": UnitSpec("pressure", 1e6, "MPa"),
    "gpa": UnitSpec("pressure", 1e9, "GPa"),
    # Temperature (base: K)
    "k": UnitSpec("temperature", 1.0, "K", 0.0),
    "°c": UnitSpec("temperature", 1.0, "°C", 273.15),
    "c": UnitSpec("temperature", 1.0, "°C", 273.15),
    # Dimensionless ratios
    "%": UnitSpec("percent", 1.0, "%"),
    "pct": UnitSpec("percent", 1.0, "%"),
    "percent": UnitSpec("percent", 1.0, "%"),
    "wt%": UnitSpec("weight_percent", 1.0, "wt%"),
    "at%": UnitSpec("atomic_percent", 1.0, "at%"),
    "cycles": UnitSpec("count_cycles", 1.0, "cycles"),
    "cycle": UnitSpec("count_cycles", 1.0, "cycles"),
    "a.u.": UnitSpec("arbitrary", 1.0, "a.u."),
    "au": UnitSpec("arbitrary", 1.0, "a.u."),
    "deg": UnitSpec("angle", 1.0, "°"),
    "°": UnitSpec("angle", 1.0, "°"),
}

_ERROR_BAR_RULES: tuple[tuple[re.Pattern[str], ErrorBarType], ...] = (
    (re.compile(r"\b(95\s*%?\s*c\.?i\.?|confidence\s+interval)\b", re.I), ErrorBarType.CI95),
    (re.compile(r"\b(s\.?e\.?m\.?|standard\s+error(\s+of\s+the\s+mean)?)\b", re.I), ErrorBarType.SEM),
    (re.compile(r"\b(s\.?d\.?|standard\s+deviation|std\.?\s*dev\.?)\b", re.I), ErrorBarType.SD),
    (re.compile(r"\b(iqr|interquartile\s+range)\b", re.I), ErrorBarType.IQR),
    (re.compile(r"\b(min[-\s]*max|range)\b", re.I), ErrorBarType.RANGE),
    (re.compile(r"\b(none|no\s+error\s*bars?|absent)\b", re.I), ErrorBarType.NONE),
)


def canonicalize_unit_key(raw: str) -> str:
    txt = str(raw or "").strip()
    if txt in {"M", "mM", "µM", "uM", "nM"}:
        mapping = {"M": "m_conc", "mM": "mmol/l", "µM": "µm_conc", "uM": "µm_conc", "nM": "nm_conc"}
        return mapping[txt]
    cleaned = (
        txt.lower()
        .replace("μ", "µ")
        .replace("−", "-")
        .replace("–", "-")
        .replace("⁻¹", "-1")
        .replace("⁻²", "-2")
        .replace("^-1", "-1")
        .replace("^-2", "-2")
        .replace("²", "2")
        .replace("³", "3")
        .replace("·", "")
        .replace("*", "")
        .replace(" ", "")
        .replace("^2", "2")
    )
    return cleaned


def lookup_unit(raw: str) -> UnitSpec | None:
    key = canonicalize_unit_key(raw)
    if key in UNIT_TABLE:
        return UNIT_TABLE[key]
    return None


def parse_error_bar_type(raw: Any) -> ErrorBarType:
    txt = str(raw or "").strip()
    if not txt or txt.lower() in {"unspecified", "unknown", "not_reported", "not specified", "n/a", "null"}:
        return ErrorBarType.UNSPECIFIED
    for pat, kind in _ERROR_BAR_RULES:
        if pat.search(txt):
            return kind
    return ErrorBarType.UNSPECIFIED


def parse_number(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if math.isfinite(float(raw)) else None
    s = str(raw).strip().replace(",", "").replace("−", "-").replace("–", "-")
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if not m:
        return None
    try:
        val = float(m.group(0))
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def compare_physical_values(
    val_a: float | None,
    unit_a: str,
    val_b: float | None,
    unit_b: str,
    rel_tol: float = 0.025,
    abs_tol: float = 1e-6,
) -> tuple[CheckVerdict, str]:
    """Compare two physical measurements with SI dimensional and scale awareness."""
    if val_a is None or val_b is None:
        return CheckVerdict.INCOMPARABLE, "Missing numeric operand for quantitative comparison."

    spec_a = lookup_unit(unit_a)
    spec_b = lookup_unit(unit_b)
    ka = canonicalize_unit_key(unit_a)
    kb = canonicalize_unit_key(unit_b)

    if spec_a is not None and spec_b is not None:
        if spec_a.family != spec_b.family:
            return (
                CheckVerdict.INCOMPARABLE,
                f"Incompatible physical dimensions: {spec_a.canonical} ({spec_a.family}) vs {spec_b.canonical} ({spec_b.family}).",
            )
        base_a = val_a * spec_a.scale_to_si + spec_a.offset
        base_b = val_b * spec_b.scale_to_si + spec_b.offset
        min_scale = min(abs(spec_a.scale_to_si), abs(spec_b.scale_to_si))
        eff_abs_tol = min_scale * abs_tol
        zero_floor = max(min_scale * 1e-12, 1e-30)
        denom = max(abs(base_a), abs(base_b), zero_floor)
        rel_diff = abs(base_a - base_b) / denom
        if rel_diff <= rel_tol or abs(base_a - base_b) <= eff_abs_tol:
            if spec_a.canonical == spec_b.canonical:
                return CheckVerdict.CONSISTENT, f"Matched within {rel_diff * 100:.2f}% ({val_a:g} vs {val_b:g} {spec_a.canonical})."
            return (
                CheckVerdict.CONSISTENT,
                f"Equivalent after SI conversion ({val_a:g} {spec_a.canonical} == {val_b:g} {spec_b.canonical}, diff {rel_diff * 100:.2f}%).",
            )
        # Same raw magnitude with different prefix factor -> classic unit-order mismatch (e.g., 220 mV vs 220 V)
        raw_denom = max(abs(val_a), abs(val_b), 1e-12)
        raw_diff = abs(val_a - val_b) / raw_denom
        base_ratio = abs(base_a) / max(abs(base_b), zero_floor)
        near_decade_shift = (
            base_ratio > 0.0
            and abs(math.log10(base_ratio)) >= 0.9
            and abs(math.log10(base_ratio) - round(math.log10(base_ratio))) <= 0.05
        )
        if spec_a.canonical != spec_b.canonical and (raw_diff <= 0.05 or near_decade_shift):
            return (
                CheckVerdict.UNIT_MISMATCH,
                f"Unit-order mismatch: {val_a:g} {spec_a.canonical} vs {val_b:g} {spec_b.canonical} "
                f"(converted ratio {base_a / max(abs(base_b), zero_floor):.4g}x).",
            )
        return (
            CheckVerdict.DISCREPANCY,
            f"Quantitative conflict: {val_a:g} {spec_a.canonical} vs {val_b:g} {spec_b.canonical} "
            f"(relative diff {rel_diff * 100:.2f}%; both preserved side-by-side).",
        )

    # Fallback when units are custom/unregistered strings
    if ka and kb and ka != kb:
        return (
            CheckVerdict.UNIT_MISMATCH,
            f"Unaligned custom units: '{unit_a}' vs '{unit_b}' (values {val_a:g} vs {val_b:g}).",
        )
    denom = max(abs(val_a), abs(val_b), 1e-12)
    rel_diff = abs(val_a - val_b) / denom
    if rel_diff <= rel_tol or abs(val_a - val_b) <= abs_tol:
        return CheckVerdict.CONSISTENT, f"Matched within {rel_diff * 100:.2f}%."
    return (
        CheckVerdict.DISCREPANCY,
        f"Quantitative conflict: {val_a:g} {unit_a} vs {val_b:g} {unit_b} (relative diff {rel_diff * 100:.2f}%).",
    )


def normalize_figure_id(label: str) -> str:
    txt = str(label or "").strip().lower()
    m = re.search(r"(?:figure|fig\.?|图)[\s._-]*([s]?\d+)([a-z])?", txt, re.I)
    if m:
        return f"fig{m.group(1).lower()}"
    return re.sub(r"[^a-z0-9]+", "", txt)


@dataclass(slots=True)
class TickAnchor:
    pixel: float
    value: float


@dataclass(slots=True)
class AxisAuditResult:
    figure_id: str
    panel: str
    axis: str
    scale_type: str
    unit: str
    anchor_count: int
    slope: float | None = None
    intercept: float | None = None
    r_squared: float | None = None
    max_residual: float | None = None
    half_pixel_bound: str = ""
    alt_scale_r_squared: float | None = None
    scale_mislabel_suspected: bool = False
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ScaleBarRecord:
    figure_id: str
    labeled_length: float | None
    unit: str
    pixel_length: float | None = None
    unit_per_pixel: float | None = None
    calibration_status: str = "pixel_not_supplied"
    locator: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TableSnapshot:
    table_id: str
    source_file: str
    title: str
    headers: list[str]
    rows: list[list[str]]
    source_format: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PassageAnchor:
    paragraph_id: str
    source_file: str
    locator: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ImageDiagnostic:
    filename: str
    rel_path: str
    sha256: str
    format_name: str
    width: int
    height: int
    plot_box_hint: list[int] = field(default_factory=list)
    dominant_colors: list[str] = field(default_factory=list)
    subpanel_hint: str = "single_or_unchecked"
    tiff_scale: dict[str, Any] = field(default_factory=dict)
    svg_text_hints: list[str] = field(default_factory=list)
    ocr_tokens: list[str] = field(default_factory=list)
    quality_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
