#!/usr/bin/env python3
"""Build a conservative, reflowable EPUB 3 book from ``work/book.json``.

Packaging uses the standard library; generating a missing PNG cover uses Pillow.
It accepts a
small block based schema (documented in ``docs/book-schema.md``), writes ASCII
internal filenames, and performs structural validation before publishing the
archive.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import mimetypes
import os
import posixpath
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
XML_NS = "http://www.w3.org/XML/1998/namespace"

CORE_IMAGE_TYPES = {
    "image/gif": ".gif",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
}

BOOK_CSS = """\
@charset "UTF-8";

@namespace epub "http://www.idpf.org/2007/ops";

html {
  -webkit-text-size-adjust: 100%;
}

body {
  margin: 0 5%;
  padding: 0;
  font-family: serif;
  line-height: 1.75;
  text-align: justify;
  widows: 2;
  orphans: 2;
}

h1, h2, h3, h4, h5, h6 {
  line-height: 1.35;
  text-align: left;
  break-after: avoid;
  page-break-after: avoid;
}

h1.chapter-title {
  margin: 2em 0 1.5em;
  text-align: center;
}

p {
  margin: 0.65em 0;
  text-indent: 2em;
}

p.no-indent, blockquote p, figcaption, .footnotes p {
  text-indent: 0;
}

blockquote {
  margin: 1em 1.5em;
}

/* Keep the rule continuous across adjacent interview paragraphs. */
p.interview {
  margin: 0 0 0 .5em;
  border-left: .09em solid currentColor;
  padding: .25em 0 .25em 1em;
  font-size: .95em;
  text-indent: 0;
}

figure {
  margin: 1.25em auto;
  break-inside: avoid;
  page-break-inside: avoid;
  text-align: center;
}

img {
  max-width: 100%;
  max-height: 95vh;
  height: auto;
}

figcaption {
  margin-top: 0.5em;
  font-size: 0.9em;
  text-align: center;
}

[epub|type~="pagebreak"] {
  /* Source-page anchors may sit inside a reflowed paragraph.  Keep them
     inline so navigating by printed page never inserts a visual line break. */
  display: inline;
}

a[epub|type~="noteref"] {
  font-size: 0.85em;
  line-height: 1;
  vertical-align: super;
  text-decoration: none;
}

.footnotes {
  margin-top: 2em;
  border-top: 0.08em solid currentColor;
  font-size: 0.9em;
}

.footnotes aside {
  margin: 0.7em 0;
}

.footnote-marker {
  margin-right: 0.35em;
}

.footnote-backlink {
  margin-left: 0.35em;
  text-decoration: none;
}

.cover-page {
  margin: 0;
  padding: 0;
  text-align: center;
}

.cover-page img {
  display: block;
  width: 100%;
  max-height: 100vh;
  height: auto;
  margin: 0 auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.86em;
}

