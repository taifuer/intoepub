#!/usr/bin/env python3
"""Book-specific source extraction stub.

Implement ``build_book`` for one title.  This command writes only the stable
``work/book.json`` boundary; the shared ``scripts/release_book.py`` owns EPUB
packaging and promotion to ``dist``.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable


BOOK_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SOURCES = BOOK_DIR / "config" / "sources.json"
DEFAULT_CORRECTIONS = BOOK_DIR / "config" / "corrections.json"
DEFAULT_OUTPUT = BOOK_DIR / "work" / "book.json"


def load_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ValueError(f"{label} not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {label} JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} root must be an object")
    return value


def write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def build_book(
    sources: dict[str, Any], corrections: dict[str, Any]
) -> dict[str, Any]:
    """Return a complete schema-version-1 book object.

    Replace this function with the title-specific extraction and editorial
    pipeline.  It must preserve source IDs/evidence, apply only accepted
    corrections with exact assertions, and prove source-to-transcript
    completeness before returning.
    """

    del sources, corrections
    raise NotImplementedError("implement build_book() for this title")


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--corrections", type=Path, default=DEFAULT_CORRECTIONS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--from-book-json",
        action="store_true",
        help="only verify that an already generated work/book.json is readable",
    )
    return parser.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    output = args.output.resolve()
    if args.from_book_json:
        book = load_object(output, "book model")
    else:
        book = build_book(
            load_object(args.sources.resolve(), "sources manifest"),
            load_object(args.corrections.resolve(), "corrections ledger"),
        )
        if not isinstance(book, dict):
            raise ValueError("build_book() must return a JSON object")
        write_json_atomic(output, book)
    metadata = book.get("metadata")
    chapters = book.get("chapters")
    if not isinstance(metadata, dict) or not str(metadata.get("title", "")).strip():
        raise ValueError("book.metadata.title is required")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("book.chapters must be a non-empty array")
    print(json.dumps({"book": str(output), "chapters": len(chapters)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, NotImplementedError) as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        raise SystemExit(2)
