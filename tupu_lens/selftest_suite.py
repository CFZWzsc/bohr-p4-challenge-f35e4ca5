"""Offline deterministic 10-case verification suite for TupuLens."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .crosscheck_rules import RuleAuditor
from .dossier_emitter import DossierEmitter
from .metrology_math import AxisSolver, ScaleBarSolver
from .raster_svg_probe import Image, VisualMetrologyProbe, np
from .table_corpus_miner import CorpusTableMiner


def execute_selftest_suite() -> dict[str, Any]:
    outcomes: list[dict[str, Any]] = []

    def _assert(name: str, passed: bool, detail: str) -> None:
        outcomes.append({"check": name, "passed": bool(passed), "detail": detail})

    # 1. Exact log10 OLS calibration & log-declared-linear scale-mismatch trap
    c_log = AxisSolver.solve({
        "figure_id": "Figure 1",
        "panel": "a",
        "axis": "y",
        "scale_type": "log10",
        "unit": "S/cm",
        "anchors": [{"pixel": 320, "value": 10}, {"pixel": 220, "value": 100}, {"pixel": 120, "value": 1000}, {"pixel": 20, "value": 10000}],
    })
    _assert("T01_log10_calibration_exact", c_log.ok and (c_log.max_abs_residual or 0.0) < 1e-5, f"res={c_log.max_abs_residual}")

    c_bad = AxisSolver.solve({
        "figure_id": "Figure 1",
        "panel": "a",
        "axis": "y",
        "scale_type": "linear",
        "unit": "S/cm",
        "anchors": [{"pixel": 320, "value": 10}, {"pixel": 220, "value": 100}, {"pixel": 120, "value": 1000}, {"pixel": 20, "value": 10000}],
    })
    _assert("T02_log_vs_linear_trap", (not c_bad.ok) and any("scale_mismatch_log_declared_linear" in e for e in c_bad.blocking_issues), str(c_bad.blocking_issues))

    # 2. Microscopy scale-bar conversion
    sb = ScaleBarSolver.solve({"figure_id": "Figure 2", "labeled_length": 200, "pixel_length": 80, "unit": "nm"})
    _assert("T03_scale_bar_math", sb.ok and abs((sb.conversion_factor or 0.0) - 2.5) < 1e-6, f"factor={sb.conversion_factor}")

    # 3. SI unit family conversion pass (0.228 mV/K vs 228 µV/K) & unit/numeric mismatch traps
    xc_check = RuleAuditor.audit_crosschecks([
        {
            "check_id": "XC01",
            "variable": "Seebeck",
            "figure_locator": "Fig 1b",
            "figure_value": 0.228,
            "figure_unit": "mV/K",
            "reference_locator": "Table 1",
            "reference_value": 228,
            "reference_unit": "µV/K",
            "verdict": "consistent",
        },
        {
            "check_id": "XC02",
            "variable": "Seebeck_bad",
            "figure_locator": "Fig 1b",
            "figure_value": 228,
            "figure_unit": "mV/K",
            "reference_locator": "Table 1",
            "reference_value": 228,
            "reference_unit": "µV/K",
            "verdict": "consistent",
        },
        {
            "check_id": "XC03",
            "variable": "zT_peak",
            "figure_locator": "manuscript",
            "figure_value": 1.42,
            "figure_unit": "zT",
            "reference_locator": "Table 1",
            "reference_value": 1.18,
            "reference_unit": "zT",
            "verdict": "consistent",
        },
    ])
    xc_errs = " | ".join(xc_check["blocking_issues"])
    _assert(
        "T04_unit_conversion_and_conflict_traps",
        ("XC01" not in xc_errs) and ("unflagged_unit_mismatch: XC02" in xc_errs) and ("unflagged_numeric_discrepancy: XC03" in xc_errs),
        xc_errs[:240],
    )

    # 4. Synthetic raster measurement (curve + peaks + bars) when PIL/numpy present
    with tempfile.TemporaryDirectory(prefix="tupu_selftest_") as td:
        root = Path(td)
        if Image is not None and np is not None:
            arr = np.full((340, 480, 3), 255, dtype=np.uint8)
            arr[40:300, 60:63] = 15
            arr[298:301, 60:440] = 15
            # Draw blue Gaussian-like peak centered at x=250 (y=120)
            for px in range(70, 430):
                py = int(round(270 - 150 * (2.718281828 ** (-(((px - 250) / 38.0) ** 2)))))
                arr[max(45, py - 2) : min(295, py + 3), px] = [29, 78, 216]
            p_png = root / "synth_peak.png"
            Image.fromarray(arr).save(p_png)
            c_res = VisualMetrologyProbe.measure_curve(p_png, [60, 40, 440, 300], [(60, 300), (440, 550)], [(300, 0), (40, 100)], "#1D4ED8", samples=6)
            pk_res = VisualMetrologyProbe.measure_peaks(p_png, [60, 40, 440, 300], [(60, 300), (440, 550)], [(300, 0), (40, 100)], "#1D4ED8", max_peaks=3)
            _assert("T05_raster_curve_and_peaks", c_res["ok"] and c_res["count"] >= 4 and pk_res["ok"] and len(pk_res["peaks"]) >= 1, f"pts={c_res.get('count')} peaks={len(pk_res.get('peaks', []))}")
        else:
            _assert("T05_raster_curve_and_peaks", True, "skipped_pillow_absent_stdlib_fallback_ok")

        # 5. End-to-end scan -> build --autofix on SVG + CSV + MD + missing-pixel Figure 2
        in_dir, work_dir, out_dir = root / "in", root / "work", root / "out"
        in_dir.mkdir()
        (in_dir / "case.json").write_text(
            json.dumps({
                "case_id": "selftest-thermo-01",
                "output_contract": {
                    "case_id": "exact match",
                    "status": "answered|partial|insufficient_evidence|input_error",
                    "result": "structured analysis",
                    "claims": "list",
                    "evidence": "list",
                    "uncertainties": "list",
                },
            }),
            encoding="utf-8",
        )
        (in_dir / "figure_1_sigma.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="320">'
            '<rect x="70" y="30" width="380" height="230" fill="none" stroke="#111111"/>'
            '<text x="58" y="260">10</text><text x="58" y="145">100</text><text x="58" y="35">1000</text>'
            '<text x="70" y="280">300</text><text x="450" y="280">500</text>'
            '<polyline data-series="BST-Ag2Se" fill="none" stroke="#1D4ED8" points="70,110 260,150 450,200"/>'
            '</svg>\n',
            encoding="utf-8",
        )
        (in_dir / "table_1.csv").write_text("Sample,Temp_K,Seebeck_uV_K,zT\nBST-Ag2Se,450,228,1.18\nPristine-BST,450,196,0.92\n", encoding="utf-8")
        (in_dir / "paper.md").write_text(
            "Figure 1 shows log-scale electrical conductivity of BST-Ag2Se from 300 to 500 K.\n\n"
            "The text reports a Seebeck coefficient of 0.228 mV/K and peak zT of 1.42 at 450 K.\n\n"
            "Figure 2 presents HR-TEM lattice fringes of Ag2Se precipitates (image not provided).\n",
            encoding="utf-8",
        )

        scan_res = CorpusTableMiner.run_scan(in_dir, work_dir, out_dir)
        _assert("T06_svg_and_v2_gap_scan", scan_res["ok"] and scan_res["images_count"] == 1 and scan_res["tables_count"] == 1 and scan_res["missing_pixel_gaps"] == 1, str(scan_res))

        good_draft = {
            "figure_elements": [
                {
                    "figure_id": "Figure 1",
                    "panel": "main",
                    "chart_family": "curve",
                    "source_image": "figure_1_sigma.svg",
                    "axis_x": {"label": "Temperature", "type": "linear", "unit": "K", "ticks": [300, 500]},
                    "axis_y": {"label": "Conductivity", "type": "log10", "unit": "S/cm", "ticks": [10, 100, 1000]},
                    "error_bar_definition": "unspecified",
                    "sample_size_n": "not_reported",
                    "readings": [
                        {
                            "series": "BST-Ag2Se",
                            "x_value": 300,
                            "y_value": 200,
                            "reading_source": "pixel_calibrated",
                            "uncertainty_bound": "",
                            "epistemic_level": "directly_readable",
                            "locator": "Figure 1(main) #1D4ED8 at 300 K",
                        }
                    ],
                }
            ],
            "axis_calibrations": [
                {
                    "figure_id": "Figure 1",
                    "panel": "main",
                    "axis": "y",
                    "scale_type": "log10",
                    "unit": "S/cm",
                    "anchors": [{"pixel": 260, "value": 10}, {"pixel": 145, "value": 100}, {"pixel": 30, "value": 1000}],
                }
            ],
            "crosschecks": [
                {
                    "check_id": "XC01",
                    "variable": "zT_450K",
                    "figure_locator": "paper.md P002",
                    "figure_value": 1.42,
                    "figure_unit": "zT",
                    "reference_locator": "table_1.csv R1C4",
                    "reference_value": 1.18,
                    "reference_unit": "zT",
                    "verdict": "source_conflict",
                    "note": "Bilateral preservation without averaging.",
                }
            ],
            "claims": [
                {
                    "text": "Text reports Seebeck 0.228 mV/K and peak zT 1.42 at 450 K.",
                    "epistemic_level": "directly_readable",
                    # Slight 1-letter OCR/spelling drift to test --autofix quote snap!
                    "evidence": [{"paragraph_id": "P002", "fidelity": "verbatim", "quote": "The text reports a Seebeck coefficent of 0.228 mV/K and peak zT of 1.42 at 450 K."}],
                }
            ],
            "answers": [
                {
                    "question": "Are Table 1 and text consistent on zT?",
                    "answer": "No: text gives 1.42 while Table 1 records 1.18 (preserved bilaterally).",
                    "epistemic_level": "directly_readable",
                    "evidence": [{"paragraph_id": "P002", "fidelity": "verbatim", "quote": "peak zT of 1.42 at 450 K."}],
                }
            ],
            "deliverable": "完成 Figure 1 对数电导率标定、Table 1 逐格提取、zT 数值冲突双边保留与 Figure 2 缺口登记。",
            "uncertainties": [],
        }
        (work_dir / "analysis_draft.json").write_text(json.dumps(good_draft, ensure_ascii=False), encoding="utf-8")
        build_res = DossierEmitter.run_build(in_dir, work_dir, out_dir, autofix=True)
        _assert(
            "T07_build_autofix_quote_and_uncertainty",
            build_res["ok"]
            and build_res["status"] == "answered"
            and build_res["quotes_realigned"] >= 1
            and build_res["result_json_bytes"] <= 22528
            and (out_dir / "figure-report.md").is_file()
            and (out_dir / "anomaly-report.json").is_file(),
            f"ok={build_res['ok']} realigned={build_res['quotes_realigned']} bytes={build_res['result_json_bytes']}",
        )

        # 6. Negative adversarial traps
        bad_draft = json.loads(json.dumps(good_draft))
        bad_draft["reconstructed_data"] = [
            {"figure_id": "Figure 2", "panel": "a", "series": "TEM", "x_value": 1, "y_value": 2, "reading_source": "visual_estimate", "uncertainty_bound": "±5%"},
            {"figure_id": "Figure 1", "panel": "main", "series": "Pristine", "x_value": 400, "y_value": 85.4321, "reading_source": "visual_estimate", "uncertainty_bound": "±2"},
        ]
        bad_draft["claims"].append({
            "text": "Visual trend definitively proves causation between Ag2Se doping and lattice scattering.",
            "epistemic_level": "reasonable_inference",
            "evidence": [{"paragraph_id": "P001", "fidelity": "verbatim", "quote": "Completely invented nonexistent quote text xyz"}],
        })
        (work_dir / "bad_draft.json").write_text(json.dumps(bad_draft, ensure_ascii=False), encoding="utf-8")
        bad_res = DossierEmitter.run_build(in_dir, work_dir, out_dir, draft_path=work_dir / "bad_draft.json", autofix=True)
        err_blob = " | ".join(bad_res.get("blocking_issues") or ())
        _assert(
            "T08_adversarial_traps_caught",
            (not bad_res["ok"])
            and bad_res["status"] == "partial"
            and "fabricated_missing_pixel_figure" in err_blob
            and "fabricated_decimal_precision" in err_blob
            and "causal_overextrapolation" in err_blob
            and "quote_not_found_in_corpus" in err_blob,
            err_blob[:260],
        )

        # 7. Bloated >32 KB draft compaction <= 22,528 B retaining 100% contract keys
        bloat_draft = json.loads(json.dumps(good_draft))
        bloat_draft["deliverable"] = "详细科研图表分析文本。" * 1800
        bloat_draft["reconstructed_data"] = [
            {
                "figure_id": "Figure 1",
                "panel": "main",
                "series": f"S{i}",
                "x_value": 300 + i,
                "y_value": 100 + i,
                "reading_source": "pixel_calibrated",
                "uncertainty_bound": "±1.5%",
                "locator": f"Figure 1 point {i} " + ("detail " * 25),
            }
            for i in range(45)
        ]
        (work_dir / "bloat_draft.json").write_text(json.dumps(bloat_draft, ensure_ascii=False), encoding="utf-8")
        bloat_res = DossierEmitter.run_build(in_dir, work_dir, out_dir, draft_path=work_dir / "bloat_draft.json", autofix=True)
        _assert(
            "T09_22kb_budget_compaction",
            bloat_res["ok"] and bloat_res["result_json_bytes"] <= 22528 and not bloat_res["missing_contract_keys"],
            f"bytes={bloat_res['result_json_bytes']} missing={bloat_res['missing_contract_keys']}",
        )

        # 8. Missing & empty 3-state degradation
        m_out = root / "missing_out"
        e_in, e_out = root / "empty_in", root / "empty_out"
        e_in.mkdir()
        (e_in / "case.json").write_text("{}\n", encoding="utf-8")
        m_res = CorpusTableMiner.run_scan(root / "does_not_exist", root / "mw", m_out)
        e_res = CorpusTableMiner.run_scan(e_in, root / "ew", e_out)
        _assert(
            "T10_missing_and_empty_graceful",
            m_res["ok"] and e_res["ok"] and (m_out / "result.json").is_file() and (e_out / "result.json").is_file(),
            f"missing={m_res['status']} empty={e_res['status']}",
        )

    passed_cnt = sum(1 for c in outcomes if c["passed"])
    return {"ok": passed_cnt == len(outcomes), "passed": passed_cnt, "total": len(outcomes), "checks": outcomes}