th, td {
  padding: 0.25em;
  border: 0.05em solid currentColor;
  vertical-align: top;
}
"""


class PackagingError(ValueError):
    """Raised for invalid input or a structurally invalid EPUB."""


@dataclass(frozen=True)
class Asset:
    archive_path: str
    media_type: str
    data: bytes


@dataclass
class ChapterOutput:
    chapter_id: str
    title: str
    nav_title: str
    kind: str
    filename: str
    xhtml: str
    nav_children: list[Any]
    linear: bool


@dataclass(frozen=True)
class PageReference:
    label: str
    page: str
    filename: str
    anchor: str


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _esc(value: Any) -> str:
    return html.escape(_text(value), quote=False)


def _attr(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return bool(value)


def image_max_width(block: dict[str, Any]) -> str:
    """Return a CSS length only for an explicitly sized figure."""
    if "max_width_em" not in block:
        return ""
    width = block["max_width_em"]
    if (type(width) not in (int, float) or width <= 0
            or (isinstance(width, float) and not math.isfinite(width))):
        raise PackagingError("max_width_em must be a finite positive number")
    return f"{width}em"


def _class_attr(value: Any, context: str) -> str:
    if not value:
        return ""
    tokens = _text(value).split()
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", token) for token in tokens):
        raise PackagingError(f"{context}: class contains an unsafe token")
    return f' class="{_attr(" ".join(tokens))}"'


def _id_attr(value: Any) -> str:
    if value is None or _text(value).strip() == "":
        return ""
    return f' id="{_attr(_text(value).strip())}"'


def _generated_id(prefix: str, value: Any, fallback: int) -> str:
    raw = _text(value).strip().lower()
    slug = re.sub(r"[^a-z0-9_.-]+", "-", raw).strip("-.")
    return f"{prefix}-{slug}" if slug else f"{prefix}-{fallback:03d}"


def _validate_fragment(fragment: str, context: str) -> None:
    wrapper = (
        f'<root xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}">'
        f"{fragment}</root>"
    )
    try:
        ET.fromstring(wrapper)
    except ET.ParseError as exc:
        raise PackagingError(f"{context}: invalid controlled XHTML: {exc}") from exc


def _inline(block: dict[str, Any], context: str) -> str:
    if "html" in block and block["html"] is not None:
        fragment = _text(block["html"])
        _validate_fragment(fragment, context)
        return fragment
    return _esc(block.get("text", ""))


def _normalize_creators(metadata: dict[str, Any]) -> list[dict[str, str]]:
    raw = metadata.get("creators", metadata.get("creator", metadata.get("authors", metadata.get("author"))))
    creators: list[dict[str, str]] = []
    for item in _as_list(raw):
        if isinstance(item, dict):
            name = _text(item.get("name", item.get("value"))).strip()
            if name:
                creators.append(
                    {
                        "name": name,
                        "role": _text(item.get("role", "aut")),
                        "file_as": _text(item.get("file_as", item.get("sort_as", name))),
                    }
                )
        else:
            name = _text(item).strip()
            if name:
                creators.append({"name": name, "role": "aut", "file_as": name})
    return creators


def _modified_timestamp(metadata: dict[str, Any]) -> str:
    value = _text(metadata.get("modified")).strip()
    if value:
        candidate = value.replace("Z", "+00:00")
        try:
            parsed = dt.datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise PackagingError("metadata.modified must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        parsed = parsed.astimezone(dt.timezone.utc).replace(microsecond=0)
        return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")

    source_date_epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if source_date_epoch:
        try:
            parsed = dt.datetime.fromtimestamp(int(source_date_epoch), tz=dt.timezone.utc)
        except (ValueError, OverflowError) as exc:
            raise PackagingError("SOURCE_DATE_EPOCH must be an integer Unix timestamp") from exc
    else:
        parsed = dt.datetime.now(dt.timezone.utc)
    return parsed.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zip_datetime(modified: str) -> tuple[int, int, int, int, int, int]:
    parsed = dt.datetime.strptime(modified, "%Y-%m-%dT%H:%M:%SZ")
    year = min(2107, max(1980, parsed.year))
    return year, parsed.month, parsed.day, parsed.hour, parsed.minute, parsed.second


class AssetRegistry:
    def __init__(self, book_dir: Path, assets_dir: Path):
        self.book_dir = book_dir
        self.assets_dir = assets_dir
        self._by_source: dict[Path, Asset] = {}
        self.assets: list[Asset] = []
        self._image_counter = 0

    def _resolve(self, src: str) -> Path:
        raw = Path(src)
        candidates: list[Path] = []
        if raw.is_absolute():
            candidates.append(raw)
        else:
            candidates.extend(
                [
                    self.assets_dir / raw,
                    self.book_dir / raw,
                    self.assets_dir / raw.name,
                ]
            )
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        searched = ", ".join(str(path) for path in candidates)
        raise PackagingError(f"asset not found: {src!r} (searched: {searched})")

    @staticmethod
    def _media_type(path: Path) -> tuple[str, str]:
        media_type, _ = mimetypes.guess_type(path.name)
        if path.suffix.lower() == ".svg":
            media_type = "image/svg+xml"
        if media_type not in CORE_IMAGE_TYPES:
            raise PackagingError(f"unsupported EPUB image type for {path}: {media_type or 'unknown'}")
        return media_type, CORE_IMAGE_TYPES[media_type]

    def register(self, src: str, *, cover: bool = False) -> Asset:
        source = self._resolve(src)
        existing = self._by_source.get(source)
        if existing is not None:
            return existing
        media_type, extension = self._media_type(source)
        if cover and not any(asset.archive_path.startswith("images/cover.") for asset in self.assets):
            name = f"cover{extension}"
        else:
            self._image_counter += 1
            name = f"image-{self._image_counter:03d}{extension}"
        asset = Asset(f"images/{name}", media_type, source.read_bytes())
        self._by_source[source] = asset
        self.assets.append(asset)
        return asset

    def generated_cover(self, title: str, creator: str) -> Asset:
        if __package__:
            from .raster_cover import cover_png
        else:
            from raster_cover import cover_png
        asset = Asset("images/cover.png", "image/png", cover_png(title, creator))
        self.assets.append(asset)
        return asset


def _cover_source(book: dict[str, Any], assets_dir: Path) -> tuple[str | None, str]:
    metadata = book["metadata"]
    value = book.get("cover", metadata.get("cover"))
    alt = _text(metadata.get("title"))
    if isinstance(value, dict):
        alt = _text(value.get("alt"), alt)
        value = value.get("src")
    if value:
        return _text(value), alt
    for filename in ("cover.png", "cover.jpg", "cover.jpeg", "cover.svg", "cover.webp"):
        if (assets_dir / filename).is_file():
            return filename, alt
    return None, alt


def _chapter_kind(value: Any) -> str:
    raw = _text(value, "bodymatter").strip() or "bodymatter"
    tokens = raw.split()
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", token) for token in tokens):
        raise PackagingError(f"invalid chapter kind: {raw!r}")
    return " ".join(tokens)


def _render_chapter(
    chapter: dict[str, Any],
    index: int,
    filename: str,
    language: str,
    registry: AssetRegistry,
) -> tuple[str, list[PageReference]]:
    title = _text(chapter.get("title")).strip()
    if not title:
        raise PackagingError(f"chapters[{index - 1}].title is required")
    chapter_language = _text(chapter.get("language"), language).strip() or language
    blocks = chapter.get("blocks", [])
    if not isinstance(blocks, list):
        raise PackagingError(f"chapter {title!r}: blocks must be an array")

    body_parts: list[str] = []
    page_refs: list[PageReference] = []
    first_content = next((block for block in blocks if isinstance(block, dict) and block.get("type") != "pagebreak"), None)
    try:
        first_heading_level = (
            int(first_content.get("level", 2))
            if isinstance(first_content, dict) and first_content.get("type") == "heading"
            else None
        )
    except (TypeError, ValueError):
        first_heading_level = None
    first_is_title = (
        isinstance(first_content, dict)
        and first_content.get("type") == "heading"
        and first_heading_level == 1
        and _text(first_content.get("text")).strip() == title
    )
    if not first_is_title:
        body_parts.append(f'<h1 class="chapter-title">{_esc(title)}</h1>')

    generated_page_ids: set[str] = set()
    for block_index, block in enumerate(blocks, start=1):
        context = f"chapter {title!r}, block {block_index}"
        if not isinstance(block, dict):
            raise PackagingError(f"{context}: block must be an object")
        block_type = _text(block.get("type")).strip()
        block_id = _id_attr(block.get("id"))

        if block_type == "pagebreak":
            page = _text(block.get("page", block.get("label", block_index))).strip()
            label = _text(block.get("label", page)).strip() or page
            anchor = _text(block.get("id")).strip()
            if not anchor:
                anchor = _generated_id("page", page or label, block_index)
                candidate = anchor
                suffix = 2
                while candidate in generated_page_ids:
                    candidate = f"{anchor}-{suffix}"
                    suffix += 1
                anchor = candidate
            generated_page_ids.add(anchor)
            body_parts.append(
                f'<span epub:type="pagebreak" role="doc-pagebreak" id="{_attr(anchor)}" '
                f'aria-label="{_attr(label)}" title="{_attr(label)}"></span>'
            )
            page_refs.append(PageReference(label, page, filename, anchor))
        elif block_type == "heading":
            try:
                level = int(block.get("level", 2))
            except (TypeError, ValueError) as exc:
                raise PackagingError(f"{context}: heading level must be an integer") from exc
            if not 1 <= level <= 6:
                raise PackagingError(f"{context}: heading level must be between 1 and 6")
            classes = _text(block.get("class")).split()
            if block is first_content and level == 1 and _text(block.get("text")).strip() == title:
                classes.insert(0, "chapter-title")
            class_attr = _class_attr(" ".join(dict.fromkeys(classes)), context)
            body_parts.append(
                f"<h{level}{block_id}{class_attr}>{_inline(block, context)}</h{level}>"
            )
        elif block_type == "paragraph":
            class_attr = _class_attr(block.get("class"), context)
            body_parts.append(f"<p{block_id}{class_attr}>{_inline(block, context)}</p>")
        elif block_type == "image":
            src = _text(block.get("src")).strip()
            if not src:
                raise PackagingError(f"{context}: image.src is required")
            asset = registry.register(src)
            caption = block.get("caption")
            alt = _text(block.get("alt", caption if caption is not None else ""))
            class_attr = _class_attr(block.get("class", "figure"), context)
            try:
                width = image_max_width(block)
            except PackagingError as exc:
                raise PackagingError(f"{context}: {exc}") from exc
            # Paginated readers can override img max-width with a column
            # width. Constrain its parent so short equations stay compact.
            figure_style = (f' style="max-width: {width}; margin-left: auto; margin-right: auto"'
                            if width else "")
            image_style = ' style="width: 100%; height: auto"' if width else ""
            image = f'<img src="../{_attr(asset.archive_path)}" alt="{_attr(alt)}"{image_style}/>'
            caption_markup = ""
            if caption is not None or block.get("caption_html") is not None:
                if block.get("caption_html") is not None:
                    caption_markup = _text(block["caption_html"])
                    _validate_fragment(caption_markup, f"{context} caption")
                else:
                    caption_markup = _esc(caption)
                caption_markup = f"<figcaption>{caption_markup}</figcaption>"
            body_parts.append(f"<figure{block_id}{class_attr}{figure_style}>{image}{caption_markup}</figure>")
        elif block_type == "footnotes":
            notes = block.get("notes", [])
            if not isinstance(notes, list):
                raise PackagingError(f"{context}: footnotes.notes must be an array")
            section_title = block.get("title", "注释")
            note_parts: list[str] = []
            if section_title:
                note_parts.append(f'<h2 class="footnotes-title">{_esc(section_title)}</h2>')
            for note_index, note in enumerate(notes, start=1):
                note_context = f"{context}, note {note_index}"
                if not isinstance(note, dict):
                    raise PackagingError(f"{note_context}: note must be an object")
                note_id = _text(note.get("id")).strip() or f"fn-{index}-{note_index}"
                marker = _text(note.get("marker", note_index))
                content = _inline(note, note_context)
                ref_ids = [_text(item).strip() for item in _as_list(note.get("ref_ids")) if _text(item).strip()]
                backlinks = "".join(
                    f' <a epub:type="backlink" class="footnote-backlink" href="#{_attr(ref_id)}" '
                    f'aria-label="返回正文{back_index if len(ref_ids) > 1 else ""}">↩</a>'
                    for back_index, ref_id in enumerate(ref_ids, start=1)
                )
                note_parts.append(
                    f'<aside epub:type="footnote" role="doc-footnote" id="{_attr(note_id)}">'
                    f'<p><span class="footnote-marker">{_esc(marker)}</span>'
                    f'<span class="footnote-text">{content}</span>{backlinks}</p></aside>'
                )
            class_attr = _class_attr(block.get("class", "footnotes"), context)
            body_parts.append(
                f'<section epub:type="footnotes"{block_id}{class_attr}>'
                f'{"".join(note_parts)}</section>'
            )
        elif block_type == "raw_html":
            fragment = _text(block.get("html"))
            _validate_fragment(fragment, context)
            if block.get("id"):
                body_parts.append(f"<div{block_id}>{fragment}</div>")
            else:
                body_parts.append(fragment)
        else:
            raise PackagingError(f"{context}: unsupported block type {block_type!r}")

    body_type = _chapter_kind(chapter.get("kind"))
    xhtml = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}" xml:lang="{_attr(chapter_language)}" lang="{_attr(chapter_language)}">
<head>
  <meta charset="UTF-8"/>
  <title>{_esc(title)}</title>
  <link rel="stylesheet" type="text/css" href="../styles/book.css"/>
</head>
<body epub:type="{_attr(body_type)}">
{chr(10).join(body_parts)}
</body>
</html>
'''
    root = _parse_xml(xhtml.encode("utf-8"), f"generated {filename}")

    # Some source pages begin in the middle of a paragraph.  In that case the
    # assembler keeps the paragraph reflowable and places the pagebreak span
    # inside its controlled XHTML instead of emitting a separate block.  Scan
    # the finished chapter so those inline markers are represented in the EPUB
    # 3 page-list and the legacy NCX pageList as well.
    scanned_page_refs: list[PageReference] = []
    seen_page_anchors: set[str] = set()
    for element in root.iter():
        if "pagebreak" not in _token_attr(element, EPUB_NS, "type"):
            continue
        anchor = _text(element.get("id")).strip()
        if not anchor:
            raise PackagingError(
                f"chapter {title!r}: every pagebreak, including inline markers, must have an id"
            )
        if anchor in seen_page_anchors:
            raise PackagingError(f"chapter {title!r}: duplicate pagebreak id {anchor!r}")
        seen_page_anchors.add(anchor)
        label = _text(element.get("aria-label", element.get("title"))).strip()
        if not label:
            label = re.sub(r"^page-", "", anchor) or anchor
        scanned_page_refs.append(PageReference(label, label, filename, anchor))

    return xhtml, scanned_page_refs


def _parse_xml(data: bytes, context: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise PackagingError(f"{context}: XML parse error: {exc}") from exc


def _nav_child_parts(
    children: list[Any],
    chapter_filename: str,
    chapter_files: dict[str, str],
) -> str:
    if not children:
        return ""
    items: list[str] = []
    for index, child in enumerate(children, start=1):
        if not isinstance(child, dict):
            raise PackagingError(f"nav_children[{index}] must be an object")
        label = _text(child.get("nav_title", child.get("title", child.get("text")))).strip()
        if not label:
            raise PackagingError("a nav_children item is missing title")
        target_file = chapter_filename
        chapter_id = _text(child.get("chapter_id")).strip()
        if chapter_id:
            if chapter_id not in chapter_files:
                raise PackagingError(f"nav child references unknown chapter_id {chapter_id!r}")
            target_file = chapter_files[chapter_id]
        href = _text(child.get("href")).strip()
        anchor = _text(child.get("id", child.get("anchor"))).strip()
        if href:
            if href.startswith("#"):
                href = f"{target_file}{href}"
        elif anchor:
            href = f"{target_file}#{anchor}"
        else:
            href = target_file
        nested = _nav_child_parts(
            _as_list(child.get("children", child.get("nav_children"))),
            target_file,
            chapter_files,
        )
        items.append(f'<li><a href="{_attr(href)}">{_esc(label)}</a>{nested}</li>')
    return f'<ol>{"".join(items)}</ol>'


def _ui_labels(language: str) -> dict[str, str]:
    """Return the small set of reader-facing labels used by the package."""
    if language.lower().startswith("zh"):
        return {
            "contents": "目录",
            "navigation": "导航",
            "cover": "封面",
            "body": "正文",
            "pages": "页码",
        }
    return {
        "contents": "Contents",
        "navigation": "Navigation",
        "cover": "Cover",
        "body": "Body",
        "pages": "Pages",
    }


def _build_nav(
    title: str,
    language: str,
    chapters: list[ChapterOutput],
    pages: list[PageReference],
) -> str:
    labels = _ui_labels(language)
    chapter_files = {chapter.chapter_id: chapter.filename for chapter in chapters}
    toc_items: list[str] = []
    for chapter in chapters:
        children = _nav_child_parts(chapter.nav_children, chapter.filename, chapter_files)
        toc_items.append(
            f'<li><a href="{_attr(chapter.filename)}">{_esc(chapter.nav_title)}</a>{children}</li>'
        )
    page_items = "".join(
        f'<li><a href="{_attr(page.filename)}#{_attr(page.anchor)}">{_esc(page.label)}</a></li>'
        for page in pages
    )
    page_list_nav = (
        f'''<nav epub:type="page-list" id="page-list" role="doc-pagelist" hidden="hidden">
  <h2>{_esc(labels["pages"])}</h2>
  <ol>{page_items}</ol>
</nav>'''
        if pages
        else ""
    )
    body_chapter = next(
        (chapter for chapter in chapters if "bodymatter" in chapter.kind.split()),
        chapters[0],
    )
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}" xml:lang="{_attr(language)}" lang="{_attr(language)}">
<head>
  <meta charset="UTF-8"/>
  <title>{_esc(title)} — {_esc(labels["contents"])}</title>
  <link rel="stylesheet" type="text/css" href="styles/book.css"/>
</head>
<body>
<nav epub:type="toc" id="toc" role="doc-toc">
  <h1>{_esc(labels["contents"])}</h1>
  <ol>{''.join(toc_items)}</ol>
</nav>
<nav epub:type="landmarks" id="landmarks" hidden="hidden">
  <h2>{_esc(labels["navigation"])}</h2>
  <ol>
    <li><a epub:type="cover" href="text/cover.xhtml">{_esc(labels["cover"])}</a></li>
    <li><a epub:type="bodymatter" href="{_attr(body_chapter.filename)}">{_esc(labels["body"])}</a></li>
  </ol>
</nav>
{page_list_nav}
</body>
</html>
'''


def _ncx_nav_points(
    chapters: list[ChapterOutput],
    chapter_files: dict[str, str],
) -> tuple[str, int]:
    play_order = 0

    def child_points(children: list[Any], chapter_filename: str, prefix: str) -> str:
        nonlocal play_order
        points: list[str] = []
        for index, child in enumerate(children, start=1):
            if not isinstance(child, dict):
                continue
            label = _text(child.get("nav_title", child.get("title", child.get("text")))).strip()
            target_file = chapter_filename
            chapter_id = _text(child.get("chapter_id")).strip()
            if chapter_id:
                target_file = chapter_files[chapter_id]
            href = _text(child.get("href")).strip()
            anchor = _text(child.get("id", child.get("anchor"))).strip()
            if href:
                if href.startswith("#"):
                    href = f"{target_file}{href}"
            elif anchor:
                href = f"{target_file}#{anchor}"
            else:
                href = target_file
            play_order += 1
            current_order = play_order
            nested = child_points(
                _as_list(child.get("children", child.get("nav_children"))),
                target_file,
                f"{prefix}-{index}",
            )
            points.append(
                f'<navPoint id="nav-{prefix}-{index}" playOrder="{current_order}">'
                f'<navLabel><text>{_esc(label)}</text></navLabel>'
                f'<content src="{_attr(href)}"/>{nested}</navPoint>'
            )
        return "".join(points)

    points: list[str] = []
    for index, chapter in enumerate(chapters, start=1):
        play_order += 1
        current_order = play_order
        nested = child_points(chapter.nav_children, chapter.filename, str(index))
        points.append(
            f'<navPoint id="nav-{index}" playOrder="{current_order}">'
            f'<navLabel><text>{_esc(chapter.nav_title)}</text></navLabel>'
            f'<content src="{_attr(chapter.filename)}"/>{nested}</navPoint>'
        )
    return "".join(points), play_order


def _navigation_depth(chapters: list[ChapterOutput]) -> int:
    def children_depth(children: list[Any]) -> int:
        depths = [0]
        for child in children:
            if isinstance(child, dict):
                nested = _as_list(child.get("children", child.get("nav_children")))
                depths.append(1 + children_depth(nested))
        return max(depths)

    return max((1 + children_depth(chapter.nav_children) for chapter in chapters), default=1)


def _build_ncx(
    identifier: str,
    title: str,
    language: str,
    creators: list[dict[str, str]],
    chapters: list[ChapterOutput],
    pages: list[PageReference],
) -> str:
    labels = _ui_labels(language)
    chapter_files = {chapter.chapter_id: chapter.filename for chapter in chapters}
    nav_points, play_order = _ncx_nav_points(chapters, chapter_files)
    page_targets: list[str] = []
    for index, page in enumerate(pages, start=1):
        play_order += 1
        page_type = "normal" if page.label.isdecimal() else "front"
        value = page.label if page.label.isdecimal() else str(index)
        page_targets.append(
            f'<pageTarget id="page-target-{index}" type="{page_type}" value="{_attr(value)}" '
            f'playOrder="{play_order}"><navLabel><text>{_esc(page.label)}</text></navLabel>'
            f'<content src="{_attr(page.filename)}#{_attr(page.anchor)}"/></pageTarget>'
        )
    author_meta = "".join(
        f'<docAuthor><text>{_esc(creator["name"])}</text></docAuthor>' for creator in creators
    )
    page_list = (
        f'<pageList><navLabel><text>{_esc(labels["pages"])}</text></navLabel>'
        f'{"".join(page_targets)}</pageList>'
        if page_targets
        else ""
    )
    numeric_labels = [int(page.label) for page in pages if page.label.isdecimal()]
    max_page_number = max(numeric_labels, default=0)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="{NCX_NS}" version="2005-1" xml:lang="{_attr(language)}">
<head>
  <meta name="dtb:uid" content="{_attr(identifier)}"/>
  <meta name="dtb:depth" content="{_navigation_depth(chapters)}"/>
  <meta name="dtb:totalPageCount" content="{len(pages)}"/>
  <meta name="dtb:maxPageNumber" content="{max_page_number}"/>
</head>
<docTitle><text>{_esc(title)}</text></docTitle>
{author_meta}
<navMap>{nav_points}</navMap>
{page_list}
</ncx>
'''


def _build_cover_xhtml(title: str, language: str, cover: Asset, alt: str) -> str:
    labels = _ui_labels(language)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}" xml:lang="{_attr(language)}" lang="{_attr(language)}">
<head>
  <meta charset="UTF-8"/>
  <title>{_esc(title)} — {_esc(labels["cover"])}</title>
  <link rel="stylesheet" type="text/css" href="../styles/book.css"/>
</head>
<body epub:type="cover" class="cover-page">
  <section epub:type="cover"><img src="../{_attr(cover.archive_path)}" alt="{_attr(alt)}"/></section>
</body>
</html>
'''


def _metadata_xml(metadata: dict[str, Any], identifier: str, modified: str, creators: list[dict[str, str]]) -> str:
    title = _text(metadata["title"])
    language = _text(metadata.get("language", "zh-CN"))
    parts = [
        f'<dc:identifier id="pub-id">{_esc(identifier)}</dc:identifier>',
        f'<dc:title id="title">{_esc(title)}</dc:title>',
        f'<dc:language>{_esc(language)}</dc:language>',
    ]
    for index, creator in enumerate(creators, start=1):
        parts.append(f'<dc:creator id="creator-{index}">{_esc(creator["name"])}</dc:creator>')
        if creator["role"]:
            parts.append(
                f'<meta refines="#creator-{index}" property="role" scheme="marc:relators">'
                f'{_esc(creator["role"])}</meta>'
            )
        if creator["file_as"]:
            parts.append(
                f'<meta refines="#creator-{index}" property="file-as">{_esc(creator["file_as"])}</meta>'
            )
    scalar_fields = (
        ("publisher", "publisher"),
        ("date", "date"),
        ("description", "description"),
        ("rights", "rights"),
        ("source", "source"),
    )
    for field, dc_name in scalar_fields:
        value = metadata.get(field)
        if value:
            parts.append(f'<dc:{dc_name}>{_esc(value)}</dc:{dc_name}>')
    for subject in _as_list(metadata.get("subjects", metadata.get("subject"))):
        if _text(subject).strip():
            parts.append(f'<dc:subject>{_esc(subject)}</dc:subject>')
    schema_lists = (
        ("access_modes", "access_mode", "schema:accessMode"),
        ("accessibility_features", "accessibility_feature", "schema:accessibilityFeature"),
        ("accessibility_hazards", "accessibility_hazard", "schema:accessibilityHazard"),
        ("access_modes_sufficient", "access_mode_sufficient", "schema:accessModeSufficient"),
    )
    for plural, singular, property_name in schema_lists:
        for value in _as_list(metadata.get(plural, metadata.get(singular))):
            if _text(value).strip():
                parts.append(f'<meta property="{property_name}">{_esc(value)}</meta>')
    accessibility_summary = _text(metadata.get("accessibility_summary")).strip()
    if accessibility_summary:
        parts.append(
            f'<meta property="schema:accessibilitySummary">'
            f'{_esc(accessibility_summary)}</meta>'
        )
    parts.extend(
        [
            f'<meta property="dcterms:modified">{modified}</meta>',
            '<meta property="rendition:layout">reflowable</meta>',
            '<meta property="rendition:orientation">auto</meta>',
            '<meta property="rendition:spread">auto</meta>',
            '<meta name="cover" content="cover-image"/>',
        ]
    )
    return "\n    ".join(parts)


def _build_opf(
    metadata: dict[str, Any],
    identifier: str,
    modified: str,
    creators: list[dict[str, str]],
    chapters: list[ChapterOutput],
    assets: list[Asset],
    cover: Asset,
) -> str:
    labels = _ui_labels(_text(metadata.get("language", "zh-CN")))
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="styles/book.css" media-type="text/css"/>',
        '<item id="cover-page" href="text/cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    for index, chapter in enumerate(chapters, start=1):
        manifest.append(
            f'<item id="chapter-{index:03d}" href="{_attr(chapter.filename)}" media-type="application/xhtml+xml"/>'
        )
    for index, asset in enumerate(assets, start=1):
        properties = ' properties="cover-image"' if asset is cover else ""
        item_id = "cover-image" if asset is cover else f"image-{index:03d}"
        manifest.append(
            f'<item id="{item_id}" href="{_attr(asset.archive_path)}" media-type="{_attr(asset.media_type)}"{properties}/>'
        )
    spine = ['<itemref idref="cover-page" linear="no"/>']
    for index, chapter in enumerate(chapters, start=1):
        linear = "yes" if chapter.linear else "no"
        spine.append(f'<itemref idref="chapter-{index:03d}" linear="{linear}"/>')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="{OPF_NS}" xmlns:dc="{DC_NS}" unique-identifier="pub-id" version="3.0" xml:lang="{_attr(metadata.get('language', 'zh-CN'))}" prefix="rendition: http://www.idpf.org/vocab/rendition/#">
  <metadata>
    {_metadata_xml(metadata, identifier, modified, creators)}
  </metadata>
  <manifest>
    {chr(10).join(manifest)}
  </manifest>
  <spine toc="ncx" page-progression-direction="ltr">
    {chr(10).join(spine)}
  </spine>
  <guide>
    <reference type="cover" title="{_esc(labels['cover'])}" href="text/cover.xhtml"/>
  </guide>
</package>
'''


def _container_xml() -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<container xmlns="{CONTAINER_NS}" version="1.0">
  <rootfiles>
    <rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
'''


def _load_book(path: Path) -> dict[str, Any]:
    try:
        book = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise PackagingError(f"book JSON not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PackagingError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(book, dict):
        raise PackagingError("book JSON root must be an object")
    schema_version = book.get("schema_version", 1)
    if schema_version != 1:
        raise PackagingError(f"unsupported book schema_version: {schema_version!r}")
    metadata = book.get("metadata")
    if not isinstance(metadata, dict):
        raise PackagingError("book.metadata must be an object")
    if not _text(metadata.get("title")).strip():
        raise PackagingError("book.metadata.title is required")
    chapters = book.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        raise PackagingError("book.chapters must be a non-empty array")
    return book


def _identifier(metadata: dict[str, Any], creators: list[dict[str, str]]) -> str:
    value = _text(metadata.get("identifier")).strip()
    if value:
        return value
    seed = "\n".join(
        [_text(metadata.get("title")), *[creator["name"] for creator in creators], _text(metadata.get("source"))]
    )
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, seed)}"


def _default_output(title: str) -> Path:
    filename = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "-", title).strip(" .-") or "book"
    return Path("dist") / f"{filename[:100]}.epub"


def _zip_info(name: str, timestamp: tuple[int, int, int, int, int, int], compression: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, timestamp)
    info.compress_type = compression
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    return info


def _write_epub(
    output: Path,
    entries: dict[str, bytes],
    timestamp: tuple[int, int, int, int, int, int],
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    try:
        with zipfile.ZipFile(temporary, "w") as archive:
            archive.writestr(
                _zip_info("mimetype", timestamp, zipfile.ZIP_STORED),
                b"application/epub+zip",
            )
            for name in sorted(entries):
                archive.writestr(
                    _zip_info(name, timestamp, zipfile.ZIP_DEFLATED),
                    entries[name],
                    compresslevel=9,
                )
        os.replace(temporary, output)
    except Exception:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise


def build_epub(book_path: Path, assets_dir: Path | None, output: Path | None, check: bool = True) -> tuple[Path, dict[str, Any]]:
    book_path = book_path.resolve()
    book = _load_book(book_path)
    metadata = book["metadata"]
    title = _text(metadata["title"]).strip()
    language = _text(metadata.get("language", "zh-CN")).strip() or "zh-CN"
    creators = _normalize_creators(metadata)
    identifier = _identifier(metadata, creators)
    modified = _modified_timestamp(metadata)
    resolved_assets = (assets_dir or (book_path.parent / "assets")).resolve()
    registry = AssetRegistry(book_path.parent, resolved_assets)

    cover_src, cover_alt = _cover_source(book, resolved_assets)
    if cover_src:
        cover_asset = registry.register(cover_src, cover=True)
    else:
        cover_asset = registry.generated_cover(title, creators[0]["name"] if creators else "")

    chapter_outputs: list[ChapterOutput] = []
    page_references: list[PageReference] = []
    chapter_ids: set[str] = set()
    for index, chapter in enumerate(book["chapters"], start=1):
        if not isinstance(chapter, dict):
            raise PackagingError(f"chapters[{index - 1}] must be an object")
        chapter_id = _text(chapter.get("id", f"chapter-{index:03d}")).strip()
        if not chapter_id:
            raise PackagingError(f"chapters[{index - 1}].id cannot be empty")
        if chapter_id in chapter_ids:
            raise PackagingError(f"duplicate chapter id: {chapter_id!r}")
        chapter_ids.add(chapter_id)
        filename = f"text/chapter-{index:03d}.xhtml"
        xhtml, pages = _render_chapter(chapter, index, filename, language, registry)
        page_references.extend(pages)
        chapter_outputs.append(
            ChapterOutput(
                chapter_id=chapter_id,
                title=_text(chapter["title"]),
                nav_title=_text(chapter.get("nav_title", chapter["title"])),
                kind=_chapter_kind(chapter.get("kind")),
                filename=filename,
                xhtml=xhtml,
                nav_children=_as_list(chapter.get("nav_children")),
                linear=_bool(chapter.get("linear"), True),
            )
        )

    cover_xhtml = _build_cover_xhtml(title, language, cover_asset, cover_alt)
    nav_xhtml = _build_nav(title, language, chapter_outputs, page_references)
    ncx = _build_ncx(identifier, title, language, creators, chapter_outputs, page_references)
    opf = _build_opf(metadata, identifier, modified, creators, chapter_outputs, registry.assets, cover_asset)

    custom_css = _text(book.get("css")).strip()
    css = BOOK_CSS + (f"\n\n/* book-specific styles */\n{custom_css}\n" if custom_css else "")
    entries: dict[str, bytes] = {
        "META-INF/container.xml": _container_xml().encode("utf-8"),
        "EPUB/package.opf": opf.encode("utf-8"),
        "EPUB/nav.xhtml": nav_xhtml.encode("utf-8"),
        "EPUB/toc.ncx": ncx.encode("utf-8"),
        "EPUB/styles/book.css": css.encode("utf-8"),
        "EPUB/text/cover.xhtml": cover_xhtml.encode("utf-8"),
    }
    for chapter in chapter_outputs:
        entries[f"EPUB/{chapter.filename}"] = chapter.xhtml.encode("utf-8")
    for asset in registry.assets:
        entries[f"EPUB/{asset.archive_path}"] = asset.data

    destination = (output or _default_output(title)).resolve()
    _write_epub(destination, entries, _zip_datetime(modified))
    report = validate_epub(destination) if check else {
        "path": str(destination),
        "entries": len(entries) + 1,
        "chapters": len(chapter_outputs),
        "pages": len(page_references),
    }
    return destination, report


def _archive_target(document: str, reference: str) -> tuple[str, str] | None:
    split = urlsplit(reference)
    if split.scheme or split.netloc:
        return None
    path = unquote(split.path)
    fragment = unquote(split.fragment)
    if path.startswith("/"):
        raise PackagingError(f"absolute archive reference in {document}: {reference}")
    target = posixpath.normpath(posixpath.join(posixpath.dirname(document), path)) if path else document
    if target == ".." or target.startswith("../"):
        raise PackagingError(f"reference escapes EPUB root in {document}: {reference}")
    return target, fragment


def _token_attr(element: ET.Element, namespace: str, name: str) -> set[str]:
    return set(element.attrib.get(f"{{{namespace}}}{name}", "").split())


def validate_epub(path: Path) -> dict[str, Any]:
    path = path.resolve()
    if not zipfile.is_zipfile(path):
        raise PackagingError(f"not a ZIP/EPUB archive: {path}")
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if not infos or infos[0].filename != "mimetype":
            raise PackagingError("EPUB mimetype must be the first ZIP entry")
        if infos[0].compress_type != zipfile.ZIP_STORED:
            raise PackagingError("EPUB mimetype entry must be stored without compression")
        if archive.read("mimetype") != b"application/epub+zip":
            raise PackagingError("EPUB mimetype entry has incorrect content")
        if len(names) != len(set(names)):
            raise PackagingError("EPUB contains duplicate ZIP entry names")
        for name in names:
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts:
                raise PackagingError(f"unsafe ZIP entry path: {name}")
            try:
                name.encode("ascii")
            except UnicodeEncodeError as exc:
                raise PackagingError(f"internal EPUB filename is not ASCII: {name}") from exc

        if "META-INF/container.xml" not in names:
            raise PackagingError("EPUB is missing META-INF/container.xml")
        container = _parse_xml(archive.read("META-INF/container.xml"), "container.xml")
        rootfile = container.find(f".//{{{CONTAINER_NS}}}rootfile")
        if rootfile is None or not rootfile.attrib.get("full-path"):
            raise PackagingError("container.xml does not declare a rootfile")
        package_path = rootfile.attrib["full-path"]
        if package_path not in names:
            raise PackagingError(f"container rootfile is missing: {package_path}")

        parsed: dict[str, ET.Element] = {}
        xml_suffixes = (".xml", ".opf", ".ncx", ".xhtml", ".svg")
        for name in names:
            if name.endswith(xml_suffixes):
                parsed[name] = _parse_xml(archive.read(name), name)

        package = parsed[package_path]
        if package.tag != f"{{{OPF_NS}}}package":
            raise PackagingError("rootfile is not an OPF package document")
        manifest_items = package.findall(f".//{{{OPF_NS}}}manifest/{{{OPF_NS}}}item")
        manifest_by_id: dict[str, ET.Element] = {}
        manifest_targets: set[str] = set()
        nav_targets: list[str] = []
        cover_targets: list[str] = []
        for item in manifest_items:
            item_id = item.attrib.get("id", "")
            href = item.attrib.get("href", "")
            if not item_id or item_id in manifest_by_id:
                raise PackagingError(f"invalid or duplicate manifest id: {item_id!r}")
            manifest_by_id[item_id] = item
            resolved = _archive_target(package_path, href)
            if resolved is None:
                raise PackagingError(f"external manifest href is not allowed: {href}")
            target, _ = resolved
            if target not in names:
                raise PackagingError(f"manifest resource is missing: {target}")
            manifest_targets.add(target)
            properties = set(item.attrib.get("properties", "").split())
            if "nav" in properties:
                nav_targets.append(target)
            if "cover-image" in properties:
                cover_targets.append(target)
        if len(nav_targets) != 1:
            raise PackagingError("OPF manifest must contain exactly one nav document")
        if len(cover_targets) != 1:
            raise PackagingError("OPF manifest must contain exactly one cover-image")
        for itemref in package.findall(f".//{{{OPF_NS}}}spine/{{{OPF_NS}}}itemref"):
            if itemref.attrib.get("idref") not in manifest_by_id:
                raise PackagingError(f"spine has unknown idref: {itemref.attrib.get('idref')}")

        ids_by_document: dict[str, dict[str, ET.Element]] = {}
        for name, root in parsed.items():
            ids: dict[str, ET.Element] = {}
            for element in root.iter():
                element_id = element.attrib.get("id")
                if element_id:
                    if element_id in ids:
                        raise PackagingError(f"duplicate id {element_id!r} in {name}")
                    ids[element_id] = element
            ids_by_document[name] = ids

        checked_references = 0
        footnote_references = 0
        pagebreaks = 0
        for document, root in parsed.items():
            for element in root.iter():
                epub_types = _token_attr(element, EPUB_NS, "type")
                if "pagebreak" in epub_types:
                    pagebreaks += 1
                for attribute in ("href", "src"):
                    reference = element.attrib.get(attribute)
                    if not reference:
                        continue
                    resolved = _archive_target(document, reference)
                    if resolved is None:
                        continue
                    target, fragment = resolved
                    if target not in names:
                        raise PackagingError(f"broken {attribute} in {document}: {reference}")
                    if fragment and fragment not in ids_by_document.get(target, {}):
                        raise PackagingError(f"broken fragment in {document}: {reference}")
                    checked_references += 1
                    if attribute == "href" and "noteref" in epub_types:
                        target_element = ids_by_document.get(target, {}).get(fragment)
                        if target_element is None or "footnote" not in _token_attr(target_element, EPUB_NS, "type"):
                            raise PackagingError(f"noteref does not target a footnote in {document}: {reference}")
                        footnote_references += 1

        nav_root = parsed.get(nav_targets[0])
        if nav_root is None:
            raise PackagingError("nav document is not XML/XHTML")
        nav_types = [
            _token_attr(element, EPUB_NS, "type")
            for element in nav_root.iter()
            if element.tag == f"{{{XHTML_NS}}}nav"
        ]
        if not any("toc" in tokens for tokens in nav_types):
            raise PackagingError("nav document is missing epub:type='toc'")
        if pagebreaks and not any("page-list" in tokens for tokens in nav_types):
            raise PackagingError("nav document is missing a page-list")

        chapter_count = sum(
            1
            for item in manifest_items
            if item.attrib.get("media-type") == "application/xhtml+xml"
            and item.attrib.get("id", "").startswith("chapter-")
        )
        return {
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "entries": len(names),
            "manifest_items": len(manifest_items),
            "chapters": chapter_count,
            "pagebreaks": pagebreaks,
            "footnote_references": footnote_references,
            "checked_internal_references": checked_references,
            "xml_documents": len(parsed),
        }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Package normalized book.json and assets as a validated EPUB 3 archive."
    )
    parser.add_argument("--book", type=Path, default=Path("work/book.json"), help="normalized book JSON")
    parser.add_argument("--assets", type=Path, help="asset directory (default: next to book.json)")
    parser.add_argument("-o", "--output", type=Path, help="destination .epub path")
    parser.add_argument("--validate", type=Path, metavar="EPUB", help="validate an existing EPUB and exit")
    parser.add_argument("--no-check", action="store_true", help="skip post-build structural validation")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.validate:
            report = validate_epub(args.validate)
        else:
            _, report = build_epub(args.book, args.assets, args.output, check=not args.no_check)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (PackagingError, OSError, zipfile.BadZipFile) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
