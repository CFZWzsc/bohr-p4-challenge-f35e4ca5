"""TupuLens clean-room scientific figure metrology and cross-source auditing package."""

from __future__ import annotations

from .crosscheck_rules import RuleAuditor
from .domain_types import (
    ChartKind,
    CrossCheckVerdict,
    EpistemicTier,
    ErrorBarKind,
    ReadingOrigin,
    ScaleMode,
)
from .dossier_emitter import DossierEmitter
from .metrology_math import AxisSolver, ScaleBarSolver, UnitConverter
from .raster_svg_probe import VisualMetrologyProbe
from .selftest_suite import execute_selftest_suite
from .table_corpus_miner import CorpusTableMiner

__all__ = [
    "AxisSolver",
    "ChartKind",
    "CorpusTableMiner",
    "CrossCheckVerdict",
    "DossierEmitter",
    "EpistemicTier",
    "ErrorBarKind",
    "ReadingOrigin",
    "RuleAuditor",
    "ScaleBarSolver",
    "ScaleMode",
    "UnitConverter",
    "VisualMetrologyProbe",
    "execute_selftest_suite",
]
