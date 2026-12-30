"""Multi-format media, table, corpus, TIFF scale-bar, OCR tick, and SVG/raster harvester."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .schema_types import (
    ImageDiagnostic,
    PassageAnchor,
    ScaleBarRecord,
    TableSnapshot,
    normalize_case_meta,
    normalize_figure_id,
    parse_error_bar_type,
    parse_number,
)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".svg"}
TEXT_EXTS = {".md", ".txt", ".tex", ".rst"}
TABLE_EXTS = {".csv", ".tsv"}
HTML_EXTS = {".html", ".htm"}

_FIG_REF_RE = re.compile(
    r"\b(?:Extended\s+Data\s+Figs?\.?|Extended\s+Data\s+Figures?|Figures?|Figs?\.?)\s*([S]?\d+)([a-z])?\b"
    r"|(?:附图|图)\s*([S]?\d+)([a-z])?",
    re.I,
)
_SCALEBAR_RE = re.compile(
    r"(?:scale\s*bars?\s*(?:=|is|of|:|represents?|indicates?)?\s*|比例尺\s*(?:为|=|:|约)?\s*)"
    r"(\d+(?:\.\d+)?)\s*(nm|µm|μm|um|mm|cm|Å|angstrom)\b"
    r"|(\d+(?:\.\d+)?)\s*(nm|µm|μm|um|mm|cm|Å)\s*(?:scale\s*bars?|比例尺)",
    re.I,
)
_ERRBAR_CUE_RE = re.compile(r"(error\s*bars?|误差棒|误差线)", re.I)
_ERRBAR_UNSPEC_RE = re.compile(r"(not\s+specified|unspecified|not\s+defined|未说明|未注明|未明确)", re.I)
_SAMPLE_N_RE = re.compile(
    r"\bn\s*=\s*(\d+)\b|\b(three|four|five|six|seven|eight|nine|ten)\s+(?:[a-z]+\s+)?(?:electrodes?|cells?|replicates?|samples?|trials?|mice)\b",
    re.I,
)
_NUM_TICK_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$")
_SECRET_LINE_RE = re.compile(r"(?:asp_[A-Za-z0-9_\-]{12,}|cpk_[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9]{12,}|ghp_[A-Za-z0-9]{20,})")
_WORD_NUM = {"three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def sha256_bytes_hex(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def probe_capabilities() -> dict[str, bool]:
    caps: dict[str, bool] = {}
    for mod in ("PIL", "numpy", "scipy", "fitz", "pypdf", "pdfplumber", "pytesseract"):
        try:
            __import__(mod)
            caps[mod] = True
        except ImportError:
            caps[mod] = False
    caps["tesseract_cli"] = shutil.which("tesseract") is not None
    caps["pdftotext_cli"] = shutil.which("pdftotext") is not None
    caps["pdftoppm_cli"] = shutil.which("pdftoppm") is not None
    return caps


def decode_tiff_physical_scale(raw: bytes) -> dict[str, Any]:
    """Pure-stdlib 3-tier TIFF/OME-TIFF/ImageJ physical pixel-size decoder."""
    if len(raw) < 8:
        return {}
    endian = "<" if raw[:2] == b"II" else (">" if raw[:2] == b"MM" else "")
    if not endian:
        return {}
    magic, ifd_offset = struct.unpack(endian + "HI", raw[2:8])
    if magic != 42 or ifd_offset <= 0 or ifd_offset + 2 > len(raw):
        return {}

    entry_count = struct.unpack(endian + "H", raw[ifd_offset : ifd_offset + 2])[0]
    tags: dict[int, Any] = {}
    type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}

    pos = ifd_offset + 2
    for _ in range(min(entry_count, 256)):
        if pos + 12 > len(raw):
            break
        tag, typ, count, val_off = struct.unpack(endian + "HHII", raw[pos : pos + 12])
        pos += 12
        unit_sz = type_sizes.get(typ, 0)
        if not unit_sz:
            continue
        byte_len = count * unit_sz
        if byte_len <= 4:
            chunk = raw[pos - 4 : pos - 4 + byte_len]
        else:
            if val_off + byte_len > len(raw):
                continue
            chunk = raw[val_off : val_off + byte_len]

        if typ == 2:
            tags[tag] = chunk.rstrip(b"\x00").decode("utf-8", errors="replace")
        elif typ == 3 and count >= 1:
            tags[tag] = struct.unpack(endian + "H", chunk[:2])[0]
        elif typ == 4 and count >= 1:
            tags[tag] = struct.unpack(endian + "I", chunk[:4])[0]
        elif typ == 5 and len(chunk) >= 8:
            num, den = struct.unpack(endian + "II", chunk[:8])
            if den != 0:
                tags[tag] = num / den

    out: dict[str, Any] = {}
    if 256 in tags and 257 in tags:
        out["width"] = int(tags[256])
        out["height"] = int(tags[257])

    desc = str(tags.get(270) or "")
    xres = tags.get(282)
    res_unit = tags.get(296)

    # Tier 1: OME-XML PhysicalSizeX
    m_ome = re.search(r'PhysicalSizeX\s*=\s*"([^"]+)"', desc)
    if m_ome:
        val = parse_number(m_ome.group(1))
        m_u = re.search(r'PhysicalSizeXUnit\s*=\s*"([^"]+)"', desc)
        unit = (m_u.group(1) if m_u else "µm").replace("μ", "µ")
        if val and val > 0:
            factor = {"nm": 1e-3, "µm": 1.0, "um": 1.0, "mm": 1e3}.get(unit, 1.0)
            out.update(
                {
                    "tier": "OME-TIFF",
                    "raw_pixel_size": val,
                    "raw_unit": unit,
                    "um_per_pixel": round(val * factor, 8),
                }
            )
            return out

    # Tier 2: ImageJ metadata (XResolution stores pixels per declared unit)
    if "ImageJ=" in desc and isinstance(xres, (int, float)) and xres > 0:
        m_iju = re.search(r"unit\s*=\s*([^\r\n]+)", desc, re.I)
        raw_u = (m_iju.group(1).strip() if m_iju else "um").replace("\xb5", "µ").replace("μ", "µ")
        px_sz = 1.0 / float(xres)
        factor = {"nm": 1e-3, "µm": 1.0, "um": 1.0, "mm": 1e3}.get(raw_u.lower(), 1.0)
        out.update(
            {
                "tier": "ImageJ",
                "raw_pixel_size": round(px_sz, 8),
                "raw_unit": raw_u,
                "um_per_pixel": round(px_sz * factor, 8),
            }
        )
        return out

    # Tier 3: Baseline TIFF 6.0 XResolution + ResolutionUnit (2=inch, 3=cm)
    if isinstance(xres, (int, float)) and xres > 0 and res_unit in (2, 3):
        um_per_unit = 25400.0 if res_unit == 2 else 10000.0
        um_per_px = um_per_unit / float(xres)
        out.update(
            {
                "tier": "TIFF6_Baseline",
                "x_resolution": round(float(xres), 4),
                "resolution_unit": "inch" if res_unit == 2 else "cm",
                "um_per_pixel": round(um_per_px, 8),
            }
        )
    return out


def _read_header_dims(raw: bytes, ext: str) -> tuple[int, int, str]:
    if ext == ".png" and len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", raw[16:24])
        return w, h, "PNG"
    if ext in {".jpg", ".jpeg"} and raw[:2] == b"\xff\xd8":
        idx = 2
        while idx + 9 < len(raw):
            if raw[idx] != 0xFF:
                idx += 1
                continue
            marker = raw[idx + 1]
            idx += 2
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", raw[idx + 3 : idx + 7])
                return w, h, "JPEG"
            if idx + 2 > len(raw):
                break
            seg_len = struct.unpack(">H", raw[idx : idx + 2])[0]
            idx += max(seg_len, 2)
        return 0, 0, "JPEG"
    if ext == ".gif" and len(raw) >= 10 and raw[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", raw[6:10])
        return w, h, "GIF"
    if ext == ".bmp" and len(raw) >= 26 and raw[:2] == b"BM":
        w, h = struct.unpack("<ii", raw[18:26])
        return abs(w), abs(h), "BMP"
    if ext in {".tif", ".tiff"}:
        meta = decode_tiff_physical_scale(raw)
        return int(meta.get("width", 0)), int(meta.get("height", 0)), "TIFF"
    return 0, 0, ext.lstrip(".").upper() or "UNKNOWN"


def _inspect_svg_file(path: Path) -> tuple[int, int, list[int], list[str], list[str], str]:
    """Pure-stdlib SVG geometry, color palette, plot-box, and text label parser."""
    txt = path.read_text(encoding="utf-8", errors="replace")
    width, height = 0, 0
    plot_box: list[int] = []
    colors: list[str] = []
    texts: list[str] = []
    try:
        root = ET.fromstring(txt)
    except ET.ParseError:
        return width, height, plot_box, colors, texts, "empty_or_corrupt"

    vb = root.attrib.get("viewBox", "")
    parts = [parse_number(p) for p in re.split(r"[\s,]+", vb.strip()) if p.strip()]
    if len(parts) == 4 and parts[2] and parts[3]:
        width, height = int(round(parts[2])), int(round(parts[3]))
    else:
        w_n = parse_number(root.attrib.get("width"))
        h_n = parse_number(root.attrib.get("height"))
        width, height = int(round(w_n or 0)), int(round(h_n or 0))

    seen_colors: set[str] = set()
    best_rect_area = 0.0
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        for attr in ("stroke", "fill"):
            val = str(elem.attrib.get(attr) or "").strip()
            if re.fullmatch(r"#[0-9a-fA-F]{6}", val):
                up = val.upper()
                if up not in {"#FFFFFF", "#000000", "#F8F8F8", "#CCCCCC", "#DDDDDD", "#EEEEEE"}:
                    seen_colors.add(up)
        if tag == "rect":
            rx = parse_number(elem.attrib.get("x")) or 0.0
            ry = parse_number(elem.attrib.get("y")) or 0.0
            rw = parse_number(elem.attrib.get("width")) or 0.0
            rh = parse_number(elem.attrib.get("height")) or 0.0
            area = rw * rh
            full_area = max(width * height, 1)
            if 0.15 * full_area <= area <= 0.92 * full_area and area > best_rect_area:
                best_rect_area = area
                plot_box = [int(round(rx)), int(round(ry)), int(round(rx + rw)), int(round(ry + rh))]
        elif tag == "text":
            content = "".join(elem.itertext()).strip()
            if content:
                texts.append(content)
    colors = sorted(seen_colors)[:8]
    return width, height, plot_box, colors, texts[:40], "ok"


def _assign_ocr_zone(cx: float, cy: float, width: int, height: int, box: list[int]) -> str:
    if len(box) == 4:
        bx0, by0, bx1, by1 = box
        if cx < bx0:
            return "left_axis_zone"
        if cx > bx1:
            return "right_axis_zone"
        if cy > by1:
            return "bottom_axis_zone"
        if cy < by0:
            return "top_title_zone"
        return "inside_plot_zone"
    if cx < 0.16 * width:
        return "left_axis_zone"
    if cy > 0.84 * height:
        return "bottom_axis_zone"
    if cy < 0.14 * height:
        return "top_title_zone"
    return "inside_plot_zone"


def _probe_ocr_ticks(path: Path, width: int, height: int, plot_box: list[int]) -> tuple[list[dict[str, Any]], list[str]]:
    """Run zone-aware TSV OCR via tesseract CLI if available, else fall back to pytesseract tokens."""
    ticks: list[dict[str, Any]] = []
    tokens: list[str] = []
    tess = shutil.which("tesseract")
    if tess:
        try:
            proc = subprocess.run(
                [tess, str(path), "stdout", "--psm", "11", "tsv"],
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t"):
                    txt = str(row.get("text") or "").strip()
                    if not txt:
                        continue
                    try:
                        conf = float(row.get("conf") or -1)
                        lx = int(float(row.get("left") or 0))
                        ty = int(float(row.get("top") or 0))
                        bw = int(float(row.get("width") or 0))
                        bh = int(float(row.get("height") or 0))
                    except ValueError:
                        continue
                    if conf < 25.0:
                        continue
                    cx = round(lx + bw * 0.5, 1)
                    cy = round(ty + bh * 0.5, 1)
                    zone = _assign_ocr_zone(cx, cy, width, height, plot_box)
                    clean_num = txt.replace("−", "-").replace(",", "")
                    if _NUM_TICK_RE.match(clean_num) and zone in {"left_axis_zone", "bottom_axis_zone", "right_axis_zone"}:
                        ticks.append({"text": txt, "value": float(clean_num), "center": [cx, cy], "zone": zone})
                    else:
                        tokens.append(txt)
                return ticks[:24], tokens[:30]
        except Exception:
            pass

    try:
        import pytesseract  # type: ignore

        raw_ocr = pytesseract.image_to_string(str(path), timeout=8)
        tokens = [t.strip() for t in re.split(r"[\s,;]+", raw_ocr) if t.strip()][:30]
    except (ImportError, Exception):
        pass
    return ticks, tokens


def _find_scalebar_lines(gray_arr: Any, width: int, height: int) -> list[dict[str, Any]]:
    """Detect high-contrast horizontal scale-bar line candidates in the lower 22% band."""
    try:
        import numpy as np  # type: ignore
    except ImportError:
        return []
    low_y0 = int(height * 0.78)
    band = gray_arr[low_y0:, :]
    if band.size == 0:
        return []
    dark_bg = float(band.mean()) < 100.0
    mask = (band > 225) if dark_bg else (band < 30)
    raw_hits: list[tuple[int, int, int, int]] = []
    min_len = max(18, int(0.04 * width))
    max_len = int(0.45 * width)
    for r_off in range(mask.shape[0]):
        row_b = mask[r_off]
        if not row_b.any():
            continue
        edges = np.diff(np.concatenate(([0], row_b.astype(np.int8), [0])))
        starts = np.where(edges == 1)[0]
        ends = np.where(edges == -1)[0]
        for st, en in zip(starts, ends):
            seg = int(en - st)
            if min_len <= seg <= max_len:
                raw_hits.append((seg, int(st), int(en), low_y0 + r_off))
    raw_hits.sort(key=lambda item: (-item[0], item[3]))
    kept: list[dict[str, Any]] = []
    for seg, st, en, y_pos in raw_hits:
        if all(abs(y_pos - k["y_px"]) > 12 for k in kept):
            kept.append(
                {
                    "x_start_px": st,
                    "x_end_px": en,
                    "y_px": y_pos,
                    "pixel_length": seg,
                    "polarity": "bright_on_dark" if dark_bg else "dark_on_light",
                }
            )
        if len(kept) >= 2:
            break
    return kept


def _inspect_raster_optional(
    path: Path,
) -> tuple[int, int, str, list[int], dict[str, int], list[str], str, list[dict[str, Any]], list[str], list[dict[str, Any]], list[str]]:
    """Optional PIL+numpy visual probe with safe graceful degradation."""
    plot_box: list[int] = []
    margin_ink: dict[str, int] = {}
    colors: list[str] = []
    subpanel = "single_or_unchecked"
    scalebar_cands: list[dict[str, Any]] = []
    flags: list[str] = []
    ocr_ticks: list[dict[str, Any]] = []
    ocr_tokens: list[str] = []
    w, h = 0, 0
    status = "ok"

    try:
        from PIL import Image  # type: ignore
        import numpy as np  # type: ignore
    except ImportError:
        return w, h, "pillow_unavailable", plot_box, margin_ink, colors, subpanel, scalebar_cands, flags, ocr_ticks, ocr_tokens

    try:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            arr = np.asarray(rgb, dtype=np.uint8)
    except Exception as exc:
        flags.append(f"image_decode_failed:{type(exc).__name__}")
        return 0, 0, "empty_or_corrupt", plot_box, margin_ink, colors, subpanel, scalebar_cands, flags, ocr_ticks, ocr_tokens

    if min(w, h) < 120:
        flags.append(f"low_resolution({w}x{h})")
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    white_frac = float((gray > 245).mean())
    dark_frac = float((gray < 15).mean())
    if white_frac > 0.996:
        flags.append("mostly_blank_or_overexposed")
    if dark_frac > 0.90:
        flags.append("heavily_dark_or_inverted")

    border_ink = (
        (gray[0, :] < 200).mean() > 0.25
        or (gray[-1, :] < 200).mean() > 0.25
        or (gray[:, 0] < 200).mean() > 0.25
        or (gray[:, -1] < 200).mean() > 0.25
    )
    if border_ink:
        flags.append("border_ink_possible_crop")

    dark_mask = gray < 120
    row_proj = dark_mask.mean(axis=1)
    col_proj = dark_mask.mean(axis=0)
    cand_rows = [i for i, v in enumerate(row_proj) if v > 0.24]
    cand_cols = [i for i, v in enumerate(col_proj) if v > 0.24]
    if len(cand_rows) >= 2 and len(cand_cols) >= 2:
        x0, x1 = int(cand_cols[0]), int(cand_cols[-1])
        y0, y1 = int(cand_rows[0]), int(cand_rows[-1])
        if (x1 - x0) > w * 0.2 and (y1 - y0) > h * 0.2:
            plot_box = [x0, y0, x1, y1]
            margin_ink = {
                "left": int((gray[:, :x0] < 200).sum()) if x0 > 0 else 0,
                "right": int((gray[:, x1 + 1 :] < 200).sum()) if x1 + 1 < w else 0,
                "top": int((gray[:y0, :] < 200).sum()) if y0 > 0 else 0,
                "bottom": int((gray[y1 + 1 :, :] < 200).sum()) if y1 + 1 < h else 0,
            }

    mid_r = (gray[int(h * 0.25) : int(h * 0.75), :] > 248).mean(axis=1)
    mid_c = (gray[:, int(w * 0.25) : int(w * 0.75)] > 248).mean(axis=0)
    has_h_gap = bool((mid_r > 0.985).sum() >= max(6, int(h * 0.02)))
    has_v_gap = bool((mid_c > 0.985).sum() >= max(6, int(w * 0.02)))
    if has_h_gap and has_v_gap:
        subpanel = "multi_panel_grid"
    elif has_v_gap:
        subpanel = "multi_panel_horizontal"
    elif has_h_gap:
        subpanel = "multi_panel_vertical"
    else:
        subpanel = "single_panel_likely"

    rx0, ry0, rx1, ry1 = plot_box if len(plot_box) == 4 else (0, 0, w - 1, h - 1)
    roi = arr[ry0 : ry1 + 1, rx0 : rx1 + 1]
    sub = roi[:: max(1, roi.shape[0] // 200), :: max(1, roi.shape[1] // 200)].reshape(-1, 3)
    spread = sub.max(axis=1).astype(int) - sub.min(axis=1).astype(int)
    lum = sub.mean(axis=1)
    sat = sub[(spread > 38) & (lum < 240) & (lum > 18)]
    if len(sat) > 10:
        quant = (sat // 24) * 24 + 12
        uniq, inv, counts = np.unique(quant, axis=0, return_inverse=True, return_counts=True)
        order = np.argsort(-counts)
        for idx in order[:6]:
            med = np.median(sat[inv == idx], axis=0).astype(int)
            colors.append(f"#{int(med[0]):02X}{int(med[1]):02X}{int(med[2]):02X}")

    scalebar_cands = _find_scalebar_lines(gray, w, h)
    ocr_ticks, ocr_tokens = _probe_ocr_ticks(path, w, h, plot_box)
    return w, h, status, plot_box, margin_ink, colors, subpanel, scalebar_cands, flags, ocr_ticks, ocr_tokens


def inspect_image_asset(path: Path, base_dir: Path) -> ImageDiagnostic:
    raw = path.read_bytes()
    ext = path.suffix.lower()
    rel = path.relative_to(base_dir).as_posix()
    digest = sha256_bytes_hex(raw) if raw else ""

    if len(raw) == 0:
        return ImageDiagnostic(
            filename=path.name,
            rel_path=rel,
            sha256="",
            format_name=ext.lstrip(".").upper() or "UNKNOWN",
            width=0,
            height=0,
            status="empty_or_corrupt",
            quality_flags=["empty_image_0_bytes"],
        )

    if ext == ".svg":
        w, h, pbox, colors, texts, st = _inspect_svg_file(path)
        flags = ["svg_parse_failed"] if st != "ok" else []
        return ImageDiagnostic(
            filename=path.name,
            rel_path=rel,
            sha256=digest,
            format_name="SVG",
            width=w,
            height=h,
            status=st,
            plot_box_hint=pbox,
            dominant_colors=colors,
            subpanel_hint="vector_svg",
            svg_text_hints=texts,
            quality_flags=flags,
        )

    w, h, fmt = _read_header_dims(raw, ext)
    tiff_scale = decode_tiff_physical_scale(raw) if ext in {".tif", ".tiff"} else {}
    rw, rh, rst, pbox, mink, colors, subpanel, sbcands, flags, ocr_ticks, ocr_tokens = _inspect_raster_optional(path)
    eff_w = rw or w
    eff_h = rh or h
    if rst == "pillow_unavailable" and eff_w == 0 and eff_h == 0:
        rst = "empty_or_corrupt"
        flags.append("unrecognized_image_header")
    return ImageDiagnostic(
        filename=path.name,
        rel_path=rel,
        sha256=digest,
        format_name=fmt,
        width=eff_w,
        height=eff_h,
        status=rst,
        plot_box_hint=pbox,
        margin_ink=mink,
        dominant_colors=colors,
        subpanel_hint=subpanel,
        tiff_scale=tiff_scale,
        scalebar_candidates=sbcands,
        ocr_ticks=ocr_ticks,
        ocr_tokens=ocr_tokens,
        quality_flags=flags,
    )


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    if len(h) != 6:
        return (0, 114, 178)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _fit_simple_axis(anchors: list[tuple[float, float]], scale: str) -> tuple[float, float, float]:
    """Return (slope, intercept, half_pixel_delta) mapping pixel -> linear or log10 value."""
    xs = [float(p) for p, _ in anchors]
    ys = [math.log10(float(v)) for _, v in anchors] if scale == "log10" else [float(v) for _, v in anchors]
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 1e-12:
        raise ValueError("Degenerate pixel anchors (identical pixel coordinates).")
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    return slope, intercept, abs(slope) * 0.5


def digitize_series_curve(
    image_path: Path,
    plot_box: list[int],
    x_anchors: list[tuple[float, float]],
    y_anchors: list[tuple[float, float]],
    target_hex: str = "#0072B2",
    x_scale: str = "linear",
    y_scale: str = "linear",
    num_samples: int = 8,
    color_tolerance: float = 65.0,
) -> dict[str, Any]:
    """Sample calibrated (x, y) data points and endpoints from SVG vector paths or raster RGB curves."""
    if not image_path.is_file():
        return {"ok": False, "error": f"Image not found: {image_path}"}
    if len(plot_box) != 4 or len(x_anchors) < 2 or len(y_anchors) < 2:
        return {"ok": False, "error": "Requires 4-int plot_box and >=2 anchors per axis."}
    if x_scale == "log10" and any(v <= 0 for _, v in x_anchors):
        return {"ok": False, "error": "log10 x-axis requires strictly positive anchor values."}
    if y_scale == "log10" and any(v <= 0 for _, v in y_anchors):
        return {"ok": False, "error": "log10 y-axis requires strictly positive anchor values."}

    sx, bx, _ = _fit_simple_axis(x_anchors, x_scale)
    sy, by, dy_half = _fit_simple_axis(y_anchors, y_scale)
    x0, y0, x1, y1 = plot_box
    n_pts = max(2, min(int(num_samples), 40))

    def _px_to_data(px: float, py: float) -> dict[str, Any]:
        tx = sx * px + bx
        ty = sy * py + by
        xv = 10.0**tx if x_scale == "log10" else tx
        yv = 10.0**ty if y_scale == "log10" else ty
        if y_scale == "log10":
            rel_pct = (10.0**dy_half - 1.0) * 100.0
            ubound = f"±{rel_pct:.2f}% (±0.5 px)"
        else:
            ubound = f"±{dy_half:.4g} (±0.5 px)"
        return {
            "pixel_x": round(px, 2),
            "pixel_y": round(py, 2),
            "x_value": round(xv, 5),
            "y_value": round(yv, 5),
            "reading_source": "pixel_calibrated",
            "uncertainty_bound": ubound,
        }

    # Pure-stdlib SVG vector polyline/path extraction
    if image_path.suffix.lower() == ".svg":
        pts: list[tuple[float, float]] = []
        try:
            root = ET.fromstring(image_path.read_text(encoding="utf-8", errors="replace"))
            want = target_hex.strip().upper()
            for elem in root.iter():
                tag = elem.tag.split("}")[-1].lower()
                stroke = str(elem.attrib.get("stroke") or "").strip().upper()
                if stroke != want:
                    continue
                if tag == "polyline":
                    for pair in re.findall(r"(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)", elem.attrib.get("points", "")):
                        pts.append((float(pair[0]), float(pair[1])))
                elif tag == "path":
                    for pair in re.findall(r"(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)", elem.attrib.get("d", "")):
                        pts.append((float(pair[0]), float(pair[1])))
        except ET.ParseError as exc:
            return {"ok": False, "error": f"SVG parse error: {exc}"}
        in_box = [(px, py) for px, py in pts if x0 <= px <= x1 and y0 <= py <= y1]
        if not in_box:
            return {"ok": False, "error": f"No SVG curve vertices matched stroke {target_hex} inside plot_box."}
        in_box_sorted = sorted(in_box, key=lambda pair: pair[0])
        step = max(1, len(in_box_sorted) // n_pts)
        chosen = in_box_sorted[::step][:n_pts]
        return {
            "ok": True,
            "mode": "svg_vector",
            "target_color": target_hex,
            "endpoints": {
                "start": _px_to_data(*in_box_sorted[0]),
                "end": _px_to_data(*in_box_sorted[-1]),
            },
            "points": [_px_to_data(px, py) for px, py in chosen],
        }

    # Raster curve extraction (optional PIL + numpy)
    try:
        from PIL import Image  # type: ignore
        import numpy as np  # type: ignore

        with Image.open(image_path) as im:
            arr = np.asarray(im.convert("RGB"), dtype=np.float32)
    except ImportError:
        return {"ok": False, "error": "Raster curve digitization requires Pillow and numpy (not installed)."}
    except Exception as exc:
        return {"ok": False, "error": f"Failed to load raster image: {exc}"}

    tr, tg, tb = _hex_to_rgb(target_hex)
    crop = arr[max(0, y0) : min(arr.shape[0], y1 + 1), max(0, x0) : min(arr.shape[1], x1 + 1)]
    if crop.size == 0:
        return {"ok": False, "error": "Empty plot_box crop."}

    dist = np.sqrt((crop[:, :, 0] - tr) ** 2 + (crop[:, :, 1] - tg) ** 2 + (crop[:, :, 2] - tb) ** 2)
    mask = dist <= float(color_tolerance)
    xs_grid = np.linspace(0, crop.shape[1] - 1, n_pts).astype(int)
    samples: list[dict[str, Any]] = []
    half_win = max(1, crop.shape[1] // (n_pts * 4))
    for cx in xs_grid:
        lo = max(0, int(cx) - half_win)
        hi = min(crop.shape[1], int(cx) + half_win + 1)
        ys = np.where(mask[:, lo:hi])[0]
        if len(ys) == 0:
            continue
        med_y = float(np.median(ys))
        samples.append(_px_to_data(float(x0 + cx), float(y0 + med_y)))

    endpoints: dict[str, Any] = {}
    all_ys, all_xs = np.where(mask)
    if len(all_xs) > 0:
        for tag, col_t in (("start", int(all_xs.min())), ("end", int(all_xs.max()))):
            ys_e = all_ys[np.abs(all_xs - col_t) <= 1]
            endpoints[tag] = _px_to_data(float(x0 + col_t), float(y0 + float(np.median(ys_e))))

    return {
        "ok": len(samples) > 0,
        "mode": "raster_rgb",
        "target_color": target_hex,
        "matched_samples": len(samples),
        "endpoints": endpoints,
        "points": samples,
    }


class _SimpleHtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "table":
            self._in_table = True
            self._cur_table = []
        elif t == "tr" and self._in_table:
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._cur_row.append(" ".join("".join(self._buf).split()))
            self._in_cell = False
        elif t == "tr" and self._in_row:
            if any(c for c in self._cur_row):
                self._cur_table.append(self._cur_row)
            self._in_row = False
        elif t == "table" and self._in_table:
            if self._cur_table:
                self.tables.append(self._cur_table)
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._buf.append(data)


def _extract_markdown_tables(text: str, rel_path: str, start_idx: int) -> list[TableSnapshot]:
    tables: list[TableSnapshot] = []
    lines = text.splitlines()
    i = 0
    counter = start_idx
    while i < len(lines) - 1:
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in line and re.match(r"^\|?[\s:\-|\+]+\|?$", nxt) and "-" in nxt:
            headers = [c.strip() for c in line.strip("|").split("|")]
            rows: list[list[str]] = []
            j = i + 2
            while j < len(lines) and "|" in lines[j]:
                row = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                if any(row):
                    rows.append(row)
                j += 1
            if headers and rows:
                title = ""
                for back in range(max(0, i - 3), i):
                    if re.search(r"(table|表)\s*\d*", lines[back], re.I):
                        title = lines[back].strip("# ").strip()
                counter += 1
                tables.append(
                    TableSnapshot(
                        table_id=f"T{counter:02d}",
                        source_file=rel_path,
                        title=title or f"Markdown table in {Path(rel_path).name}",
                        headers=headers,
                        rows=rows,
                        source_format="markdown",
                    )
                )
            i = j
            continue
        i += 1
    return tables


def _extract_json_tables_and_text(jobj: Any, rel_path: str, start_idx: int) -> tuple[list[TableSnapshot], list[str]]:
    """Extract tables and text blocks from list-shaped or dict-shaped JSON (e.g., material.json)."""
    tables: list[TableSnapshot] = []
    texts: list[str] = []
    counter = start_idx

    def _consume_record_list(recs: list[Any], suffix: str) -> None:
        nonlocal counter
        dicts = [r for r in recs if isinstance(r, dict) and r]
        if not dicts:
            return
        hdrs = list(dict.fromkeys(str(k) for r in dicts for k in r.keys()))
        if not (2 <= len(hdrs) <= 32):
            return
        rows = [["" if r.get(k) is None else str(r.get(k)) for k in hdrs] for r in dicts[:250]]
        counter += 1
        tables.append(
            TableSnapshot(
                table_id=f"T{counter:02d}",
                source_file=f"{rel_path}{suffix}",
                title=f"{Path(rel_path).stem}{suffix}",
                headers=hdrs,
                rows=rows,
                source_format="json",
            )
        )

    if isinstance(jobj, list):
        _consume_record_list(jobj, "")
    elif isinstance(jobj, dict):
        for tkey in ("tables", "rows", "data", "records", "measurements"):
            val = jobj.get(tkey)
            if not isinstance(val, list) or not val:
                continue
            if tkey == "tables" and isinstance(val[0], dict) and isinstance(val[0].get("rows"), list):
                for ti, tb in enumerate(val):
                    raw_rows = tb.get("rows") or []
                    hdr = tb.get("headers") or tb.get("header") or (raw_rows[0] if raw_rows else [])
                    if not hdr:
                        continue
                    hdr_s = [str(c) for c in hdr]
                    if raw_rows and isinstance(raw_rows[0], dict):
                        body_rows = [["" if r.get(h) is None else str(r.get(h)) for h in hdr_s] for r in raw_rows]
                    else:
                        str_rows = [[str(c) for c in r] for r in raw_rows if isinstance(r, list)]
                        body_rows = str_rows[1:] if (str_rows and str_rows[0] == hdr_s) else str_rows
                    if body_rows:
                        counter += 1
                        tables.append(
                            TableSnapshot(
                                table_id=f"T{counter:02d}",
                                source_file=f"{rel_path}#tables[{ti}]",
                                title=str(tb.get("title") or tb.get("caption") or f"{Path(rel_path).stem}_table{ti + 1}"),
                                headers=hdr_s,
                                rows=body_rows,
                                source_format="json",
                                page=tb.get("page") if isinstance(tb.get("page"), int) else None,
                            )
                        )
            else:
                _consume_record_list(val, f"#{tkey}")

        for skey in ("text", "content", "manuscript", "abstract", "body", "caption", "notes"):
            sval = jobj.get(skey)
            if isinstance(sval, str) and len(sval.strip()) >= 8:
                texts.append(sval.strip())
        for lkey in ("captions", "passages", "sections", "paragraphs", "figures"):
            lval = jobj.get(lkey)
            if isinstance(lval, list):
                for item in lval:
                    if isinstance(item, str) and len(item.strip()) >= 8:
                        texts.append(item.strip())
                    elif isinstance(item, dict):
                        for subk in ("caption", "text", "content", "description"):
                            sv = item.get(subk)
                            if isinstance(sv, str) and len(sv.strip()) >= 8:
                                prefix = f"{item.get('figure_id') or item.get('id')}: " if (item.get("figure_id") or item.get("id")) else ""
                                texts.append(f"{prefix}{sv.strip()}")
    return tables, texts


def _extract_docx_content(path: Path) -> tuple[list[str], list[list[list[str]]]]:
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    try:
        with zipfile.ZipFile(path) as zf:
            if "word/document.xml" not in zf.namelist():
                return paragraphs, tables
            root = ET.fromstring(zf.read("word/document.xml"))
    except Exception:
        return paragraphs, tables

    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for p in root.iter(ns_w + "p"):
        txt = "".join(t.text or "" for t in p.iter(ns_w + "t")).strip()
        if txt:
            paragraphs.append(txt)
    for tbl in root.iter(ns_w + "tbl"):
        grid: list[list[str]] = []
        for tr in tbl.findall(ns_w + "tr"):
            row = [
                " ".join("".join(t.text or "" for t in tc.iter(ns_w + "t")).split())
                for tc in tr.findall(ns_w + "tc")
            ]
            if any(row):
                grid.append(row)
        if grid:
            tables.append(grid)
    return paragraphs, tables


def _extract_pdf_pages_and_tables(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int, list[list[str]]]], bool]:
    """Return (pages, [(page_num, table_grid), ...], is_scanned_or_empty)."""
    pages: list[tuple[int, str]] = []
    tables: list[tuple[int, list[list[str]]]] = []
    if path.stat().st_size == 0:
        return pages, tables, True

    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    pages.append((idx, txt))
                for tb in page.extract_tables() or []:
                    cleaned = [[str(c or "").strip() for c in row] for row in tb if row and any(row)]
                    if len(cleaned) >= 2:
                        tables.append((idx, cleaned))
            if pages or tables:
                total_c = sum(len(t) for _, t in pages)
                return pages, tables, (len(pdf.pages) > 0 and total_c < 25)
    except (ImportError, Exception):
        pass

    try:
        import fitz  # type: ignore

        with fitz.open(str(path)) as doc:
            for idx, page in enumerate(doc, start=1):
                txt = (page.get_text("text") or "").strip()
                if txt:
                    pages.append((idx, txt))
                if hasattr(page, "find_tables"):
                    try:
                        for tb in page.find_tables().tables:
                            ext = tb.extract()
                            cleaned = [[str(c or "").strip() for c in row] for row in ext if row and any(row)]
                            if len(cleaned) >= 2:
                                tables.append((idx, cleaned))
                    except Exception:
                        pass
            total_c = sum(len(t) for _, t in pages)
            return pages, tables, (len(doc) > 0 and total_c < 25)
    except (ImportError, Exception):
        pass

    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append((idx, txt))
        if pages:
            total_c = sum(len(t) for _, t in pages)
            return pages, tables, (len(reader.pages) > 0 and total_c < 25)
    except (ImportError, Exception):
        pass

    if shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=18,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for idx, chunk in enumerate(proc.stdout.split("\x0c"), start=1):
                    if chunk.strip():
                        pages.append((idx, chunk.strip()))
                return pages, tables, False
        except Exception:
            pass

    try:
        raw_s = path.read_bytes().decode("latin-1", errors="ignore")
        tj_chunks = re.findall(r"\(([^()\\]{4,240})\)\s*Tj", raw_s)
        if tj_chunks:
            pages.append((1, " ".join(tj_chunks)))
            return pages, tables, False
    except Exception:
        pass

    return pages, tables, True


def harvest_corpus_inventory(input_dir: Path, case_path: Path | None = None) -> dict[str, Any]:
    """Scan an input directory and return complete structured inventory without mutating inputs."""
    resolved_case = case_path if (case_path and case_path.is_file()) else (input_dir / "case.json")
    raw_meta: dict[str, Any] = {}
    case_error = ""
    if resolved_case.is_file():
        try:
            loaded = json.loads(resolved_case.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw_meta = loaded
            else:
                case_error = "case.json root is not a JSON object."
        except Exception as exc:
            case_error = f"Invalid case.json: {exc}"
    else:
        case_error = f"case.json not found at {resolved_case}"
    case_meta = normalize_case_meta(raw_meta)

    task_md = ""
    if input_dir.is_dir() and (input_dir / "task.md").is_file():
        task_md = (input_dir / "task.md").read_text(encoding="utf-8", errors="replace").strip()

    target_fields: list[Any] = []
    if input_dir.is_dir() and (input_dir / "target-fields.json").is_file():
        try:
            tf_raw = json.loads((input_dir / "target-fields.json").read_text(encoding="utf-8"))
            if isinstance(tf_raw, list):
                target_fields = tf_raw
            elif isinstance(tf_raw, dict):
                target_fields = tf_raw.get("fields") or tf_raw.get("target_fields") or [tf_raw]
        except Exception:
            pass

    images: list[ImageDiagnostic] = []
    tables: list[TableSnapshot] = []
    passages: list[PassageAnchor] = []
    scanned_pdfs: list[str] = []
    file_manifest: list[str] = []

    p_counter = 0

    def _add_passages(src_rel: str, locator_prefix: str, text_blob: str) -> None:
        nonlocal p_counter
        blocks = [blk.strip() for blk in re.split(r"\n\s*\n+", text_blob) if blk.strip()]
        for bi, blk in enumerate(blocks, start=1):
            lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
            if len(lines) >= 2 and all("|" in ln for ln in lines[:2]) and "-" in lines[1]:
                continue
            compact = " ".join(lines)
            if len(compact) < 4 or _SECRET_LINE_RE.search(compact):
                continue
            p_counter += 1
            passages.append(
                PassageAnchor(
                    paragraph_id=f"P{p_counter:03d}",
                    source_file=src_rel,
                    locator=f"{locator_prefix}#para{bi}",
                    text=compact,
                )
            )

    if input_dir.is_dir():
        for fp in sorted(input_dir.rglob("*")):
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            rel = fp.relative_to(input_dir).as_posix()
            file_manifest.append(rel)
            ext = fp.suffix.lower()

            if ext in IMAGE_EXTS:
                images.append(inspect_image_asset(fp, input_dir))
                continue

            if ext in TABLE_EXTS:
                delim = "\t" if ext == ".tsv" else ","
                txt = fp.read_text(encoding="utf-8", errors="replace")
                parsed = [r for r in csv.reader(io.StringIO(txt), delimiter=delim) if any(c.strip() for c in r)]
                if len(parsed) >= 2:
                    tables.append(
                        TableSnapshot(
                            table_id=f"T{len(tables) + 1:02d}",
                            source_file=rel,
                            title=fp.stem,
                            headers=[c.strip() for c in parsed[0]],
                            rows=[[c.strip() for c in r] for r in parsed[1:]],
                            source_format=ext.lstrip("."),
                        )
                    )
                continue

            if ext in TEXT_EXTS:
                txt = fp.read_text(encoding="utf-8", errors="replace")
                tables.extend(_extract_markdown_tables(txt, rel, len(tables)))
                if fp.name.lower() != "task.md":
                    _add_passages(rel, fp.name, txt)
                continue

            if ext in HTML_EXTS:
                txt = fp.read_text(encoding="utf-8", errors="replace")
                hp = _SimpleHtmlTableParser()
                hp.feed(txt)
                for ti, grid in enumerate(hp.tables, start=1):
                    if len(grid) >= 2:
                        tables.append(
                            TableSnapshot(
                                table_id=f"T{len(tables) + 1:02d}",
                                source_file=rel,
                                title=f"{fp.stem}_table{ti}",
                                headers=grid[0],
                                rows=grid[1:],
                                source_format="html",
                            )
                        )
                stripped = re.sub(r"<[^>]+>", " ", txt)
                _add_passages(rel, fp.name, stripped)
                continue

            if ext == ".docx":
                d_paras, d_tables = _extract_docx_content(fp)
                for ti, grid in enumerate(d_tables, start=1):
                    if len(grid) >= 2:
                        tables.append(
                            TableSnapshot(
                                table_id=f"T{len(tables) + 1:02d}",
                                source_file=rel,
                                title=f"{fp.stem}_table{ti}",
                                headers=grid[0],
                                rows=grid[1:],
                                source_format="docx",
                            )
                        )
                if d_paras:
                    _add_passages(rel, fp.name, "\n\n".join(d_paras))
                continue

            if ext == ".pdf":
                p_pages, p_tables, is_scanned = _extract_pdf_pages_and_tables(fp)
                if is_scanned:
                    scanned_pdfs.append(rel)
                for pg_no, pg_txt in p_pages:
                    _add_passages(rel, f"{fp.name}#p{pg_no}", pg_txt)
                for ti, (pg_no, grid) in enumerate(p_tables, start=1):
                    tables.append(
                        TableSnapshot(
                            table_id=f"T{len(tables) + 1:02d}",
                            source_file=rel,
                            title=f"{fp.stem}_pdf_table{ti}",
                            headers=grid[0],
                            rows=grid[1:],
                            source_format="pdf",
                            page=pg_no,
                        )
                    )
                continue

            if ext == ".json" and fp.resolve() != resolved_case.resolve() and fp.name.lower() != "target-fields.json":
                try:
                    jobj = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                    j_tables, j_texts = _extract_json_tables_and_text(jobj, rel, len(tables))
                    tables.extend(j_tables)
                    if j_texts:
                        _add_passages(rel, fp.name, "\n\n".join(j_texts))
                except Exception:
                    pass

    # Detect cited figures, scale bars, and error-bar semantics from passages
    cited_figs: dict[str, dict[str, Any]] = {}
    cited_order: list[str] = []
    caption_scale_bars: list[ScaleBarRecord] = []
    error_bar_cues: list[dict[str, Any]] = []

    for pa in passages:
        fig_matches = list(_FIG_REF_RE.finditer(pa.text))
        local_figs: list[str] = []
        for m in fig_matches:
            num = m.group(1) or m.group(3)
            if not num:
                continue
            fig_label = f"Figure {num.upper()}"
            fkey = normalize_figure_id(fig_label)
            local_figs.append(fig_label)
            if fkey not in cited_figs:
                cited_order.append(fkey)
            entry = cited_figs.setdefault(
                fkey,
                {"figure_id": fig_label, "mentions": [], "sample_n": None, "error_bar_cue": None},
            )
            entry["mentions"].append(pa.paragraph_id)

        target_fig = local_figs[0] if local_figs else "Figure (unspecified)"
        for sm in _SCALEBAR_RE.finditer(pa.text):
            val_s = sm.group(1) or sm.group(3)
            unit_s = (sm.group(2) or sm.group(4) or "").replace("μ", "µ").replace("um", "µm")
            val_f = parse_number(val_s)
            if val_f and val_f > 0:
                caption_scale_bars.append(
                    ScaleBarRecord(
                        figure_id=target_fig,
                        labeled_length=val_f,
                        unit=unit_s,
                        pixel_length=None,
                        calibration_status="pixel_not_supplied",
                        locator=f"{pa.paragraph_id} ({pa.source_file})",
                        notes="Scale bar length stated in manuscript/caption text.",
                    )
                )

        if _ERRBAR_CUE_RE.search(pa.text):
            parsed_eb = parse_error_bar_type(pa.text)
            explicit_unspec = bool(_ERRBAR_UNSPEC_RE.search(pa.text))
            eb_kind = "unspecified" if explicit_unspec else parsed_eb.value
            nm = _SAMPLE_N_RE.search(pa.text)
            n_val: int | None = None
            if nm:
                n_val = int(nm.group(1)) if nm.group(1) else _WORD_NUM.get((nm.group(2) or "").lower())
            cue = {
                "figure_id": target_fig,
                "paragraph_id": pa.paragraph_id,
                "error_bar_definition": eb_kind,
                "explicitly_unspecified": explicit_unspec,
                "sample_size_n": n_val,
                "snippet": pa.text[:220],
            }
            error_bar_cues.append(cue)
            fkey = normalize_figure_id(target_fig)
            if fkey in cited_figs:
                cited_figs[fkey]["error_bar_cue"] = eb_kind
                if n_val is not None:
                    cited_figs[fkey]["sample_n"] = n_val

    # Map valid supplied image files to figure keys
    valid_images = [im for im in images if im.status != "empty_or_corrupt"]
    supplied_fig_keys: set[str] = set()
    for img in valid_images:
        fk = normalize_figure_id(img.filename)
        if fk.startswith("fig"):
            supplied_fig_keys.add(fk)

    # Single unnumbered valid image maps cleanly to earliest cited figure
    if len(valid_images) == 1 and not supplied_fig_keys and cited_order:
        supplied_fig_keys.add(cited_order[0])

    # Bind paragraph-only unspecified error-bar cues to the sole supplied figure if unambiguous
    if len(supplied_fig_keys) == 1:
        sole_fkey = next(iter(supplied_fig_keys))
        sole_label = cited_figs[sole_fkey]["figure_id"] if sole_fkey in cited_figs else f"Figure {sole_fkey[3:].upper()}"
        for cue in error_bar_cues:
            if cue.get("figure_id") == "Figure (unspecified)":
                cue["figure_id"] = sole_label
                if sole_fkey in cited_figs:
                    cited_figs[sole_fkey]["error_bar_cue"] = cue["error_bar_definition"]
                    if cue.get("sample_size_n") is not None and cited_figs[sole_fkey].get("sample_n") is None:
                        cited_figs[sole_fkey]["sample_n"] = cue["sample_size_n"]

    # Organizer v2 missing-pixel gap detection: cited figures without a supplied pixel image
    missing_pixel_gaps: list[dict[str, Any]] = []
    for fkey in cited_order:
        info = cited_figs[fkey]
        if fkey not in supplied_fig_keys:
            missing_pixel_gaps.append(
                {
                    "figure_id": info["figure_id"],
                    "figure_key": fkey,
                    "mentioned_in": sorted(set(info["mentions"])),
                    "reason": "Referenced in manuscript/caption but no corresponding image pixels were supplied in /input/.",
                }
            )

    img_by_key = {normalize_figure_id(im.filename): im for im in valid_images}
    for sb in caption_scale_bars:
        fk = normalize_figure_id(sb.figure_id)
        matched_img = img_by_key.get(fk)
        if matched_img is not None:
            sb.calibration_status = "image_supplied_measure_pixels"
            if matched_img.tiff_scale.get("um_per_pixel"):
                sb.notes += f" Matched image has TIFF metadata {matched_img.tiff_scale['um_per_pixel']} µm/px."

    return {
        "input_dir": str(input_dir),
        "case_path": str(resolved_case),
        "case_error": case_error,
        "case_meta": case_meta,
        "task_md": task_md,
        "target_fields": target_fields,
        "capabilities": probe_capabilities(),
        "file_manifest": file_manifest,
        "images": [im.to_dict() for im in images],
        "supplied_figure_keys": sorted(supplied_fig_keys),
        "tables": [tb.to_dict() for tb in tables],
        "passages": [pa.to_dict() for pa in passages],
        "scanned_pdfs": scanned_pdfs,
        "caption_scale_bars": [sb.to_dict() for sb in caption_scale_bars],
        "error_bar_cues": error_bar_cues,
        "missing_pixel_figure_gaps": missing_pixel_gaps,
    }
