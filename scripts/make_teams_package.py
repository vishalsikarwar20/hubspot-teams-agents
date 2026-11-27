"""Builds dist/hubspot-bot.zip for Teams → Apps → Upload a custom app.

Usage:  python scripts/make_teams_package.py
Reads MICROSOFT_APP_ID from .env, fills the manifest template, generates placeholder icons.
Replace color.png / outline.png with your own artwork later if you like.
"""
import os
import struct
import zipfile
import zlib
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
APP_ID = os.getenv("MICROSOFT_APP_ID")
if not APP_ID:
    raise SystemExit("Set MICROSOFT_APP_ID in .env first.")


def png(size: int, rgb: tuple[int, int, int], transparent_bg: bool = False) -> bytes:
    """Tiny solid-colour PNG (RGBA) with no external dependencies."""
    px = (*rgb, 255)
    bg = (0, 0, 0, 0) if transparent_bg else px
    inset = size // 4
    rows = b""
    for y in range(size):
        row = b"\x00"
        for x in range(size):
            inside = inset <= x < size - inset and inset <= y < size - inset
            row += bytes(px if (inside or not transparent_bg) else bg)
        rows += row

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


manifest = (ROOT / "teams" / "manifest.template.json").read_text().replace("{{MICROSOFT_APP_ID}}", APP_ID)
out = ROOT / "dist"
out.mkdir(exist_ok=True)
with zipfile.ZipFile(out / "hubspot-bot.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("manifest.json", manifest)
    z.writestr("color.png", png(192, (255, 122, 89)))  # 192x192, HubSpot orange
    z.writestr("outline.png", png(32, (255, 255, 255), transparent_bg=True))  # 32x32, white on transparent
print(f"Wrote {out / 'hubspot-bot.zip'}")
