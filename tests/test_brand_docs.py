"""docs/BRAND.md palette table stays in sync with web/h5/index.html :root."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
H5 = ROOT / "web" / "h5" / "index.html"
BRAND = ROOT / "docs" / "BRAND.md"


def _h5_tokens() -> dict[str, str]:
    html = H5.read_text(encoding="utf-8")
    root = re.search(r":root\s*\{(.*?)\}", html, flags=re.S)
    assert root
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[a-z-]+)\s*:\s*([^;]+)", root.group(1))
    }


def test_brand_doc_documents_every_h5_palette_token() -> None:
    lines = BRAND.read_text(encoding="utf-8").splitlines()
    tokens = _h5_tokens()
    assert "--navy" in tokens
    for name, value in tokens.items():
        assert any(f"`{name}`" in line and f"`{value}`" in line for line in lines), (
            f"docs/BRAND.md does not document {name}: {value} from web/h5/index.html"
        )
