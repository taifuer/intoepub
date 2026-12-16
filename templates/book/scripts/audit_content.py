#!/usr/bin/env python3
"""Book-specific source-to-transcript fidelity audit stub.

The shared auditor checks the normalized model and the release command checks
the final EPUB.  This file must prove the facts unique to one title: native
text conservation, OCR review closure, fixed transcription diffs, table/page
inventories, edition supplements, and any title-specific numbering policy.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable


BOOK_DIR = Path(__file__).resolve().parents[1]
DEFAULT_BOOK = BOOK_DIR / "work" / "book.json"
DEFAULT_SOURCES = BOOK_DIR / "config" / "sources.json"
DEFAULT_ACCEPTANCE = BOOK_DIR / "config" / "acceptance.json"
DEFAULT_CORRECTIONS = BOOK_DIR / "config" / "corrections.json"
DEFAULT_REPORT = BOOK_DIR / "reports" / "content-audit.json"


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


def audit_source_specific(
    book: dict[str, Any],
    sources: dict[str, Any],
    acceptance: dict[str, Any],
    corrections: dict[str, Any],
) -> dict[str, Any]:
    """Replace this body with executable, source-specific assertions.

    Return ``ok``, ``errors``, ``warnings``, ``stats``, and ``evidence``.  A
    precision audit should fail when any source unit is unaccounted for, any
    OCR/diff review remains unresolved, or any substantive change lacks an
    accepted correction record.
    """

    del book, sources, acceptance, corrections
    return {
        "ok": False,
        "errors": [
            {
                "code": "not-implemented",
                "message": "implement source-specific fidelity assertions for this title"
            }
        ],
        "warnings": [],
        "stats": {},
        "evidence": {}
    }


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", type=Path, default=DEFAULT_BOOK)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--acceptance", type=Path, default=DEFAULT_ACCEPTANCE)
    parser.add_argument("--corrections", type=Path, default=DEFAULT_CORRECTIONS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    return parser.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        sources = load_object(args.sources.resolve(), "sources manifest")
        acceptance = load_object(args.acceptance.resolve(), "acceptance config")
        corrections = load_object(args.corrections.resolve(), "corrections ledger")
        result = audit_source_specific(
            load_object(args.book.resolve(), "book model"),
            sources,
            acceptance,
            corrections,
        )
        if not isinstance(result, dict):
            raise ValueError("audit_source_specific() must return an object")
        unresolved = corrections.get("unresolved", [])
        if unresolved:
            result.setdefault("errors", []).append(
                {
                    "code": "unresolved-corrections",
                    "message": f"{len(unresolved)} correction/review items remain unresolved",
                }
            )
            result["ok"] = False
        book_ids = {
            str(value.get("book_id", "")).strip()
            for value in (sources, acceptance, corrections)
        }
        if len(book_ids) != 1 or "" in book_ids or "replace-me" in book_ids:
            result.setdefault("errors", []).append(
                {
                    "code": "book-id-mismatch",
                    "message": "sources, acceptance, and corrections need one matching real book_id",
                }
            )
            result["ok"] = False
        if sources.get("status") != "pass":
            result.setdefault("errors", []).append(
                {
                    "code": "sources-not-approved",
                    "message": "config/sources.json status must be pass",
                }
            )
            result["ok"] = False
        if corrections.get("status") != "pass":
            result.setdefault("errors", []).append(
                {
                    "code": "corrections-not-approved",
                    "message": "config/corrections.json status must be pass",
                }
            )
            result["ok"] = False
        result.setdefault("schema_version", 1)
        result.setdefault("errors", [])
        result.setdefault("warnings", [])
        result.setdefault("stats", {})
        result.setdefault("evidence", {})
        result["book_id"] = next(iter(book_ids), "")
        result["status"] = "pass" if result.get("ok") is True else "fail"
    except (OSError, ValueError) as exc:
        result = {
            "schema_version": 1,
            "ok": False,
            "status": "fail",
            "errors": [{"code": "audit-input", "message": str(exc)}],
            "warnings": [],
            "stats": {},
            "evidence": {},
        }
    write_json_atomic(args.report.resolve(), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") is True else 2


if __name__ == "__main__":
    raise SystemExit(main())
