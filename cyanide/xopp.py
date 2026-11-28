"""Xournal++ (.xopp) import. Parsing is pure Python (no GTK, no PyMuPDF).

A .xopp file is gzipped XML::

    <xournal fileversion="4">
      <page width="595.27" height="841.89">
        <background type="pdf" domain="absolute" filename="/x/doc.pdf" pageno="1ll"/>
        <layer>
          <stroke tool="pen" color="#000000ff" width="1.41 1.2 1.3 …">x y x y …</stroke>
          <stroke tool="highlighter" color="#ffff007f" width="8.5">…</stroke>
          <text font="Sans" size="12" x="…" y="…" color="#000000ff">hello</text>
          <image left=".." top=".." right=".." bottom="..">base64 PNG</image>
        </layer>
      </page>
      <page …><background type="solid" color="#ffffffff" style="lined"/> …</page>

Mapping: pen → ink, highlighter → semi-transparent highlighter ink, text →
text boxes, images → image notes, PDF pages → original pages, solid
backgrounds → inserted blank pages. Coordinates are PDF points as displayed.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import io
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

MAX_XML_BYTES = 512 * 1024 * 1024  # refuse decompression bombs


class XoppError(Exception):
    pass


@dataclass
class XStroke:
    tool: str                 # "pen" | "highlighter" | "eraser"
    color: str                # #rrggbb
    alpha: float
    width: float
    points: list[tuple[float, float]]


@dataclass
class XText:
    text: str
    font: str
    size: float
    x: float
    y: float
    color: str
    alpha: float


@dataclass
class XImage:
    data: bytes
    left: float
    top: float
    right: float
    bottom: float


@dataclass
class XPage:
    width: float
    height: float
    pdf_page: int | None = None      # 0-based page of the background PDF
    background: str = "plain"        # for non-PDF pages: plain / lined / grid
    strokes: list[XStroke] = field(default_factory=list)
    texts: list[XText] = field(default_factory=list)
    images: list[XImage] = field(default_factory=list)


@dataclass
class XoppDocument:
    pages: list[XPage]
    pdf_filename: str | None        # as written in the file (may be absolute or relative)
    pdf_domain: str = "absolute"
    skipped: int = 0                # elements we couldn't understand


def _read_xml(path: Path) -> bytes:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
                data = g.read(MAX_XML_BYTES + 1)
        except (OSError, EOFError) as e:
            raise XoppError(f"not a valid .xopp (gzip): {e}") from e
        if len(data) > MAX_XML_BYTES:
            raise XoppError("the .xopp file is too large")
        return data
    return raw  # some tools write uncompressed XML


def _color(value: str | None, default: str = "#000000ff") -> tuple[str, float]:
    v = (value or default).strip()
    named = {"black": "#000000ff", "blue": "#3333ccff", "red": "#ff0000ff", "green": "#008000ff",
             "gray": "#808080ff", "lightblue": "#00c0ffff", "lightgreen": "#00ff00ff",
             "magenta": "#ff00ffff", "orange": "#ff8000ff", "yellow": "#ffff00ff",
             "white": "#ffffffff"}
    v = named.get(v.lower(), v)
    if not v.startswith("#") or len(v) not in (7, 9):
        v = default
    try:
        int(v[1:], 16)
    except ValueError:
        v = default
    alpha = int(v[7:9], 16) / 255 if len(v) == 9 else 1.0
    return v[:7].lower(), alpha


def _floats(text: str | None) -> list[float]:
    out = []
    for tok in (text or "").split():
        try:
            f = float(tok)
        except ValueError:
            continue
        if f == f and abs(f) < 1e7:  # skip NaN / absurd values
            out.append(f)
    return out


def _pageno(value: str | None) -> int | None:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    return int(digits) - 1 if digits and int(digits) > 0 else None


def _background_style(style: str | None) -> str:
    s = (style or "plain").lower()
    if s in ("lined", "ruled"):
        return "lined"
    if s in ("graph", "isograph", "dotted", "isodotted"):
        return "grid"
    return "plain"


def parse(path: Path | str) -> XoppDocument:
    path = Path(path)
    try:
        root = ET.fromstring(_read_xml(path))
    except ET.ParseError as e:
        raise XoppError(f"not a valid .xopp (XML): {e}") from e
    if root.tag not in ("xournal", "MrWriter"):
        raise XoppError("not a Xournal++ document")
    pages: list[XPage] = []
    pdf_filename = None
    pdf_domain = "absolute"
    skipped = 0
    for pe in root.iter("page"):
        try:
            page = XPage(width=float(pe.get("width", "595.27")),
                         height=float(pe.get("height", "841.89")))
        except ValueError:
            skipped += 1
            continue
        if page.width <= 0 or page.height <= 0:
            skipped += 1
            continue
        bg = pe.find("background")
        if bg is not None and bg.get("type") == "pdf":
            if bg.get("filename") and pdf_filename is None:
                pdf_filename = bg.get("filename")
                pdf_domain = bg.get("domain", "absolute")
            page.pdf_page = _pageno(bg.get("pageno"))
        elif bg is not None:
            page.background = _background_style(bg.get("style"))
        for layer in pe.iter("layer"):
            for el in layer:
                try:
                    if el.tag == "stroke":
                        tool = el.get("tool", "pen")
                        if tool == "eraser":
                            continue  # whiteout strokes: nothing to keep
                        coords = _floats(el.text)
                        pts = list(zip(coords[0::2], coords[1::2]))
                        if not pts:
                            skipped += 1
                            continue
                        widths = [w for w in _floats(el.get("width")) if w > 0] or [1.0]
                        color, alpha = _color(el.get("color"))
                        page.strokes.append(XStroke(tool, color, alpha,
                                                    sum(widths) / len(widths), pts))
                    elif el.tag == "text":
                        color, alpha = _color(el.get("color"))
                        page.texts.append(XText(el.text or "", el.get("font", "Sans"),
                                                float(el.get("size", "12")),
                                                float(el.get("x", "0")), float(el.get("y", "0")),
                                                color, alpha))
                    elif el.tag == "image":
                        data = base64.b64decode((el.text or "").strip(), validate=False)
                        if not data:
                            skipped += 1
                            continue
                        page.images.append(XImage(data, float(el.get("left", "0")),
                                                  float(el.get("top", "0")),
                                                  float(el.get("right", "0")),
                                                  float(el.get("bottom", "0"))))
                    elif el.tag == "teximage":
                        skipped += 1  # LaTeX snippets: not supported
                except (ValueError, binascii.Error):
                    skipped += 1
        pages.append(page)
    if not pages:
        raise XoppError("the .xopp file has no pages")
    return XoppDocument(pages, pdf_filename, pdf_domain, skipped)


def resolve_pdf(doc: XoppDocument, xopp_path: Path) -> Path | None:
    """Find the background PDF: as written, relative to the .xopp, or by name
    next to it (files often move together). ``None`` if it can't be found."""
    if doc.pdf_filename is None:
        return None
    xopp_path = Path(xopp_path).resolve()
    written = Path(doc.pdf_filename).expanduser()
    candidates = []
    if written.is_absolute():
        candidates.append(written)
    candidates.append(xopp_path.parent / written)
    candidates.append(xopp_path.parent / written.name)
    candidates.append(xopp_path.with_name(xopp_path.name + ".bg.pdf"))  # "attach" domain
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def needs_pdf(doc: XoppDocument) -> bool:
    return any(p.pdf_page is not None for p in doc.pages)
