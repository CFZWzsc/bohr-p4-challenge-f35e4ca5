"""Typed enums and immutable records for TupuLens figure & table metrology."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ChartKind(str, Enum):
    CURVE = "curve"
    SPECTRUM = "spectrum"
    BAR = "bar"
    BOXPLOT = "boxplot"
    MICROSCOPY = "microscopy"
    MULTI_PANEL = "multi_panel"
    SCHEMATIC = "schematic"
    PHOTO = "photo"
    OTHER = "other"


class ScaleMode(str, Enum):
    LINEAR = "linear"
    LOG10 = "log10"
    BROKEN = "broken"
    DUAL_Y = "dual_y"
    CATEGORICAL = "categorical"
    NOT_APPLICABLE = "not_applicable"
    UNSPECIFIED = "unspecified"


class EpistemicTier(str, Enum):
    DIRECTLY_READABLE = "directly_readable"
    REASONABLE_INFERENCE = "reasonable_inference"
    UNDETERMINED = "undetermined"
    NOT_APPLICABLE = "not_applicable"


class ReadingOrigin(str, Enum):
    EXPLICIT_PRINTED = "explicit_label_printed"
    PIXEL_CALIBRATED = "pixel_calibrated"
    VISUAL_ESTIMATE = "visual_estimate"
    TABLE_EXACT = "table_exact"


class ErrorBarKind(str, Enum):
    SD = "SD"
    SEM = "SEM"
    CI95 = "95% CI"
    IQR = "IQR"
    RANGE = "range"
    SE = "SE"
    MAD = "MAD"
    NONE = "none"
    UNSPECIFIED = "unspecified"


class CrossCheckVerdict(str, Enum):
    CONSISTENT = "consistent"
    WITHIN_TOLERANCE = "within_tolerance"
    UNIT_MISMATCH = "unit_mismatch"
    DISCREPANCY = "discrepancy"
    SOURCE_CONFLICT = "source_conflict"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True, slots=True)
class AxisAnchor:
    pixel: float
    value: float

    def to_dict(self) -> dict[str, float]:
        return {"pixel": self.pixel, "value": self.value}


@dataclass(frozen=True, slots=True)
class CalibrationOutcome:
    figure_id: str
    panel: str
    axis: str
    declared_scale: str
    unit: str
    anchors: tuple[AxisAnchor, ...]
    ok: bool
    slope_per_px: float | None = None
    intercept: float | None = None
    max_abs_residual: float | None = None
    rmse: float | None = None
    r_squared: float | None = None
    half_pixel_uncertainty: str | None = None
    scale_diagnostics: dict[str, float] = field(default_factory=dict)
    blocking_issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "figure_id": self.figure_id,
            "panel": self.panel,
            "axis": self.axis,
            "declared_scale": self.declared_scale,
            "unit": self.unit,
            "anchors_count": len(self.anchors),
            "anchors": [a.to_dict() for a in self.anchors],
            "ok": self.ok,
            "blocking_issues": list(self.blocking_issues),
            "warnings": list(self.warnings),
        }
        if self.slope_per_px is not None:
            payload["slope_per_px"] = self.slope_per_px
            payload["intercept"] = self.intercept
            payload["max_abs_residual"] = self.max_abs_residual
            payload["rmse"] = self.rmse
            payload["r_squared"] = self.r_squared
        if self.half_pixel_uncertainty:
            payload["half_pixel_uncertainty"] = self.half_pixel_uncertainty
        if self.scale_diagnostics:
            payload["scale_diagnostics"] = dict(self.scale_diagnostics)
        return payload


@dataclass(frozen=True, slots=True)
class ScaleBarOutcome:
    figure_id: str
    labeled_length: float | None
    pixel_length: float | None
    unit: str
    conversion_factor: float | None
    conversion_unit: str
    ok: bool
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"warnings": list(self.warnings)}


@dataclass(frozen=True, slots=True)
class ExtractedTableRecord:
    table_id: str
    source_file: str
    format_name: str
    page: int | None
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def col_count(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "source_file": self.source_file,
            "format": self.format_name,
            "page": self.page,
            "row_count": self.row_count,
            "col_count": self.col_count,
            "header": list(self.header),
            "rows": [list(r) for r in self.rows],
        }


@dataclass(frozen=True, slots=True)
class PassageRecord:
    paragraph_id: str
    source_file: str
    page: int | None
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MissingFigureGap:
    figure_id: str
    source_file: str
    paragraph_ids: tuple[str, ...]
    caption_or_mention: str
    kind: str = "pixel_not_supplied"
    policy_note: str = "原图未提供像素文件，按真实素材口径显式登记缺口，不构造任何图内数值。"

    def to_dict(self) -> dict[str, Any]:
        return {
            "figure_id": self.figure_id,
            "kind": self.kind,
            "source_file": self.source_file,
            "paragraph_ids": list(self.paragraph_ids),
            "caption_or_mention": self.caption_or_mention,
            "policy_note": self.policy_note,
        }


@dataclass(frozen=True, slots=True)
class ReconstructedDatum:
    figure_id: str
    panel: str
    series: str
    x_var: str
    x_value: Any
    x_unit: str
    y_var: str
    y_value: Any
    y_unit: str
    error_bar_type: str
    error_low: Any
    error_high: Any
    n: Any
    sig_marker: str
    reading_source: str
    uncertainty_bound: str
    epistemic_level: str
    locator: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CrossCheckOutcome:
    check_id: str
    variable: str
    figure_locator: str
    figure_value: Any
    figure_unit: str
    reference_locator: str
    reference_value: Any
    reference_unit: str
    unit_check: str
    diff_summary: str
    verdict: str
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
