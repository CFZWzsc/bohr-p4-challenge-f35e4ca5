#!/usr/bin/env python3
"""Safe CLI entrypoint for SciFig Evidence Auditor (Reading 02)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from scifig_verifier import (  # noqa: E402
    digitize_series_curve,
    execute_finalize,
    execute_inspect,
    execute_single_case,
    run_selftest_suite,
)


def _parse_anchors(raw: str) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    for item in str(raw or "").split(","):
        tok = item.strip()
        if ":" not in tok:
            continue
        p_s, v_s = tok.split(":", 1)
        pairs.append((float(p_s.strip()), float(v_s.strip())))
    return pairs


def _emit_compact_stdout(payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    if len(text.encode("utf-8")) > 1950:
        slim = {
            k: payload[k]
            for k in (
                "ok", "stage", "case_id", "status", "result_bytes", "images", "tables",
                "crosschecks", "scale_bars", "missing_pixel_gaps", "next_action", "hard_errors",
            )
            if k in payload
        }
        if isinstance(slim.get("hard_errors"), list):
            slim["hard_errors"] = [str(e)[:120] for e in slim["hard_errors"][:4]]
        text = json.dumps(slim, ensure_ascii=False)
    print(text)


def build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_skill_safe.py",
        description="Scientific figure calibration, curve digitization, and table-text cross-verification CLI.",
    )
    parser.add_argument(
        "action",
        nargs="?",
        default="auto",
        choices=["auto", "inspect", "finalize", "digitize"],
        help="Pipeline stage (default: auto).",
    )
    parser.add_argument("--case", default=None, help="Path to case.json for one-shot single-case execution.")
    parser.add_argument("--input", default="/input", help="Input directory containing case.json, figures, tables, text.")
    parser.add_argument("--work", default=None, help="Working directory for inventory, stage1_brief.md, and agent JSON.")
    parser.add_argument("--out", "--output", dest="out", default="/app/output", help="Output directory or result.json path.")
    parser.add_argument("--agent-json", "--draft", dest="agent_json", default=None, help="Optional agent-authored structured JSON to audit & adopt.")
    parser.add_argument("--selftest", action="store_true", help="Run built-in deterministic offline self-test suite.")
    # Curve digitization flags
    parser.add_argument("--image", default=None, help="Image/SVG path for digitize mode.")
    parser.add_argument("--box", default=None, help="Plot box x0,y0,x1,y1 in pixels.")
    parser.add_argument("--x-anchors", default=None, help="Comma-separated pixel:value anchors for x-axis.")
    parser.add_argument("--y-anchors", default=None, help="Comma-separated pixel:value anchors for y-axis.")
    parser.add_argument("--x-scale", default="linear", choices=["linear", "log10"], help="X-axis scale.")
    parser.add_argument("--y-scale", default="linear", choices=["linear", "log10"], help="Y-axis scale.")
    parser.add_argument("--color", default="#0072B2", help="Hex RGB color of target series.")
    parser.add_argument("--samples", type=int, default=6, help="Number of sampled x locations.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_cli().parse_args(argv)

    if args.selftest:
        rep = run_selftest_suite()
        _emit_compact_stdout(rep)
        return 0 if rep.get("ok") else 1

    if args.action == "digitize":
        if not (args.image and args.box and args.x_anchors and args.y_anchors):
            _emit_compact_stdout({"ok": False, "error": "digitize requires --image, --box, --x-anchors, --y-anchors"})
            return 1
        box = [int(v.strip()) for v in args.box.split(",")]
        res = digitize_series_curve(
            image_path=Path(args.image),
            plot_box=box,
            x_anchors=_parse_anchors(args.x_anchors),
            y_anchors=_parse_anchors(args.y_anchors),
            target_hex=args.color,
            x_scale=args.x_scale,
            y_scale=args.y_scale,
            num_samples=args.samples,
        )
        _emit_compact_stdout(res)
        return 0 if res.get("ok") else 1

    agent_p = Path(args.agent_json) if args.agent_json else None

    # One-shot --case <case.json> --output <result.json> mode (smoke_three_state & standalone)
    if args.case is not None:
        out_p = Path(args.out)
        if out_p.suffix.lower() != ".json":
            out_p = out_p / "result.json"
        work_p = Path(args.work) if args.work else None
        res = execute_single_case(Path(args.case), out_p, work_dir=work_p, agent_json=agent_p)
        _emit_compact_stdout(res)
        return 0

    in_dir = Path(args.input)
    out_raw = Path(args.out)
    if out_raw.suffix.lower() == ".json":
        out_dir = out_raw.parent
        result_override: Path | None = out_raw
    else:
        out_dir = out_raw
        result_override = None
    work_dir = Path(args.work) if args.work else (out_dir.parent / "work")

    action = args.action
    if action == "auto":
        has_draft = bool(
            (agent_p and agent_p.is_file())
            or (work_dir / "agent_analysis.json").is_file()
            or (work_dir / "chart_draft.json").is_file()
            or (work_dir / "figure_analysis_draft.json").is_file()
        )
        action = "finalize" if has_draft else "inspect"

    if action == "inspect":
        res = execute_inspect(in_dir, work_dir, out_dir)
        _emit_compact_stdout(res)
        return 0

    res = execute_finalize(in_dir, work_dir, out_dir, agent_json=agent_p, result_path=result_override)
    _emit_compact_stdout(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
