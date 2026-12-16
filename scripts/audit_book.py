#!/usr/bin/env python3
"""Audit a normalized ``book.json`` before it is packaged as an EPUB.

The checks in this module are deliberately publication-independent.  They
cover the stable ``book.json`` contract: metadata, Unicode hygiene, local
assets, identifiers, navigation, source-page markers, controlled XHTML, and
footnote round trips.  Source-specific fidelity checks (OCR confidence,
chapter numbering, table counts, textual conservation, and similar editorial
decisions) belong in a book's own audit script.

An optional expectation file can add release assertions without changing this
auditor.  Its small schema is::

    {
      "schema_version": 1,
      "book_id": "example-book",
      "metadata": {"title": "Example", "creators": ["Author"],
                   "language": "en"},
      "requirements": {"require_raster_cover": true},
      "expected": {
        "chapter_ids": ["title-page", "chapter-1"],
        "counts": {"chapter_documents": 2, "pagebreaks": 10},
        "required_phrases": ["text that must survive"],
        "forbidden_phrases": ["third-party watermark"]
      }
    }

The command always prints one stable JSON report.  It exits with status 0 only
when the report contains no errors; warnings do not change the exit status.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any, Iterable, Iterator
import unicodedata
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

if __package__:
    from .package_epub import PackagingError, image_max_width
else:
    from package_epub import PackagingError, image_max_width


XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
SAFE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
KIND_TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
SUPPORTED_IMAGE_SUFFIXES = frozenset({".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"})
RASTER_COVER_SUFFIXES = frozenset({".jpeg", ".jpg", ".png"})
SUPPORTED_BLOCK_TYPES = frozenset(
    {"pagebreak", "heading", "paragraph", "image", "footnotes", "raw_html"}
)


def empty_stats() -> dict[str, int]:
    """Return report counters in their stable output order."""

    return {
        "chapter_documents": 0,
        "bodymatter_documents": 0,
        "nav_items": 0,
        "pagebreaks": 0,
        "footnotes": 0,
        "noterefs": 0,
        "images": 0,
        "cover_images": 0,
        "headings": 0,
        "paragraphs": 0,
        "required_phrases_checked": 0,
        "forbidden_phrases_checked": 0,
        "forbidden_phrase_hits": 0,
    }


@dataclass
class Audit:
    errors: list[dict[str, str]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)

    def error(self, code: str, path: str, message: str) -> None:
        self.errors.append({"code": code, "path": path, "message": message})

    def warning(self, code: str, path: str, message: str) -> None:
        self.warnings.append({"code": code, "path": path, "message": message})


@dataclass(frozen=True)
class Noteref:
    reference_id: str
    target_id: str
    path: str


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--book",
        type=Path,
        default=Path("work/book.json"),
        help="normalized book JSON (default: work/book.json)",
    )
    parser.add_argument(
        "--assets",
        type=Path,
        help="asset directory (default: an assets directory beside book.json)",
    )
    parser.add_argument(
        "--expect-config",
        type=Path,
        help="optional release expectations JSON",
    )
    return parser.parse_args(argv)


def load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ValueError(f"{label} not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} root must be an object")
    return value


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def strings_in(value: Any, path: str = "$") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from strings_in(item, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from strings_in(item, f"{path}.{key}")


def is_private_use(character: str) -> bool:
    value = ord(character)
    return (
        0xE000 <= value <= 0xF8FF
        or 0xF0000 <= value <= 0xFFFFD
        or 0x100000 <= value <= 0x10FFFD
    )


def audit_unicode(book: dict[str, Any], audit: Audit) -> None:
    for path, value in strings_in(book):
        bad: set[str] = set()
        for character in value:
            category = unicodedata.category(character)
            if (
                character == "\ufffd"
                or is_private_use(character)
                or category == "Cs"
                or (category == "Cc" and character not in "\t\n\r")
            ):
                bad.add(character)
        if not bad:
            continue
        labels = ", ".join(f"U+{ord(character):04X}" for character in sorted(bad, key=ord))
        audit.error(
            "invalid-unicode",
            path,
            f"contains replacement, private-use, surrogate, or control characters: {labels}",
        )


def normalize_creators(metadata: dict[str, Any]) -> list[str]:
    raw = metadata.get(
        "creators",
        metadata.get("creator", metadata.get("authors", metadata.get("author"))),
    )
    result: list[str] = []
    for item in as_list(raw):
        if isinstance(item, dict):
            name = str(item.get("name", item.get("value", ""))).strip()
        else:
            name = str(item).strip()
        if name:
            result.append(name)
    return result


def epub_types(element: ET.Element) -> set[str]:
    return set(element.attrib.get(f"{{{EPUB_NS}}}type", "").split())


def safe_identifier(value: Any, path: str, audit: Audit, *, required: bool) -> str:
    identifier = "" if value is None else str(value).strip()
    if not identifier:
        if required:
            audit.error("missing-id", path, "identifier is required")
        return ""
    if not SAFE_ID_RE.fullmatch(identifier):
        audit.error(
            "unsafe-id",
            path,
            f"identifier must match {SAFE_ID_RE.pattern}: {identifier!r}",
        )
    return identifier


def register_identifier(
    identifier: str,
    path: str,
    identifiers: dict[str, str],
    audit: Audit,
) -> None:
    if not identifier:
        return
    previous = identifiers.get(identifier)
    if previous is not None:
        audit.error(
            "duplicate-id",
            path,
            f"id {identifier!r} duplicates {previous} in the same chapter",
        )
    else:
        identifiers[identifier] = path


def parse_fragment(fragment: Any, path: str, audit: Audit) -> ET.Element | None:
    text = "" if fragment is None else str(fragment)
    wrapper = f'<root xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}">{text}</root>'
    try:
        return ET.fromstring(wrapper)
    except ET.ParseError as exc:
        audit.error("invalid-xhtml", path, f"controlled XHTML is not well formed: {exc}")
        return None


def resolve_asset(src: str, book_path: Path, assets_dir: Path) -> Path | None:
    split = urlsplit(src)
    if split.scheme or split.netloc:
        return None
    raw = Path(unquote(split.path))
    candidates = (
        [raw]
        if raw.is_absolute()
        else [assets_dir / raw, book_path.parent / raw, assets_dir / raw.name]
    )
    return next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)


def audit_image_source(
    src: str,
    path: str,
    book_path: Path,
    assets_dir: Path,
    audit: Audit,
) -> None:
    if not src:
        audit.error("missing-image-src", path, "image src is required")
        return
    resolved = resolve_asset(src, book_path, assets_dir)
    if resolved is None:
        audit.error("missing-image", path, f"image asset does not exist: {src!r}")
        return
    if resolved.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        audit.error(
            "unsupported-image",
            path,
            f"image format is not supported by package_epub.py: {resolved.suffix or '(none)'}",
        )


def audit_cover(
    book: dict[str, Any],
    book_path: Path,
    assets_dir: Path,
    audit: Audit,
) -> int:
    cover = book.get("cover")
    if not cover:
        audit.error("missing-cover", "$.cover", "a curated cover is required")
        return 0
    if isinstance(cover, dict):
        src = str(cover.get("src", "")).strip()
        alt = str(cover.get("alt", "")).strip()
        if not alt:
            audit.error("missing-alt", "$.cover.alt", "cover image needs non-empty alt text")
    else:
        src = str(cover).strip()
        audit.warning(
            "implicit-cover-alt",
            "$.cover",
            "string-form cover uses the publication title as fallback alt text",
        )
    audit_image_source(src, "$.cover.src", book_path, assets_dir, audit)
    return 1 if src and resolve_asset(src, book_path, assets_dir) is not None else 0


def raster_image_signature(path: Path) -> str | None:
    with path.open("rb") as handle:
        header = handle.read(12)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    return None


def inspect_fragment(
    root: ET.Element,
    path: str,
    identifiers: dict[str, str],
    pagebreaks: list[tuple[str, str]],
    noterefs: dict[str, Noteref],
    audit: Audit,
) -> None:
    for element_index, element in enumerate(root.iter()):
        if element is root:
            continue
        element_path = f"{path}#element-{element_index}"
        identifier = safe_identifier(
            element.get("id"), f"{element_path}.id", audit, required=False
        )
        register_identifier(identifier, element_path, identifiers, audit)
        types = epub_types(element)

        if "pagebreak" in types:
            if not identifier:
                audit.error("missing-pagebreak-id", element_path, "inline pagebreak needs an id")
            else:
                pagebreaks.append((identifier, element_path))
            if element.attrib.get("role") != "doc-pagebreak":
                audit.error(
                    "invalid-pagebreak-role",
                    element_path,
                    "inline pagebreak must use role='doc-pagebreak'",
                )
            if not (element.attrib.get("aria-label") or element.attrib.get("title")):
                audit.error(
                    "missing-pagebreak-label",
                    element_path,
                    "inline pagebreak needs aria-label or title",
                )

        if "noteref" in types:
            if not identifier:
                audit.error("missing-noteref-id", element_path, "noteref needs an id for backlinks")
                continue
            if element.attrib.get("role") != "doc-noteref":
                audit.error(
                    "invalid-noteref-role",
                    element_path,
                    "noteref must use role='doc-noteref'",
                )
            href = element.attrib.get("href", "")
            split = urlsplit(href)
            if split.scheme or split.netloc or split.path or not split.fragment:
                audit.error(
                    "invalid-noteref-href",
                    element_path,
                    f"noteref must target a footnote in the same chapter: {href!r}",
                )
                continue
            target = unquote(split.fragment)
            previous = noterefs.get(identifier)
            if previous is not None:
                audit.error(
                    "duplicate-noteref-id",
                    element_path,
                    f"noteref id {identifier!r} was already used at {previous.path}",
                )
            else:
                noterefs[identifier] = Noteref(identifier, target, element_path)

        if element.tag == f"{{{XHTML_NS}}}img":
            audit.error(
                "raw-html-image",
                element_path,
                "use an image block so package_epub.py registers and describes the asset",
            )


def fragment_text(root: ET.Element) -> str:
    return "".join(root.itertext()).strip()


def audit_image_block(
    block: dict[str, Any],
    path: str,
    book_path: Path,
    assets_dir: Path,
    audit: Audit,
) -> None:
    src = str(block.get("src", "")).strip()
    alt = str(block.get("alt", "")).strip()
    audit_image_source(src, f"{path}.src", book_path, assets_dir, audit)
    try:
        image_max_width(block)
    except PackagingError as exc:
        audit.error("invalid-image-width", f"{path}.max_width_em", str(exc))
    if not alt:
        audit.error("missing-alt", f"{path}.alt", "image needs non-empty alt text")


def collect_chapter(
    chapter: dict[str, Any],
    chapter_index: int,
    book_path: Path,
    assets_dir: Path,
    audit: Audit,
) -> dict[str, Any]:
    chapter_path = f"$.chapters[{chapter_index}]"
    identifiers: dict[str, str] = {}
    pagebreaks: list[tuple[str, str]] = []
    noterefs: dict[str, Noteref] = {}
    notes: list[tuple[dict[str, Any], str]] = []
    text_parts: list[str] = [
        str(chapter.get("title", "")),
        str(chapter.get("nav_title", "")),
    ]
    image_count = 0
    heading_count = 0
    paragraph_count = 0

    blocks = chapter.get("blocks", [])
    if not isinstance(blocks, list):
        audit.error("invalid-blocks", f"{chapter_path}.blocks", "blocks must be an array")
        blocks = []

    for block_index, block in enumerate(blocks):
        path = f"{chapter_path}.blocks[{block_index}]"
        if not isinstance(block, dict):
            audit.error("invalid-block", path, "block must be an object")
            continue
        block_type = str(block.get("type", "")).strip()
        block_id = safe_identifier(block.get("id"), f"{path}.id", audit, required=False)
        register_identifier(block_id, path, identifiers, audit)
        if block_type not in SUPPORTED_BLOCK_TYPES:
            audit.error("unsupported-block", path, f"unsupported block type: {block_type!r}")
            continue

        if block_type == "pagebreak":
            if not block_id:
                audit.error("missing-pagebreak-id", f"{path}.id", "pagebreak block needs an id")
            else:
                pagebreaks.append((block_id, path))
            if not str(block.get("label", block.get("page", ""))).strip():
                audit.error("missing-pagebreak-label", path, "pagebreak needs page or label")

        elif block_type == "heading":
            heading_count += 1
            try:
                level = int(block.get("level", 2))
            except (TypeError, ValueError):
                audit.error("invalid-heading-level", f"{path}.level", "heading level must be an integer")
            else:
                if not 1 <= level <= 6:
                    audit.error(
                        "invalid-heading-level",
                        f"{path}.level",
                        "heading level must be between 1 and 6",
                    )

        elif block_type == "paragraph":
            paragraph_count += 1

        elif block_type == "image":
            image_count += 1
            audit_image_block(block, path, book_path, assets_dir, audit)
            text_parts.extend(
                [str(block.get("alt", "")), str(block.get("caption", ""))]
            )

        elif block_type == "footnotes":
            raw_notes = block.get("notes", [])
            if not isinstance(raw_notes, list):
                audit.error("invalid-footnotes", f"{path}.notes", "notes must be an array")
                raw_notes = []
            for note_index, note in enumerate(raw_notes):
                note_path = f"{path}.notes[{note_index}]"
                if not isinstance(note, dict):
                    audit.error("invalid-footnote", note_path, "note must be an object")
                    continue
                note_id = safe_identifier(note.get("id"), f"{note_path}.id", audit, required=True)
                register_identifier(note_id, note_path, identifiers, audit)
                if not str(note.get("marker", "")).strip():
                    audit.error(
                        "missing-footnote-marker",
                        f"{note_path}.marker",
                        "footnote marker is required",
                    )
                notes.append((note, note_path))
                if note.get("html") is not None:
                    root = parse_fragment(note.get("html"), f"{note_path}.html", audit)
                    if root is not None:
                        text_parts.append(fragment_text(root))
                        inspect_fragment(
                            root,
                            f"{note_path}.html",
                            identifiers,
                            pagebreaks,
                            noterefs,
                            audit,
                        )
                else:
                    text_parts.append(str(note.get("text", "")))

        fragment_fields: list[str] = []
        if block_type in {"heading", "paragraph", "raw_html"}:
            if block.get("html") is not None:
                fragment_fields.append("html")
            else:
                text_parts.append(str(block.get("text", "")))
        if block_type == "image" and block.get("caption_html") is not None:
            fragment_fields.append("caption_html")
        for field_name in fragment_fields:
            root = parse_fragment(block.get(field_name), f"{path}.{field_name}", audit)
            if root is None:
                continue
            text_parts.append(fragment_text(root))
            inspect_fragment(
                root,
                f"{path}.{field_name}",
                identifiers,
                pagebreaks,
                noterefs,
                audit,
            )

    note_by_id: dict[str, tuple[dict[str, Any], str]] = {}
    for note, path in notes:
        note_id = str(note.get("id", "")).strip()
        if note_id:
            if note_id in note_by_id:
                audit.error(
                    "duplicate-footnote-id",
                    f"{path}.id",
                    f"footnote id {note_id!r} duplicates {note_by_id[note_id][1]}",
                )
            else:
                note_by_id[note_id] = (note, path)

    reference_ids_by_note: dict[str, set[str]] = {}
    for note_id, (note, path) in note_by_id.items():
        raw_ref_ids = note.get("ref_ids")
        if raw_ref_ids is not None and not isinstance(raw_ref_ids, list):
            raw_ref_ids = [raw_ref_ids]
        ref_ids = [str(value).strip() for value in (raw_ref_ids or []) if str(value).strip()]
        if len(ref_ids) != len(set(ref_ids)):
            audit.error(
                "duplicate-footnote-backlink",
                f"{path}.ref_ids",
                f"footnote {note_id!r} contains duplicate reference ids",
            )
        if not ref_ids:
            audit.error(
                "orphan-footnote",
                f"{path}.ref_ids",
                f"footnote {note_id!r} has no noteref backlink",
            )
        reference_ids_by_note[note_id] = set(ref_ids)
        for ref_id in ref_ids:
            reference = noterefs.get(ref_id)
            if reference is None:
                audit.error(
                    "broken-footnote-backlink",
                    f"{path}.ref_ids",
                    f"backlink target {ref_id!r} does not identify a noteref",
                )
            elif reference.target_id != note_id:
                audit.error(
                    "misdirected-footnote-backlink",
                    f"{path}.ref_ids",
                    f"noteref {ref_id!r} targets {reference.target_id!r}, not {note_id!r}",
                )

    for ref_id, reference in noterefs.items():
        if reference.target_id not in note_by_id:
            audit.error(
                "broken-noteref",
                reference.path,
                f"noteref {ref_id!r} targets unknown footnote {reference.target_id!r}",
            )
        elif ref_id not in reference_ids_by_note.get(reference.target_id, set()):
            audit.error(
                "missing-footnote-backlink",
                reference.path,
                f"footnote {reference.target_id!r} does not list noteref {ref_id!r}",
            )

    return {
        "anchors": set(identifiers),
        "pagebreaks": pagebreaks,
        "noterefs": len(noterefs),
        "footnotes": len(notes),
        "images": image_count,
        "headings": heading_count,
        "paragraphs": paragraph_count,
        "text_parts": text_parts,
    }


def nav_target(
    child: dict[str, Any],
    current_chapter_id: str,
    chapter_ids: set[str],
    filename_to_chapter: dict[str, str],
    path: str,
    audit: Audit,
) -> tuple[str, str]:
    target_chapter = str(child.get("chapter_id", current_chapter_id)).strip()
    if target_chapter not in chapter_ids:
        audit.error(
            "unknown-nav-chapter",
            f"{path}.chapter_id",
            f"navigation references unknown chapter {target_chapter!r}",
        )
        target_chapter = current_chapter_id

    anchor = str(child.get("id", child.get("anchor", ""))).strip()
    href = str(child.get("href", "")).strip()
    if href:
        split = urlsplit(href)
        if split.scheme or split.netloc:
            audit.error(
                "external-nav-target",
                f"{path}.href",
                f"navigation href must be internal: {href!r}",
            )
        if split.path:
            normalized = PurePosixPath(unquote(split.path)).name
            mapped = filename_to_chapter.get(normalized)
            if mapped is None:
                audit.error(
                    "unknown-nav-document",
                    f"{path}.href",
                    f"navigation references unknown generated chapter file: {split.path!r}",
                )
            else:
                target_chapter = mapped
        if split.fragment:
            anchor = unquote(split.fragment)
    return target_chapter, anchor


def audit_navigation(
    chapters: list[dict[str, Any]],
    chapter_data: dict[str, dict[str, Any]],
    audit: Audit,
) -> int:
    chapter_ids = set(chapter_data)
    filename_to_chapter = {
        f"chapter-{index:03d}.xhtml": str(chapter.get("id", ""))
        for index, chapter in enumerate(chapters, start=1)
        if str(chapter.get("id", "")) in chapter_data
    }
    seen_targets: dict[tuple[str, str], str] = {}
    item_count = 0

    def visit(children: Any, current_chapter_id: str, path: str) -> None:
        nonlocal item_count
        if children is None:
            return
        if not isinstance(children, list):
            audit.error("invalid-navigation", path, "nav_children must be an array")
            return
        for index, child in enumerate(children):
            child_path = f"{path}[{index}]"
            if not isinstance(child, dict):
                audit.error("invalid-nav-item", child_path, "navigation item must be an object")
                continue
            item_count += 1
            title = str(
                child.get("nav_title", child.get("title", child.get("text", "")))
            ).strip()
            if not title:
                audit.error("missing-nav-title", child_path, "navigation item needs a title")
            target_chapter, anchor = nav_target(
                child,
                current_chapter_id,
                chapter_ids,
                filename_to_chapter,
                child_path,
                audit,
            )
            if anchor:
                safe_identifier(anchor, f"{child_path}.id", audit, required=True)
                if (
                    target_chapter in chapter_data
                    and anchor not in chapter_data[target_chapter]["anchors"]
                ):
                    audit.error(
                        "broken-nav-anchor",
                        child_path,
                        f"navigation target {target_chapter!r} has no anchor {anchor!r}",
                    )
            target = (target_chapter, anchor)
            if target in seen_targets:
                audit.error(
                    "duplicate-nav-target",
                    child_path,
                    f"navigation target duplicates {seen_targets[target]}",
                )
            else:
                seen_targets[target] = child_path
            visit(
                child.get("children", child.get("nav_children")),
                target_chapter,
                f"{child_path}.children",
            )

    for chapter_index, chapter in enumerate(chapters):
        chapter_id = str(chapter.get("id", ""))
        if chapter_id not in chapter_data:
            continue
        visit(
            chapter.get("nav_children"),
            chapter_id,
            f"$.chapters[{chapter_index}].nav_children",
        )
    return item_count


def normalized_phrase(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()


def expected_phrase_list(value: Any, path: str, audit: Audit) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        audit.error("invalid-expectation", path, "phrase expectation must be an array")
        return []
    result: list[str] = []
    for index, item in enumerate(value):
        phrase = normalized_phrase(item)
        if not phrase:
            audit.error("invalid-expectation", f"{path}[{index}]", "phrase cannot be empty")
        else:
            result.append(phrase)
    return result


def apply_expectations(
    book: dict[str, Any],
    book_path: Path,
    assets_dir: Path,
    chapters: list[dict[str, Any]],
    publication_text: str,
    stats: dict[str, int],
    config: dict[str, Any] | None,
    audit: Audit,
) -> None:
    if config is None:
        return
    if config.get("schema_version") != 1:
        audit.error(
            "expect-schema-version",
            "$expect.schema_version",
            "expectation schema_version must be integer 1",
        )

    requirements = config.get("requirements", {})
    if not isinstance(requirements, dict):
        audit.error(
            "invalid-expectation",
            "$expect.requirements",
            "requirements must be an object",
        )
        requirements = {}
    require_raster_cover = requirements.get("require_raster_cover", False)
    if not isinstance(require_raster_cover, bool):
        audit.error(
            "invalid-expectation",
            "$expect.requirements.require_raster_cover",
            "require_raster_cover must be a boolean",
        )
    elif require_raster_cover:
        cover = book.get("cover", {})
        raw_source = cover.get("src", "") if isinstance(cover, dict) else cover
        cover_source = str(raw_source).strip()
        cover_suffix = Path(cover_source).suffix.lower()
        if cover_suffix not in RASTER_COVER_SUFFIXES:
            audit.error(
                "cover-format",
                "$.cover.src",
                "release cover must use PNG or JPEG",
            )
        resolved_cover = resolve_asset(cover_source, book_path, assets_dir)
        if resolved_cover is not None and cover_suffix in RASTER_COVER_SUFFIXES:
            actual_format = raster_image_signature(resolved_cover)
            expected_format = "png" if cover_suffix == ".png" else "jpeg"
            if actual_format != expected_format:
                audit.error(
                    "cover-signature",
                    "$.cover.src",
                    f"cover extension expects {expected_format}, found {actual_format or 'unknown'} data",
                )

    expected = config.get("expected", {})
    if not isinstance(expected, dict):
        audit.error("invalid-expectation", "$expect.expected", "expected must be an object")
        expected = {}

    metadata_expectation = config.get("metadata", expected.get("metadata", {}))
    if metadata_expectation is not None and not isinstance(metadata_expectation, dict):
        audit.error(
            "invalid-expectation",
            "$expect.metadata",
            "metadata expectation must be an object",
        )
        metadata_expectation = {}
    actual_metadata = book.get("metadata", {})
    if not isinstance(actual_metadata, dict):
        actual_metadata = {}
    for key, wanted in (metadata_expectation or {}).items():
        path = f"$expect.metadata.{key}"
        if key in {"creator", "creators", "author", "authors"}:
            actual = normalize_creators(actual_metadata)
            wanted_names = normalize_creators({"creators": wanted})
            if actual != wanted_names:
                audit.error(
                    "metadata-mismatch",
                    path,
                    f"expected creators {wanted_names!r}, found {actual!r}",
                )
        else:
            actual = actual_metadata.get(key)
            if actual != wanted:
                audit.error(
                    "metadata-mismatch",
                    path,
                    f"expected {wanted!r}, found {actual!r}",
                )

    if "chapter_ids" in expected:
        wanted_ids = expected.get("chapter_ids")
        if not isinstance(wanted_ids, list) or not all(
            isinstance(value, str) for value in wanted_ids
        ):
            audit.error(
                "invalid-expectation",
                "$expect.expected.chapter_ids",
                "chapter_ids must be an array of strings",
            )
        else:
            actual_ids = [str(chapter.get("id", "")) for chapter in chapters]
            if actual_ids != wanted_ids:
                audit.error(
                    "chapter-order-mismatch",
                    "$expect.expected.chapter_ids",
                    f"expected {wanted_ids!r}, found {actual_ids!r}",
                )

    counts = expected.get("counts", {})
    if not isinstance(counts, dict):
        audit.error("invalid-expectation", "$expect.expected.counts", "counts must be an object")
    else:
        for key, wanted in counts.items():
            path = f"$expect.expected.counts.{key}"
            if key not in stats:
                audit.error("unknown-count", path, f"unknown audit counter: {key!r}")
                continue
            if isinstance(wanted, bool) or not isinstance(wanted, int) or wanted < 0:
                audit.error("invalid-expectation", path, "expected count must be a non-negative integer")
                continue
            if stats[key] != wanted:
                audit.error(
                    "count-mismatch",
                    path,
                    f"expected {wanted}, found {stats[key]}",
                )

    required = expected_phrase_list(
        expected.get("required_phrases"),
        "$expect.expected.required_phrases",
        audit,
    )
    forbidden = expected_phrase_list(
        expected.get("forbidden_phrases"),
        "$expect.expected.forbidden_phrases",
        audit,
    )
    stats["required_phrases_checked"] = len(required)
    stats["forbidden_phrases_checked"] = len(forbidden)
    for index, phrase in enumerate(required):
        if phrase not in publication_text:
            audit.error(
                "required-phrase-missing",
                f"$expect.expected.required_phrases[{index}]",
                f"required publication text is missing: {phrase!r}",
            )
    for index, phrase in enumerate(forbidden):
        hits = publication_text.count(phrase)
        stats["forbidden_phrase_hits"] += hits
        if hits:
            audit.error(
                "forbidden-phrase",
                f"$expect.expected.forbidden_phrases[{index}]",
                f"forbidden publication text occurs {hits} time(s): {phrase!r}",
            )


def audit_book(
    book: dict[str, Any],
    book_path: Path,
    assets_dir: Path,
    expect_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    audit = Audit()
    stats = empty_stats()
    audit_unicode(book, audit)

    if book.get("schema_version") != 1:
        audit.error("schema-version", "$.schema_version", "book schema_version must be integer 1")

    metadata = book.get("metadata")
    if not isinstance(metadata, dict):
        audit.error("invalid-metadata", "$.metadata", "metadata must be an object")
        metadata = {}
    if not str(metadata.get("title", "")).strip():
        audit.error("missing-title", "$.metadata.title", "publication title is required")
    language = str(metadata.get("language", "")).strip()
    if not language:
        audit.error("missing-language", "$.metadata.language", "publication language is required")
    elif not LANGUAGE_RE.fullmatch(language):
        audit.error(
            "invalid-language",
            "$.metadata.language",
            f"language must be a simple BCP 47 tag: {language!r}",
        )
    if metadata.get("creators") == []:
        if any(metadata.get(key) for key in ("creator", "authors", "author")):
            audit.error("conflicting-creator", "$.metadata", "unsigned metadata also contains a byline")
    elif not normalize_creators(metadata):
        audit.error("missing-creator", "$.metadata", "supply a creator or use creators: [] for an unsigned source")

    stats["cover_images"] = audit_cover(book, book_path, assets_dir, audit)

    raw_chapters = book.get("chapters")
    if not isinstance(raw_chapters, list) or not raw_chapters:
        audit.error("invalid-chapters", "$.chapters", "chapters must be a non-empty array")
        raw_chapters = []

    chapters: list[dict[str, Any]] = []
    chapter_ids: dict[str, str] = {}
    chapter_data: dict[str, dict[str, Any]] = {}
    all_chapter_data: list[dict[str, Any]] = []
    publication_text_parts = [value for _path, value in strings_in(metadata)]
    for index, chapter in enumerate(raw_chapters):
        path = f"$.chapters[{index}]"
        if not isinstance(chapter, dict):
            audit.error("invalid-chapter", path, "chapter must be an object")
            continue
        chapter_id = safe_identifier(chapter.get("id"), f"{path}.id", audit, required=True)
        if chapter_id:
            previous = chapter_ids.get(chapter_id)
            if previous is not None:
                audit.error(
                    "duplicate-chapter-id",
                    f"{path}.id",
                    f"chapter id {chapter_id!r} duplicates {previous}",
                )
            else:
                chapter_ids[chapter_id] = path
        if not str(chapter.get("title", "")).strip():
            audit.error("missing-chapter-title", f"{path}.title", "chapter title is required")
        if not str(chapter.get("nav_title", chapter.get("title", ""))).strip():
            audit.error(
                "missing-chapter-nav-title",
                f"{path}.nav_title",
                "chapter navigation title is required",
            )
        chapter_language = str(chapter.get("language", "")).strip()
        if chapter_language and not LANGUAGE_RE.fullmatch(chapter_language):
            audit.error(
                "invalid-language",
                f"{path}.language",
                f"language must be a simple BCP 47 tag: {chapter_language!r}",
            )
        kind = str(chapter.get("kind", "bodymatter")).strip() or "bodymatter"
        kind_tokens = kind.split()
        if any(not KIND_TOKEN_RE.fullmatch(token) for token in kind_tokens):
            audit.error("invalid-kind", f"{path}.kind", f"invalid chapter kind: {kind!r}")
        if "bodymatter" in kind_tokens:
            stats["bodymatter_documents"] += 1
        data = collect_chapter(chapter, index, book_path, assets_dir, audit)
        chapters.append(chapter)
        all_chapter_data.append(data)
        publication_text_parts.extend(data["text_parts"])
        if chapter_id and chapter_id not in chapter_data:
            chapter_data[chapter_id] = data

    stats["chapter_documents"] = len(chapters)
    stats["images"] = sum(int(data["images"]) for data in all_chapter_data)
    stats["headings"] = sum(int(data["headings"]) for data in all_chapter_data)
    stats["paragraphs"] = sum(int(data["paragraphs"]) for data in all_chapter_data)
    stats["footnotes"] = sum(int(data["footnotes"]) for data in all_chapter_data)
    stats["noterefs"] = sum(int(data["noterefs"]) for data in all_chapter_data)

    pagebreak_locations: dict[str, str] = {}
    for data in all_chapter_data:
        for page_id, path in data["pagebreaks"]:
            stats["pagebreaks"] += 1
            previous = pagebreak_locations.get(page_id)
            if previous is not None:
                audit.error(
                    "duplicate-pagebreak-id",
                    path,
                    f"source page id {page_id!r} duplicates {previous}",
                )
            else:
                pagebreak_locations[page_id] = path

    stats["nav_items"] = audit_navigation(chapters, chapter_data, audit) if chapters else 0
    publication_text = normalized_phrase(" ".join(publication_text_parts))
    apply_expectations(
        book,
        book_path,
        assets_dir,
        chapters,
        publication_text,
        stats,
        expect_config,
        audit,
    )

    return {
        "schema_version": 1,
        "ok": not audit.errors,
        "book": str(book_path),
        "assets": str(assets_dir),
        "expect_config": None,
        "book_id": str(expect_config.get("book_id", "")) if expect_config else "",
        "stats": stats,
        "errors": audit.errors,
        "warnings": audit.warnings,
    }


def input_failure_report(
    book_path: Path,
    assets_dir: Path,
    expect_path: Path | None,
    message: str,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "ok": False,
        "book": str(book_path),
        "assets": str(assets_dir),
        "expect_config": str(expect_path) if expect_path else None,
        "book_id": "",
        "stats": empty_stats(),
        "errors": [{"code": "audit-input", "path": "$", "message": message}],
        "warnings": [],
    }


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    book_path = args.book.resolve()
    assets_dir = (args.assets or (book_path.parent / "assets")).resolve()
    expect_path = args.expect_config.resolve() if args.expect_config else None
    try:
        book = load_json_object(book_path, "book JSON")
        expect_config = (
            load_json_object(expect_path, "expectation config") if expect_path else None
        )
        report = audit_book(book, book_path, assets_dir, expect_config)
        report["expect_config"] = str(expect_path) if expect_path else None
    except (OSError, ValueError) as exc:
        report = input_failure_report(book_path, assets_dir, expect_path, str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
