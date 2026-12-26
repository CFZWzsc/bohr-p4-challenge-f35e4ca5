#!/usr/bin/env python3
"""Thin CLI entrypoint for TupuLens (Stage-1 scan, on-demand measure, Stage-3 build --autofix, --selftest)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from tupu_lens import (  # noqa: E402
    CorpusTableMiner,
    DossierEmitter,
    VisualMetrologyProbe,
    execute_selftest_suite,
)


def _decode_anchors(raw: str | None) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    for piece in str(raw or "").split(","):
        if ":" not in piece:
            continue
        left, right = piece.split(":", 1)
        pairs.append((float(left.strip()), float(right.strip())))
    return pairs


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="run_skill.py", description="TupuLens scientific figure & table metrology CLI")
    ap.add_argument("action", nargs="?", default="auto", choices=("auto", "scan", "measure", "build"))
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default=None)
    ap.add_argument("--out", "--output", dest="out", default="/app/output")
    ap.add_argument("--draft", default=None)
    ap.add_argument("--autofix", action="store_true", help="Non-blocking autofix mode (exits 0 while reporting structured ok/blocking_issues)")
    ap.add_argument("--selftest", action="store_true", help="Run built-in deterministic offline 10-case test suite")
    # Precision measurement helper flags
    ap.add_argument("--kind", default="curve", choices=("curve", "peaks", "bars"))
    ap.add_argument("--image", default=None)
    ap.add_argument("--box", default=None)
    ap.add_argument("--x-anchors", default=None)
    ap.add_argument("--y-anchors", default=None)
    ap.add_argument("--x-scale", default="linear", choices=("linear", "log10"))
    ap.add_argument("--y-scale", default="linear", choices=("linear", "log10"))
    ap.add_argument("--color", default="#1D4ED8")
    ap.add_argument("--samples", type=int, default=8)
    ap.add_argument("--max-peaks", type=int, default=5)
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    ns = _parse_args(argv)

    if ns.selftest:
        rep = execute_selftest_suite()
        print(json.dumps(rep, ensure_ascii=False))
        return 0 if rep["ok"] else 1

    if ns.action == "measure":
        if not ns.image or not ns.box or not ns.y_anchors:
            print(json.dumps({"ok": False, "error": "measure requires --image, --box, and --y-anchors (plus --x-anchors for curve/peaks)"}))
            return 0
        box = [int(x.strip()) for x in ns.box.split(",")]
        img_p = Path(ns.image)
        y_anc = _decode_anchors(ns.y_anchors)
        match ns.kind:
            case "bars":
                res = VisualMetrologyProbe.measure_bars(img_p, box, y_anc, ns.color, y_scale=ns.y_scale)
            case "peaks":
                res = VisualMetrologyProbe.measure_peaks(img_p, box, _decode_anchors(ns.x_anchors), y_anc, ns.color, x_scale=ns.x_scale, y_scale=ns.y_scale, max_peaks=ns.max_peaks)
            case _:
                res = VisualMetrologyProbe.measure_curve(img_p, box, _decode_anchors(ns.x_anchors), y_anc, ns.color, x_scale=ns.x_scale, y_scale=ns.y_scale, samples=ns.samples)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    in_dir = Path(ns.input)
    out_dir = Path(ns.out)
    work_dir = Path(ns.work) if ns.work else (out_dir.parent / "work")

    action = ns.action
    if action == "auto":
        cand_draft = Path(ns.draft) if ns.draft else (work_dir / "analysis_draft.json")
        action = "build" if cand_draft.is_file() else "scan"

    if action == "scan":
        res = CorpusTableMiner.run_scan(in_dir, work_dir, out_dir)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    res = DossierEmitter.run_build(
        in_dir,
        work_dir,
        out_dir,
        draft_path=Path(ns.draft) if ns.draft else None,
        autofix=True,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if (ns.autofix or res.get("ok")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
