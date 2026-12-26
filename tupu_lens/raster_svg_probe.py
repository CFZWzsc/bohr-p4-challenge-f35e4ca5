"""Dual-mode visual metrology probe: pure-stdlib SVG parser + optional raster/OCR/curve/peak/bar tools."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import math
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .metrology_math import compute_ols

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

RASTER_EXTS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"})
VECTOR_EXTS = frozenset({".svg"})
IMAGE_EXTS = RASTER_EXTS | VECTOR_EXTS

_TICK_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$")
_HEX6_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")


@dataclass(slots=True)
class VisualAuditCard:
    file: str
    rel_path: str
    format: str
    bytes: int
    sha256: str
    status: str = "ok"
    width_px: int | None = None
    height_px: int | None = None
    color_mode: str | None = None
    dpi_metadata: list[float] | None = None
    tiff_physical_scale: dict[str, Any] | None = None
    plot_box_candidate_px: list[int] | None = None
    plot_boxes_px: list[list[int]] = field(default_factory=list)
    panel_layout_hint: str = "unknown"
    series_color_clusters: list[dict[str, Any]] = field(default_factory=list)
    scalebar_line_candidates_px: list[dict[str, Any]] = field(default_factory=list)
    svg_text_nodes: list[dict[str, Any]] = field(default_factory=list)
    svg_numeric_ticks: list[dict[str, Any]] = field(default_factory=list)
    svg_series_paths: list[dict[str, Any]] = field(default_factory=list)
    ocr_summary: dict[str, Any] = field(
        default_factory=lambda: {"engine": "unavailable", "tokens_count": 0, "axis_tick_candidates": [], "text_labels": []}
    )
    anomalies: list[dict[str, Any]] = field(default_factory=list)


def digest_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _hex_to_rgb(code: str) -> tuple[int, int, int] | None:
    s = str(code or "").strip()
    if not _HEX6_RE.match(s):
        return None
    raw = s.lstrip("#")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _zone_of(cx: float, cy: float, w: float, h: float, box: tuple[int, int, int, int] | None) -> str:
    x0, y0, x1, y1 = box if box is not None else (0.16 * w, 0.14 * h, 0.90 * w, 0.84 * h)
    match (cx < x0, cx > x1, cy > y1, cy < y0):
        case (True, _, _, _):
            return "left_axis_zone"
        case (_, True, _, _):
            return "right_axis_zone"
        case (_, _, True, _):
            return "bottom_axis_zone"
        case (_, _, _, True):
            return "top_title_or_panel_zone"
        case _:
            return "inside_plot_zone"


def _decode_tiff_scale(img_path: Path) -> dict[str, Any] | None:
    if img_path.suffix.lower() not in {".tif", ".tiff"} or Image is None:
        return None
    with suppress(Exception):
        with Image.open(img_path) as im:
            tags = getattr(im, "tag_v2", None)
            if not tags:
                return None
            desc = str(tags.get(270, "") or "")
            if m_ome := re.search(r'PhysicalSizeX="([0-9.eE+-]+)"(?:[^>]*PhysicalSizeXUnit="([^"]+)")?', desc):
                if (phys := float(m_ome.group(1))) > 0.0:
                    unit = (m_ome.group(2) or "um").replace("µ", "u").replace("μ", "u")
                    return {"source": "ome_xml_tag_270", "pixel_size": round(phys, 8), "unit_per_pixel": f"{unit}/px"}
            xres = float(tags.get(282) or 0.0)
            if "ImageJ=" in desc and xres > 0.0:
                um = re.search(r"unit=([^\r\n]+)", desc)
                unit = (um.group(1).strip() if um else "um").replace("\\u00b5", "u").replace("µ", "u").replace("μ", "u")
                return {"source": "imagej_inverse_xresolution", "pixel_size": round(1.0 / xres, 8), "unit_per_pixel": f"{unit}/px", "raw_xresolution": xres}
            if xres > 0.0 and (ru := int(tags.get(296, 0) or 0)) in {2, 3}:
                return {"source": "tiff_baseline_tags_282_296", "pixel_size": round((25400.0 if ru == 2 else 10000.0) / xres, 8), "unit_per_pixel": "um/px", "resolution_unit": "inch" if ru == 2 else "cm"}
    return None


def _probe_svg(svg_path: Path, rel_path: str) -> dict[str, Any]:
    raw = svg_path.read_bytes()
    card = VisualAuditCard(svg_path.name, rel_path, "svg_vector", len(raw), hashlib.sha256(raw).hexdigest(), panel_layout_hint="vector_svg")
    if not raw.strip():
        card.status = "empty_or_corrupt"
        card.anomalies.append({"kind": "empty_svg", "detail": f"{svg_path.name} is empty"})
        return asdict(card)
    try:
        root = ET.fromstring(raw.decode("utf-8", errors="replace"))
    except ET.ParseError as exc:
        card.status = "empty_or_corrupt"
        card.anomalies.append({"kind": "svg_parse_error", "detail": str(exc)})
        return asdict(card)

    def _fattr(el: ET.Element, attr: str) -> float:
        m = re.match(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)", str(el.attrib.get(attr, "") or "").strip())
        return float(m.group(0)) if m else 0.0

    w, h = _fattr(root, "width"), _fattr(root, "height")
    if (w <= 0.0 or h <= 0.0) and (vb := root.attrib.get("viewBox")):
        nums = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(nums) == 4:
            w, h = nums[2], nums[3]
    card.width_px, card.height_px = (int(round(w)) if w > 0 else None), (int(round(h)) if h > 0 else None)

    palette: Counter[str] = Counter()
    neutral_hex = frozenset({"#ffffff", "#000000", "#111111", "#222222", "#333333", "#cbd5e1", "#e2e8f0", "#f8fafc"})
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        stroke, fill = str(el.attrib.get("stroke") or "").strip(), str(el.attrib.get("fill") or "").strip()
        match tag:
            case "rect":
                rx, ry, rw, rh = _fattr(el, "x"), _fattr(el, "y"), _fattr(el, "width"), _fattr(el, "height")
                if rw >= 120.0 and rh >= 100.0 and fill.lower() in {"none", "white", "#fff", "#ffffff", "#fafafa", ""} and not (w > 0 and rw >= 0.95 * w and rh >= 0.95 * h):
                    card.plot_boxes_px.append([int(round(rx)), int(round(ry)), int(round(rx + rw)), int(round(ry + rh))])
                elif _hex_to_rgb(fill) and fill.lower() not in neutral_hex:
                    palette[fill.upper()] += 1
            case "polyline" | "path":
                coords = [float(n) for n in re.findall(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", el.attrib.get("points") or el.attrib.get("d") or "")]
                xs, ys = coords[0::2], coords[1::2]
                if len(xs) >= 2 and _hex_to_rgb(stroke) and stroke.lower() not in neutral_hex:
                    palette[stroke.upper()] += len(xs)
                    card.svg_series_paths.append({
                        "label": el.attrib.get("data-series") or el.attrib.get("id") or stroke.upper(),
                        "stroke": stroke.upper(),
                        "points_count": len(xs),
                        "x_span_px": [round(min(xs), 1), round(max(xs), 1)],
                        "y_span_px": [round(min(ys), 1), round(max(ys), 1)],
                        "sample_xy_px": [[round(x, 1), round(y, 1)] for x, y in list(zip(xs, ys))[:12]],
                    })
            case "text":
                if txt := " ".join("".join(el.itertext()).split()):
                    entry: dict[str, Any] = {"text": txt, "xy": [round(_fattr(el, "x"), 1), round(_fattr(el, "y"), 1)]}
                    clean = txt.replace("−", "-").replace(",", "")
                    if _TICK_NUM_RE.match(clean):
                        entry["numeric_value"] = float(clean)
                        card.svg_numeric_ticks.append(entry)
                    else:
                        card.svg_text_nodes.append(entry)
            case _:
                pass

    card.plot_boxes_px = card.plot_boxes_px[:6]
    card.plot_box_candidate_px = card.plot_boxes_px[0] if card.plot_boxes_px else None
    card.panel_layout_hint = f"multi_panel_svg({len(card.plot_boxes_px)})" if len(card.plot_boxes_px) >= 2 else "single_panel_svg"
    tot = sum(palette.values()) or 1
    card.series_color_clusters = [{"hex": hx, "share_pct": round(cnt / tot * 100.0, 1)} for hx, cnt in palette.most_common(6)]
    card.svg_numeric_ticks = card.svg_numeric_ticks[:60]
    card.svg_text_nodes = card.svg_text_nodes[:60]
    card.svg_series_paths = card.svg_series_paths[:10]
    return asdict(card)


def _yield_ocr_tokens(img_path: Path, w: int, h: int, box: tuple[int, int, int, int] | None) -> tuple[str, list[dict[str, Any]]]:
    if tess := shutil.which("tesseract"):
        with suppress(Exception):
            proc = subprocess.run([tess, str(img_path), "stdout", "--psm", "11", "tsv"], capture_output=True, text=True, timeout=18, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                tokens = []
                for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t"):
                    if not (txt := (row.get("text") or "").strip()):
                        continue
                    with suppress(ValueError):
                        if (conf := float(row.get("conf") or -1)) >= 25.0:
                            cx = round(float(row.get("left") or 0) + float(row.get("width") or 0) / 2.0, 1)
                            cy = round(float(row.get("top") or 0) + float(row.get("height") or 0) / 2.0, 1)
                            tokens.append({"text": txt, "center": [cx, cy], "zone": _zone_of(cx, cy, w, h, box), "conf": round(conf, 1)})
                return "tesseract_tsv", tokens

    if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
        with suppress(Exception):
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            if res := RapidOCR()(str(img_path))[0]:
                tokens = []
                for poly, raw_t, sc in res:
                    if (txt := str(raw_t).strip()) and float(sc) >= 0.35:
                        cx = round(sum(float(p[0]) for p in poly) / len(poly), 1)
                        cy = round(sum(float(p[1]) for p in poly) / len(poly), 1)
                        tokens.append({"text": txt, "center": [cx, cy], "zone": _zone_of(cx, cy, w, h, box), "conf": round(float(sc) * 100.0, 1)})
                return "rapidocr_onnxruntime", tokens
    return "unavailable", []


def _summarize_ocr(img_path: Path, w: int, h: int, box: tuple[int, int, int, int] | None) -> dict[str, Any]:
    engine, raw_tokens = _yield_ocr_tokens(img_path, w, h, box)
    tick_zones = frozenset({"left_axis_zone", "bottom_axis_zone", "right_axis_zone"})
    ticks, labels = [], []
    for tok in raw_tokens:
        clean = tok["text"].replace("−", "-").replace(",", "")
        if _TICK_NUM_RE.match(clean) and tok["zone"] in tick_zones:
            ticks.append(tok | {"numeric_value": float(clean)})
        else:
            labels.append(tok)
    ticks, labels = ticks[:36], labels[:36]
    return {"engine": engine, "tokens_count": len(ticks) + len(labels), "axis_tick_candidates": ticks, "text_labels": labels}


def _scan_raster_geometry(arr: Any, card: VisualAuditCard) -> tuple[int, int, int, int] | None:
    h, w, _ = arr.shape
    gray = arr.mean(axis=2)
    if float((gray < 245).mean()) < 0.002:
        card.anomalies.append({"kind": "nearly_blank_or_overexposed", "detail": "Non-white coverage < 0.2%"})
    elif float((gray < 35).mean()) > 0.92:
        card.anomalies.append({"kind": "dark_field_or_underexposed", "detail": "Dark pixel ratio > 92%"})

    dark = gray < 95
    h_rows, v_cols = np.where(dark.mean(axis=1) >= 0.24)[0], np.where(dark.mean(axis=0) >= 0.24)[0]
    box_t: tuple[int, int, int, int] | None = None
    if len(h_rows) and len(v_cols):
        x0 = int(v_cols[0])
        x1 = int(v_cols[-1]) if (len(v_cols) >= 2 and int(v_cols[-1]) - x0 >= int(0.22 * w)) else (w - 1)
        y0 = int(h_rows[0]) if (len(h_rows) >= 2 and int(h_rows[-1]) - int(h_rows[0]) >= int(0.22 * h)) else 0
        y1 = int(h_rows[-1])
        if (x1 - x0) >= 30 and (y1 - y0) >= 30:
            box_t = (x0, y0, x1, y1)
            card.plot_box_candidate_px = list(box_t)

    vg = int(((gray > 248).mean(axis=0)[int(w * 0.25) : int(w * 0.75)] > 0.985).sum()) >= max(6, int(0.015 * w))
    hg = int(((gray > 248).mean(axis=1)[int(h * 0.25) : int(h * 0.75)] > 0.985).sum()) >= max(6, int(0.015 * h))
    card.panel_layout_hint = {(True, True): "multi_panel_grid", (True, False): "multi_panel_horizontal", (False, True): "multi_panel_vertical"}.get((vg, hg), "single_panel_or_compact")

    rx0, ry0, rx1, ry1 = box_t or (0, 0, w - 1, h - 1)
    roi = arr[ry0 : ry1 + 1, rx0 : rx1 + 1, :]
    sy, sx = max(1, roi.shape[0] // 160), max(1, roi.shape[1] // 160)
    sub = roi[::sy, ::sx, :]
    sat = sub.max(axis=2).astype(np.int16) - sub.min(axis=2).astype(np.int16)
    lum = sub.mean(axis=2)
    ys_i, xs_i = np.where((sat >= 42) & (lum > 18) & (lum < 238))
    if len(xs_i):
        pix = sub[ys_i, xs_i, :]
        _, inv, cnts = np.unique((pix // 32) * 32 + 16, axis=0, return_inverse=True, return_counts=True)
        card.series_color_clusters = [
            {
                "hex": f"#{int(med[0]):02X}{int(med[1]):02X}{int(med[2]):02X}",
                "share_pct": round(float(cnts[ci]) / float(len(xs_i)) * 100.0, 1),
                "x_span_px": [int((xs_i[cm] * sx + rx0).min()), int((xs_i[cm] * sx + rx0).max())],
                "y_span_px": [int((ys_i[cm] * sy + ry0).min()), int((ys_i[cm] * sy + ry0).max())],
            }
            for ci in np.argsort(-cnts)[:6]
            if (cm := (inv == ci)).any() and (med := np.median(pix[cm], axis=0).astype(int)) is not None
        ]

    border_sat = np.concatenate((arr[0].max(1) - arr[0].min(1), arr[-1].max(1) - arr[-1].min(1), arr[:, 0].max(1) - arr[:, 0].min(1), arr[:, -1].max(1) - arr[:, -1].min(1)))
    if float((border_sat >= 55).mean()) > 0.04:
        card.anomalies.append({"kind": "possible_border_clipping", "detail": "Saturated pixels touch outer boundary"})

    band_y0 = int(h * 0.78)
    band = gray[band_y0:, :]
    dark_bg = float(band.mean()) < 100.0
    bmask = (band > 225) if dark_bg else (band < 30)
    raw_bars = sorted(
        (
            (int(en - st), int(st), int(en), band_y0 + r_i)
            for r_i in range(bmask.shape[0])
            if bmask[r_i].any()
            for edges_r in (np.diff(np.concatenate(([0], bmask[r_i].view(np.int8), [0]))),)
            for st, en in zip(np.where(edges_r == 1)[0], np.where(edges_r == -1)[0])
            if max(20, int(0.04 * w)) <= int(en - st) <= int(0.45 * w)
        ),
        key=lambda t: (-t[0], t[3]),
    )
    for slen, st, en, yp in raw_bars:
        if all(abs(yp - k["y_px"]) > 12 for k in card.scalebar_line_candidates_px):
            card.scalebar_line_candidates_px.append({"x_start_px": st, "x_end_px": en, "y_px": yp, "pixel_length": slen, "polarity": "bright_on_dark" if dark_bg else "dark_on_light"})
        if len(card.scalebar_line_candidates_px) >= 2:
            break
    return box_t


class VisualMetrologyProbe:
    """Unified visual scanner + curve/peak/bar pixel metrology toolkit."""

    @staticmethod
    def probe_capabilities() -> dict[str, Any]:
        return {
            "python_modules": {m: importlib.util.find_spec(m) is not None for m in ("PIL", "numpy", "scipy", "fitz", "pypdf", "pdfplumber", "cv2", "rapidocr_onnxruntime")},
            "cli_tools": {c: shutil.which(c) is not None for c in ("tesseract", "ocr-tool", "pdftotext", "pdftoppm")},
        }

    @classmethod
    def inspect_visual_file(cls, path: Path, rel_path: str) -> dict[str, Any]:
        return _probe_svg(path, rel_path) if path.suffix.lower() in VECTOR_EXTS else cls._inspect_raster(path, rel_path)

    @classmethod
    def _inspect_raster(cls, img_path: Path, rel_path: str) -> dict[str, Any]:
        sz = img_path.stat().st_size if img_path.is_file() else 0
        card = VisualAuditCard(img_path.name, rel_path, img_path.suffix.lstrip(".").lower(), sz, digest_file_sha256(img_path) if sz > 0 else "")
        if sz == 0:
            card.status = "empty_or_corrupt"
            card.anomalies.append({"kind": "empty_image", "detail": f"{img_path.name} is 0 bytes"})
            return asdict(card)
        if Image is None:
            head = img_path.read_bytes()[:24]
            if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n":
                card.width_px, card.height_px = struct.unpack(">II", head[16:24])
            card.status = "pillow_unavailable"
            return asdict(card)
        try:
            with Image.open(img_path) as im:
                if isinstance(dpi := im.info.get("dpi"), (tuple, list)) and len(dpi) >= 2:
                    card.dpi_metadata = [round(float(dpi[0]), 2), round(float(dpi[1]), 2)]
                card.color_mode = im.mode
                rgb = im.convert("RGB")
                card.width_px, card.height_px = rgb.size
                if card.width_px < 120 or card.height_px < 120:
                    card.anomalies.append({"kind": "low_resolution", "detail": f"{card.width_px}x{card.height_px} px < 120 px"})
                card.tiff_physical_scale = _decode_tiff_scale(img_path)
                box_t = _scan_raster_geometry(np.asarray(rgb, dtype=np.uint8), card) if (np is not None and card.width_px >= 32 and card.height_px >= 32) else None
                card.ocr_summary = _summarize_ocr(img_path, card.width_px, card.height_px, box_t)
        except Exception as exc:
            card.status = "empty_or_corrupt"
            card.anomalies.append({"kind": "image_decode_failed", "detail": f"{type(exc).__name__}: {exc}"})
        return asdict(card)

    @staticmethod
    def _fit_axis(anchors: list[tuple[float, float]], scale: str) -> tuple[float, float]:
        fit = compute_ols(tuple(p[0] for p in anchors), tuple(math.log10(p[1]) if scale == "log10" else p[1] for p in anchors))
        return fit.slope, fit.intercept

    @staticmethod
    def _color_mask(img_path: Path, box: list[int], hex_code: str, tol: int = 55) -> tuple[Any, tuple[int, int, int, int]]:
        if (rgb := _hex_to_rgb(hex_code)) is None:
            raise ValueError(f"Invalid hex color: {hex_code}")
        if Image is None or np is None:
            raise RuntimeError("PIL and numpy are required for raster measurement")
        with Image.open(img_path) as im:
            arr = np.asarray(im.convert("RGB"), dtype=np.int16)
        h, w, _ = arr.shape
        x0, y0, x1, y1 = max(0, min(int(box[0]), w - 1)), max(0, min(int(box[1]), h - 1)), max(0, min(int(box[2]), w - 1)), max(0, min(int(box[3]), h - 1))
        roi = arr[y0 : y1 + 1, x0 : x1 + 1, :]
        dist = sum(np.abs(roi[:, :, c] - rgb[c]) for c in range(3))
        return (dist <= tol * 3), (x0, y0, x1, y1)

    @classmethod
    def measure_curve(cls, img_path: Path, box: list[int], x_anchors: list[tuple[float, float]], y_anchors: list[tuple[float, float]], color_hex: str, x_scale: str = "linear", y_scale: str = "linear", samples: int = 8) -> dict[str, Any]:
        try:
            mask, (x0, y0, _, _) = cls._color_mask(img_path, box, color_hex)
            sx, ix = cls._fit_axis(x_anchors, x_scale)
            sy, iy = cls._fit_axis(y_anchors, y_scale)
        except Exception as exc:
            return {"ok": False, "kind": "curve", "error": str(exc)}

        w = mask.shape[1]
        pad = max(2, int(0.02 * w)) if w > 10 else 0
        cols = np.linspace(pad, max(pad, w - 1 - pad), max(2, samples)).astype(int)
        half_y = f"±{((10.0 ** (0.5 * abs(sy)) - 1.0) * 100.0):.2f}%" if y_scale == "log10" else f"±{0.5 * abs(sy):.4g}"
        pts = [
            {
                "px": [round(px := float(c) + x0, 1), round(py := float(np.median(ys)) + y0, 1)],
                "x_value": round((10.0 ** (sx * px + ix)) if x_scale == "log10" else (sx * px + ix), 4),
                "y_value": round((10.0 ** (sy * py + iy)) if y_scale == "log10" else (sy * py + iy), 4),
                "half_pixel_y": half_y,
            }
            for c in cols
            if len(ys := np.where(mask[:, max(0, int(c) - 1) : min(w, int(c) + 2)])[0])
        ]
        return {"ok": True, "kind": "curve", "image": img_path.name, "color": color_hex.upper(), "points": pts, "count": len(pts)}

    @classmethod
    def measure_peaks(cls, img_path: Path, box: list[int], x_anchors: list[tuple[float, float]], y_anchors: list[tuple[float, float]], color_hex: str, x_scale: str = "linear", y_scale: str = "linear", max_peaks: int = 5) -> dict[str, Any]:
        try:
            mask, (x0, y0, _, _) = cls._color_mask(img_path, box, color_hex)
            sx, ix = cls._fit_axis(x_anchors, x_scale)
            sy, iy = cls._fit_axis(y_anchors, y_scale)
        except Exception as exc:
            return {"ok": False, "kind": "peaks", "error": str(exc)}

        trace = [
            (
                (10.0 ** (sx * (col + x0) + ix)) if x_scale == "log10" else (sx * (col + x0) + ix),
                (10.0 ** (sy * (float(np.median(ys)) + y0) + iy)) if y_scale == "log10" else (sy * (float(np.median(ys)) + y0) + iy),
            )
            for col in range(mask.shape[1])
            if len(ys := np.where(mask[:, col])[0])
        ]
        if len(trace) < 5:
            return {"ok": True, "kind": "peaks", "image": img_path.name, "peaks": [], "note": "too_few_trace_columns"}

        xs_d, ys_d = [p[0] for p in trace], [p[1] for p in trace]
        base = float(np.percentile(ys_d, 10))
        win = max(2, len(ys_d) // 40)
        cands = sorted(
            (
                {
                    "x_peak": round(xs_d[i], 3),
                    "y_peak": round(ys_d[i], 4),
                    "prominence": round(ys_d[i] - base, 4),
                    "fwhm": round(
                        abs(
                            next((xs_d[j] for j in range(i, len(ys_d)) if ys_d[j] <= base + 0.5 * (ys_d[i] - base)), xs_d[-1])
                            - next((xs_d[j] for j in range(i, -1, -1) if ys_d[j] <= base + 0.5 * (ys_d[i] - base)), xs_d[0])
                        ),
                        3,
                    ),
                }
                for i in range(win, len(ys_d) - win)
                if ys_d[i] >= max(ys_d[i - win : i + win + 1]) and ys_d[i] > base
            ),
            key=lambda pk: -pk["prominence"],
        )
        kept: list[dict[str, Any]] = []
        min_gap = abs(xs_d[-1] - xs_d[0]) * 0.03
        for pk in cands:
            if all(abs(pk["x_peak"] - m["x_peak"]) >= min_gap for m in kept):
                kept.append(pk)
            if len(kept) >= max_peaks:
                break
        return {"ok": True, "kind": "peaks", "image": img_path.name, "baseline_est": round(base, 4), "peaks": kept}

    @classmethod
    def measure_bars(cls, img_path: Path, box: list[int], y_anchors: list[tuple[float, float]], color_hex: str, y_scale: str = "linear") -> dict[str, Any]:
        try:
            mask, (x0, y0, _, _) = cls._color_mask(img_path, box, color_hex)
            sy, iy = cls._fit_axis(y_anchors, y_scale)
            with Image.open(img_path) as im:
                gray_roi = np.asarray(im.convert("L"), dtype=np.uint8)[y0 : y0 + mask.shape[0], x0 : x0 + mask.shape[1]]
        except Exception as exc:
            return {"ok": False, "kind": "bars", "error": str(exc)}

        active = mask.sum(axis=0) >= max(4, int(0.03 * mask.shape[0]))
        trans = np.diff(np.concatenate(([0], active.view(np.int8), [0])))
        val_of = lambda py: round((10.0 ** (sy * py + iy)) if y_scale == "log10" else (sy * py + iy), 4)
        bars = [
            {
                "bar_index": idx,
                "x_center_px": round(float(cx := int((st + en) // 2)) + x0, 1),
                "top_y_px": round(top_py := float(ys.min()) + y0, 1),
                "bar_value": val_of(top_py),
                "upper_whisker_value": val_of(float(wy.min()) + y0) if len(wy := np.where(gray_roi[: max(1, int(ys.min())), max(0, cx - 2) : min(mask.shape[1], cx + 3)] < 80)[0]) else None,
            }
            for idx, (st, en) in enumerate(zip(np.where(trans == 1)[0], np.where(trans == -1)[0]), 1)
            if (en - st) >= 4 and len(ys := np.where(mask[:, st:en])[0])
        ]
        return {"ok": True, "kind": "bars", "image": img_path.name, "bars": bars, "count": len(bars)}
