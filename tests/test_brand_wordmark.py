"""web/h5/assets/ccmama-wordmark.png: size matches docs/BRAND.md and both a glyphs match."""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDMARK = ROOT / "web" / "h5" / "assets" / "ccmama-wordmark.png"
BRAND = ROOT / "docs" / "BRAND.md"


def _read_png_rgba(path: Path) -> tuple[int, int, list[bytearray]]:
    """Minimal 8-bit RGBA non-interlaced PNG decoder (no Pillow dependency)."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    idat = b""
    width = height = 0
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            assert bit_depth == 8 and color_type == 6 and interlace == 0
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
    raw = zlib.decompress(idat)
    bpp = 4
    stride = width * bpp
    rows: list[bytearray] = []
    prev = bytearray(stride)
    p = 0
    for _ in range(height):
        ftype = raw[p]
        p += 1
        row = bytearray(raw[p : p + stride])
        p += stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                predictor = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + predictor) & 0xFF
        else:
            assert ftype == 0
        rows.append(row)
        prev = row
    return width, height, rows


def _alpha(rgba: bytearray, x: int) -> int:
    return rgba[x * 4 + 3]


def test_wordmark_size_matches_brand_doc() -> None:
    width, height, _ = _read_png_rgba(WORDMARK)
    doc = BRAND.read_text(encoding="utf-8")
    row = re.search(r"`ccmama-wordmark\.png`\s*\|\s*(\d+)×(\d+)\s*\|", doc)
    assert row, "docs/BRAND.md has no size row for ccmama-wordmark.png"
    assert (width, height) == (int(row.group(1)), int(row.group(2)))


def test_wordmark_both_a_glyphs_are_identical() -> None:
    width, height, rows = _read_png_rgba(WORDMARK)
    # Glyph runs from column alpha projection; runs are C, C, m, a, m, a.
    cols = [any(_alpha(r, x) > 10 for r in rows) for x in range(width)]
    runs: list[tuple[int, int]] = []
    start = None
    for x, filled in enumerate(cols):
        if filled and start is None:
            start = x
        elif not filled and start is not None:
            runs.append((start, x - 1))
            start = None
    if start is not None:
        runs.append((start, width - 1))
    assert len(runs) == 6, f"expected 6 glyph runs, got {runs}"

    def glyph(run: tuple[int, int]) -> list[tuple[int, ...]]:
        x0, x1 = run
        ys = [y for y in range(height) if any(_alpha(rows[y], x) > 0 for x in range(x0, x1 + 1))]
        out = []
        for y in range(ys[0], ys[-1] + 1):
            for x in range(x0, x1 + 1):
                px = tuple(rows[y][x * 4 : x * 4 + 4])
                out.append(px if px[3] > 0 else (0, 0, 0, 0))  # ignore RGB under alpha 0
        return out

    first_a, last_a = glyph(runs[3]), glyph(runs[5])
    assert len(first_a) == len(last_a), "a glyphs have different heights"
    assert first_a == last_a, "first a and final a glyphs differ"
