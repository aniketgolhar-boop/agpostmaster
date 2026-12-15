"""PWA manifest, versioned Service Worker, and pure-Python PNG icon helpers."""

import functools
import struct
import zlib

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.http import require_GET

_GLYPHS = {
    "{": [
        "011",
        "100",
        "100",
        "110",
        "100",
        "100",
        "011",
    ],
    "}": [
        "110",
        "001",
        "001",
        "011",
        "001",
        "001",
        "110",
    ],
    "A": [
        "01110",
        "10001",
        "10001",
        "11111",
        "10001",
        "10001",
        "10001",
    ],
    "G": [
        "01111",
        "10000",
        "10000",
        "10111",
        "10001",
        "10001",
        "01111",
    ],
    "P": [
        "11110",
        "10001",
        "10001",
        "11110",
        "10000",
        "10000",
        "10000",
    ],
}


def _png_chunk(chunk_type, data):
    chunk = chunk_type + data
    crc = zlib.crc32(chunk) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk + struct.pack(">I", crc)


@functools.lru_cache(maxsize=4)
def _render_agp_icon_png(size):
    """Render a crisp rounded-square AGP icon PNG in pure Python stdlib."""
    radius = max(8, int(size * 0.22))
    scale = max(2, size // 34)

    # Build foreground mask for "{AGP}" centered inside the badge
    sequence = ["{", "A", "G", "P", "}"]
    glyph_widths = [len(_GLYPHS[ch][0]) for ch in sequence]
    gap = 1
    total_cols = sum(glyph_widths) + gap * (len(sequence) - 1)
    total_rows = 7

    fg_pixels = set()
    cursor_x = 0
    for ch in sequence:
        rows = _GLYPHS[ch]
        for r_idx, row in enumerate(rows):
            for c_idx, bit in enumerate(row):
                if bit == "1":
                    fg_pixels.add((cursor_x + c_idx, r_idx))
        cursor_x += len(rows[0]) + gap

    text_w = total_cols * scale
    text_h = total_rows * scale
    start_x = (size - text_w) // 2
    start_y = (size - text_h) // 2

    scanlines = bytearray()
    for y in range(size):
        scanlines.append(0)  # PNG filter type 0 (None)
        for x in range(size):
            # Rounded-square corner alpha test
            dx = 0
            dy = 0
            if x < radius:
                dx = radius - x
            elif x >= size - radius:
                dx = x - (size - radius - 1)
            if y < radius:
                dy = radius - y
            elif y >= size - radius:
                dy = y - (size - radius - 1)

            if dx > 0 and dy > 0 and (dx * dx + dy * dy) > (radius * radius):
                scanlines.extend((0, 0, 0, 0))
                continue

            # Check if inside {AGP} glyph pixel
            gx = (x - start_x) // scale if start_x <= x < start_x + text_w else -1
            gy = (y - start_y) // scale if start_y <= y < start_y + text_h else -1
            if (gx, gy) in fg_pixels:
                scanlines.extend((255, 255, 255, 255))
                continue

            # Smooth orange gradient from #ff7a45 to #e04814
            t = (x + y) / (2.0 * max(1, size - 1))
            r = int(255 + (224 - 255) * t)
            g = int(122 + (72 - 122) * t)
            b = int(69 + (20 - 69) * t)
            scanlines.extend((r, g, b, 255))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(scanlines), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


@require_GET
def pwa_manifest_view(request):
    version = getattr(settings, "APP_VERSION", "1.0.0")
    manifest = {
        "id": "/?source=pwa",
        "name": "AGPostMAster",
        "short_name": "AGPostMAster",
        "description": "AGPM API Client & Team Workspaces with local & remote API testing.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "theme_color": "#ff6c37",
        "background_color": "#18181b",
        "icons": [
            {
                "src": f"/pwa-icon-192.png?v={version}",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": f"/pwa-icon-512.png?v={version}",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": f"{static('api_client/img/agpm-logo.svg')}?v={version}",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
        ],
    }
    resp = JsonResponse(manifest, content_type="application/manifest+json")
    resp["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@require_GET
def pwa_service_worker_view(request):
    resp = render(
        request,
        "api_client/sw.js",
        content_type="application/javascript; charset=utf-8",
    )
    resp["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp["Service-Worker-Allowed"] = "/"
    return resp


@require_GET
def pwa_icon_view(request, size):
    if size not in (192, 512):
        size = 192
    png_bytes = _render_agp_icon_png(size)
    resp = HttpResponse(png_bytes, content_type="image/png")
    resp["Cache-Control"] = "public, max-age=86400"
    return resp
