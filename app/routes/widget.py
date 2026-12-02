"""
Embeddable widget: the script any website can include, and a demo page.
"""

import gzip
import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["widget"])

WIDGET_DIR = Path(__file__).resolve().parent.parent / "widget"


def _source(name: str) -> bytes:
    """
    File content. widget.js is served as a bundle: every language file in
    widget/languages/ (alphabetical) in front of the core script, in one response,
    so the whole widget still loads with a single <script> tag. No locale files
    means an English-only widget.
    """
    if name != "widget.js":
        return (WIDGET_DIR / name).read_bytes()
    parts = sorted((WIDGET_DIR / "languages").glob("*.js")) + [WIDGET_DIR / "widget.js"]
    return b"\n".join(part.read_bytes() for part in parts)


@lru_cache
def _asset(name: str) -> tuple[bytes, bytes, str]:
    """Raw bytes, gzipped bytes and a content-hash ETag, read once per process."""
    content = _source(name)
    compressed = gzip.compress(content, compresslevel=9, mtime=0)
    etag = '"' + hashlib.sha256(content).hexdigest()[:16] + '"'
    return content, compressed, etag


@router.get("/widget.js", include_in_schema=False)
async def widget_script(request: Request) -> Response:
    """The widget. Cacheable for an hour, gzipped when accepted, ETag revalidation."""
    content, compressed, etag = _asset("widget.js")
    headers = {"Cache-Control": "public, max-age=3600", "ETag": etag, "Vary": "Accept-Encoding"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        headers["Content-Encoding"] = "gzip"
        content = compressed
    return Response(content=content, media_type="application/javascript; charset=utf-8", headers=headers)


@router.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    """Keep browser consoles quiet on the demo page."""
    return Response(status_code=204, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/widget/demo", include_in_schema=False)
async def widget_demo() -> HTMLResponse:
    """A page that embeds the widget from this service."""
    content, _, _ = _asset("demo.html")
    return HTMLResponse(content=content.decode("utf-8"), headers={"Cache-Control": "no-cache"})
