#!/usr/bin/env python3
"""Build and certify a curated EPUB project.

The source extraction itself remains book-specific.  This command starts at
the stable project boundary (``work/book.json`` plus ``assets``), verifies the
recorded sources and editorial reports, packages a deterministic candidate,
and combines every release gate into one machine-readable acceptance report.

Use ``--mode candidate`` before manual reader testing.  After the candidate's
SHA-256 has been recorded in ``reports/visual-review.json``, rerun with
``--mode release`` to atomically promote the exact reviewed artifact to
``dist``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Iterable
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[1]
AUDIT_BOOK = ROOT / "scripts" / "audit_book.py"
PACKAGE_EPUB = ROOT / "scripts" / "package_epub.py"
LOCAL_EPUBCHECK_JAR = ROOT / ".tools" / "epubcheck" / "epubcheck.jar"

CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XHTML_NS = "http://www.w3.org/1999/xhtml"

ALLOWED_SOURCE_ROLES = {"text_authority", "collation", "asset_only", "excluded"}
ALLOWED_SOURCE_MODES = {"native-text", "scan-ocr", "verified-transcription", "hybrid"}
ZERO_WIDTH = {"\u200b", "\u200c", "\u200d", "\ufeff"}


class ReleaseError(ValueError):
    """Raised for invalid project input that prevents running the gates."""


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ReleaseError(f"{label} not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ReleaseError(f"invalid JSON in {label} {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReleaseError(f"{label} root must be an object: {path}")
    return value


def _resolve(book_dir: Path, value: Any, default: str) -> Path:
    raw = Path(str(value or default))
    return raw.resolve() if raw.is_absolute() else (book_dir / raw).resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_private_use(character: str) -> bool:
    value = ord(character)
    return (
        0xE000 <= value <= 0xF8FF
        or 0xF0000 <= value <= 0xFFFFD
        or 0x100000 <= value <= 0x10FFFD
    )


def _gate(status: str, message: str, **details: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"status": status, "message": message}
    result.update(details)
    return result


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )


def _run_json(command: list[str], cwd: Path) -> tuple[dict[str, Any] | None, str, int]:
    result = _run(command, cwd)
    try:
        payload = json.loads(result.stdout) if result.stdout.strip() else None
    except json.JSONDecodeError:
        payload = None
    diagnostic = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    return payload if isinstance(payload, dict) else None, diagnostic, result.returncode


def _source_gate(book_dir: Path, sources_config: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[str] = []
    records: list[dict[str, Any]] = []
    if sources_config.get("schema_version") != 1:
        errors.append("sources schema_version must be integer 1")
    source_mode = str(sources_config.get("source_mode", "")).strip()
    if source_mode not in ALLOWED_SOURCE_MODES:
        errors.append(f"source_mode must be one of {sorted(ALLOWED_SOURCE_MODES)}")
    if sources_config.get("status") != "pass":
        errors.append("source inventory status must be 'pass' before candidate packaging")
    raw_sources = sources_config.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        errors.append("sources must be a non-empty array")
        raw_sources = []

    authority_count = 0
    source_ids: set[str] = set()
    for index, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            errors.append(f"sources[{index}] must be an object")
            continue
        role = str(item.get("role", "")).strip()
        source_id = str(item.get("id", "")).strip()
        if not source_id:
            errors.append(f"sources[{index}].id is required")
        elif source_id in source_ids:
            errors.append(f"duplicate source id: {source_id!r}")
        else:
            source_ids.add(source_id)
        if role not in ALLOWED_SOURCE_ROLES:
            errors.append(
                f"sources[{index}].role must be one of {sorted(ALLOWED_SOURCE_ROLES)}"
            )
        if role == "text_authority":
            authority_count += 1
        path_value = str(item.get("path", "")).strip()
        expected_hash = str(item.get("sha256", "")).strip().lower()
        if not path_value:
            errors.append(f"sources[{index}].path is required")
            continue
        source_path = _resolve(book_dir, path_value, path_value)
        record = {
            "id": source_id,
            "path": path_value,
            "resolved_path": str(source_path),
            "role": role,
            "notes": str(item.get("notes", "")),
            "excluded_artifacts": item.get("excluded_artifacts", []),
        }
        if not source_path.is_file():
            record["status"] = "missing"
            errors.append(f"source does not exist: {path_value}")
        else:
            actual_hash = _sha256(source_path)
            record.update(
                {
                    "status": "ok" if expected_hash == actual_hash else "hash-mismatch",
                    "size_bytes": source_path.stat().st_size,
                    "sha256": actual_hash,
                }
            )
            if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                errors.append(f"sources[{index}].sha256 must be a recorded 64-digit SHA-256")
            elif expected_hash != actual_hash:
                errors.append(
                    f"source hash mismatch for {path_value}: expected {expected_hash}, got {actual_hash}"
                )
        if str(item.get("media_type", "")).strip() == "application/pdf":
            pages = item.get("physical_pages")
            if isinstance(pages, bool) or not isinstance(pages, int) or pages <= 0:
                errors.append(f"sources[{index}].physical_pages must be a positive integer for PDF")
        if not isinstance(item.get("excluded_artifacts", []), list):
            errors.append(f"sources[{index}].excluded_artifacts must be an array")
        records.append(record)

    if authority_count != 1:
        errors.append(f"exactly one text_authority is required; found {authority_count}")
    status = "fail" if errors else "pass"
    return _gate(
        status,
        "source inventory and hashes verified" if not errors else "source inventory failed",
        errors=errors,
        checked=len(records),
    ), records


def _book_model_gate(
    book_dir: Path,
    book_path: Path,
    assets_dir: Path,
    acceptance: dict[str, Any],
    acceptance_path: Path,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    if not AUDIT_BOOK.is_file():
        return _gate("fail", f"common book auditor is missing: {AUDIT_BOOK}"), None
    payload, diagnostic, code = _run_json(
        [
            sys.executable, "-B",
            str(AUDIT_BOOK),
            "--book",
            str(book_path),
            "--assets",
            str(assets_dir),
            "--expect-config",
            str(acceptance_path),
        ],
        book_dir,
    )
    if code or not payload or not payload.get("ok"):
        return _gate(
            "fail",
            "normalized book model audit failed",
            report=payload,
            diagnostic=diagnostic[-8000:],
        ), payload

    errors: list[str] = []
    expected = acceptance.get("expected", {})
    if not isinstance(expected, dict):
        expected = {}
        errors.append("acceptance.expected must be an object")
    expected_counts = expected.get("counts", {})
    stats = payload.get("stats", {})
    if isinstance(expected_counts, dict):
        for key, wanted in expected_counts.items():
            if wanted is None:
                continue
            actual = stats.get(key) if isinstance(stats, dict) else None
            if actual != wanted:
                errors.append(f"expected {key}={wanted}, audited {actual}")
    else:
        errors.append("acceptance.expected.counts must be an object")

    try:
        book = _load_json(book_path, "book model")
    except ReleaseError as exc:
        errors.append(str(exc))
        book = {}
    metadata = book.get("metadata", {}) if isinstance(book, dict) else {}
    if not isinstance(metadata, dict) or not str(metadata.get("modified", "")).strip():
        errors.append(
            "book.metadata.modified is required so candidate and release builds are reproducible"
        )
    expected_ids = expected.get("chapter_ids")
    if expected_ids is not None:
        actual_ids = [
            str(chapter.get("id", ""))
            for chapter in book.get("chapters", [])
            if isinstance(chapter, dict)
        ]
        if actual_ids != expected_ids:
            errors.append("chapter_ids differ from the accepted ordered list")

    return _gate(
        "fail" if errors else "pass",
        "normalized book model verified" if not errors else "book model expectations failed",
        errors=errors,
        stats=stats,
        warnings=payload.get("warnings", []),
    ), payload


def _builtin_audit_gate(book_dir: Path, epub: Path | None = None) -> dict[str, Any]:
    command = [sys.executable, "-B", str(ROOT / "scripts/intoepub"), "audit", "--project", str(book_dir)]
    if epub is not None:
        command.extend(["--epub", str(epub)])
    result, diagnostic, code = _run_json(command, book_dir)
    return _gate(
        "pass" if code == 0 and result and result.get("ok") else "fail",
        "source-to-artifact fidelity audit", result=result,
        exit_code=code, output=diagnostic[-8000:],
    )


def _refresh_external_report(
    book_dir: Path,
    spec: Any,
    label: str,
) -> dict[str, Any] | None:
    """Run an optional book-local report generator before reading its result."""

    if isinstance(spec, dict) and "builtin" in spec:
        if spec["builtin"] != "intoepub":
            return _gate("fail", f"Unknown built-in audit for {label}")
        return _builtin_audit_gate(book_dir)
    if not isinstance(spec, dict) or not str(spec.get("script", "")).strip():
        return None
    script_value = str(spec["script"]).strip()
    script_path = _resolve(book_dir, script_value, script_value)
    if not script_path.is_relative_to(book_dir.resolve()):
        return _gate("fail", f"{label} script must stay inside the book project")
    if not script_path.is_file():
        return _gate("fail", f"{label} script is missing: {script_value}")
    result = _run([sys.executable, str(script_path)], book_dir)
    output = "\n".join(
        part.strip() for part in (result.stdout, result.stderr) if part.strip()
    )
    return _gate(
        "pass" if result.returncode == 0 else "fail",
        f"{label} regenerated" if result.returncode == 0 else f"{label} regeneration failed",
        command=[sys.executable, str(script_path)],
        exit_code=result.returncode,
        output=output[-8000:],
    )


def _external_report_gate(
    book_dir: Path,
    spec: Any,
    label: str,
    artifact_hash: str | None = None,
) -> dict[str, Any]:
    if not isinstance(spec, dict):
        return _gate("skipped", f"{label} is not configured")
    required = bool(spec.get("required", False))
    report_value = str(spec.get("report", "")).strip()
    if not report_value:
        return _gate(
            "incomplete" if required else "skipped",
            f"{label} report path is not configured",
        )
    report_path = _resolve(book_dir, report_value, report_value)
    if not report_path.is_file():
        return _gate(
            "incomplete" if required else "skipped",
            f"{label} report is missing: {report_value}",
        )
    try:
        report = _load_json(report_path, label)
    except ReleaseError as exc:
        return _gate("fail", str(exc))
    report_status = str(report.get("status", "")).lower()
    passed = report.get("ok") is True or report_status == "pass"
    if not passed:
        pending = report_status in {"pending", "incomplete", "needs-review", "needs_review"}
        return _gate(
            "incomplete" if required and pending else ("fail" if required else "warn"),
            f"{label} has not passed",
            report=str(report_path),
            result=report,
        )
    if artifact_hash is not None:
        reviewed_hash = str(report.get("artifact_sha256", "")).lower()
        if reviewed_hash != artifact_hash.lower():
            return _gate(
                "incomplete" if required else "warn",
                f"{label} does not certify this exact candidate SHA-256",
                report=str(report_path),
                reviewed_sha256=reviewed_hash,
                candidate_sha256=artifact_hash,
            )
    return _gate("pass", f"{label} passed", report=str(report_path), result=report)


def _visual_review_gate(
    book_dir: Path,
    spec: Any,
    artifact_hash: str,
    book_id: str,
    reviewed_candidate: Path,
) -> dict[str, Any]:
    gate = _external_report_gate(
        book_dir, spec, "manual visual review", artifact_hash
    )
    if gate.get("status") != "pass":
        return gate
    report = gate.get("result", {})
    errors: list[str] = []
    if not reviewed_candidate.is_file():
        errors.append(f"reviewed candidate is missing: {reviewed_candidate}")
    elif _sha256(reviewed_candidate) != artifact_hash:
        errors.append(
            "the preserved reviewed candidate differs from the deterministic verification build"
        )
    if report.get("schema_version") != 1:
        errors.append("visual review schema_version must be integer 1")
    if str(report.get("book_id", "")).strip() != book_id:
        errors.append("visual review book_id does not match the release project")
    accepted = {"pass", "not-applicable", "not_applicable", "n/a"}

    viewport_matrix = report.get("viewport_matrix")
    if not isinstance(viewport_matrix, list) or not viewport_matrix:
        errors.append("visual review needs a non-empty viewport_matrix")
    else:
        for index, item in enumerate(viewport_matrix):
            status = str(item.get("status", "")).lower() if isinstance(item, dict) else ""
            if status not in accepted:
                errors.append(f"viewport_matrix[{index}] has not passed")

    coverage = report.get("coverage")
    if not isinstance(coverage, dict) or not coverage:
        errors.append("visual review needs a non-empty coverage checklist")
    else:
        for name, status in coverage.items():
            if str(status).lower() not in accepted:
                errors.append(f"visual coverage item {name!r} has not passed")

    reader_tests = report.get("reader_tests")
    if isinstance(spec, dict) and spec.get("require_evidence"):
        if not report.get("reviewer") or not report.get("reviewed_at"):
            errors.append("visual review needs a reviewer and reviewed_at")
        required_reader = spec.get("target_reader")
        matches = [item for item in (reader_tests or []) if isinstance(item, dict) and item.get("reader") == required_reader] if isinstance(reader_tests, list) else []
        if not matches:
            errors.append(f"visual review needs the configured target reader: {required_reader}")
        for item in matches:
            if not item.get("platform") or not item.get("evidence"):
                errors.append("target reader test needs platform and recorded evidence")
            for name in ("import", "navigation", "font_and_theme", "search_copy"):
                if item.get(name) != "pass":
                    errors.append(f"target reader test {name} must pass")
        required_matrix = {(w, size, theme) for w in (320, 430) for size in (80, 100, 160) for theme in ("light", "dark")}
        observed = {(item.get("width_css_px"), item.get("font_scale_percent"), item.get("theme")) for item in (viewport_matrix or []) if isinstance(item, dict) and item.get("status") == "pass"} if isinstance(viewport_matrix, list) else set()
        if not required_matrix <= observed:
            errors.append("visual review needs the 320/430 px, 80/100/160 percent, light/dark matrix")
    if not isinstance(reader_tests, list) or not reader_tests:
        errors.append("visual review needs at least one reader test")
    else:
        ignored = {"reader", "platform", "evidence", "notes"}
        for index, item in enumerate(reader_tests):
            if not isinstance(item, dict):
                errors.append(f"reader_tests[{index}] must be an object")
                continue
            for name, status in item.items():
                if name in ignored:
                    continue
                if str(status).lower() not in accepted:
                    errors.append(f"reader_tests[{index}].{name} has not passed")

    issues = report.get("issues", [])
    if not isinstance(issues, list):
        errors.append("visual review issues must be an array")
    else:
        for index, issue in enumerate(issues):
            if not isinstance(issue, dict) or str(issue.get("status", "")).lower() not in {
                "resolved",
                "closed",
                "pass",
            }:
                errors.append(f"visual review issue {index} is unresolved")

    if errors:
        return _gate(
            "incomplete",
            "manual visual review checklist is incomplete",
            report=gate.get("report"),
            errors=errors,
            result=report,
        )
    return gate


def _release_policy_gate(
    mode: str,
    acceptance: dict[str, Any],
    sources: dict[str, Any],
    visual_gate: dict[str, Any],
) -> dict[str, Any]:
    level = str(acceptance.get("release_level", "")).strip().lower()
    allowed = {"draft", "reading", "precision", "gold"}
    errors: list[str] = []
    if level not in allowed:
        errors.append(f"release_level must be one of {sorted(allowed)}")
    if mode == "release" and level == "draft":
        errors.append("draft candidates cannot be promoted to dist")

    review = visual_gate.get("result", {}) if isinstance(visual_gate, dict) else {}
    source_mode = str(sources.get("source_mode", "")).strip()
    if mode == "release" and level in {"precision", "gold"} and (source_mode == "scan-ocr" or sources.get("has_ocr")):
        proofread = review.get("full_source_proofread", {}) if isinstance(review, dict) else {}
        if not isinstance(proofread, dict) or proofread.get("completed") is not True:
            errors.append("precision/gold OCR releases require a completed full-source proofread")
    if mode == "release" and level == "gold":
        second_pass = review.get("high_risk_second_pass", {}) if isinstance(review, dict) else {}
        if not isinstance(second_pass, dict) or second_pass.get("completed") is not True:
            errors.append("gold releases require a completed independent high-risk second pass")

    return _gate(
        "incomplete" if errors else "pass",
        "release level policy satisfied" if not errors else "release level policy is incomplete",
        release_level=level,
        source_mode=source_mode,
        errors=errors,
    )


def _package_gate(
    book_dir: Path,
    book_path: Path,
    assets_dir: Path,
    candidate: Path,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    candidate.parent.mkdir(parents=True, exist_ok=True)
    build_report, build_diagnostic, build_code = _run_json(
        [
            sys.executable, "-B",
            str(PACKAGE_EPUB),
            "--book",
            str(book_path),
            "--assets",
            str(assets_dir),
            "--output",
            str(candidate),
        ],
        book_dir,
    )
    if build_code or not build_report:
        return _gate(
            "fail",
            "EPUB packaging failed",
            diagnostic=build_diagnostic[-8000:],
        ), None
    validation, diagnostic, code = _run_json(
        [sys.executable, "-B", str(PACKAGE_EPUB), "--validate", str(candidate)],
        book_dir,
    )
    if code or not validation:
        return _gate(
            "fail",
            "EPUB internal validation failed",
            build=build_report,
            diagnostic=diagnostic[-8000:],
        ), validation
    try:
        with zipfile.ZipFile(candidate) as archive:
            corrupt_entry = archive.testzip()
    except (OSError, zipfile.BadZipFile) as exc:
        return _gate("fail", f"EPUB ZIP integrity check failed: {exc}"), validation
    if corrupt_entry is not None:
        return _gate(
            "fail",
            f"EPUB ZIP CRC check failed for {corrupt_entry}",
            report=validation,
        ), validation
    return _gate(
        "pass",
        "EPUB packaged; ZIP CRC and internal references verified",
        report=validation,
        zip_crc="pass",
    ), validation


def _runtime_gate() -> dict[str, Any]:
    # Regression tests certify the distribution in CI/build_dist.py. Installed
    # readers must not require the source checkout or write to the tool bundle.
    errors = []
    for path in (AUDIT_BOOK, PACKAGE_EPUB):
        try:
            compile(path.read_bytes(), str(path), 'exec')
        except (OSError, SyntaxError) as exc:
            errors.append(str(exc))
    return _gate('fail' if errors else 'pass', 'runtime entry points checked', errors=errors)


def _epubcheck_gate(book_dir: Path, candidate: Path, jar: Path | None) -> dict[str, Any]:
    if jar is None:
        executable = shutil.which("epubcheck")
        if not executable:
            return _gate("incomplete", "EPUBCheck is required but no command or JAR was supplied")
        command = [executable, str(candidate)]
    else:
        if not jar.is_file():
            return _gate("incomplete", f"EPUBCheck JAR not found: {jar}")
        java = shutil.which("java")
        if not java:
            return _gate("incomplete", "Java is required to run EPUBCheck")
        command = [java, "-jar", str(jar), str(candidate)]
    result = _run(command, book_dir)
    output = "\n".join(
        part.strip() for part in (result.stdout, result.stderr) if part.strip()
    )
    return _gate(
        "pass" if result.returncode == 0 else "fail",
        "EPUBCheck passed with no errors or warnings"
        if result.returncode == 0
        else "EPUBCheck failed",
        command=command,
        exit_code=result.returncode,
        output=output[-12000:],
    )


def _resolve_epubcheck_jar(value: Path | None) -> Path | None:
    """Prefer explicit settings, then the local install and user cache."""
    if value is not None:
        return value.resolve()
    configured = os.environ.get('EPUBCHECK_JAR')
    if configured:
        return Path(configured).expanduser().resolve()
    cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache')))
    for path in (LOCAL_EPUBCHECK_JAR, cache / 'intoepub/epubcheck/epubcheck.jar'):
        if path.is_file():
            return path
    return None


def _parse_epub(candidate: Path) -> tuple[dict[str, Any], str, list[dict[str, str]], str]:
    with zipfile.ZipFile(candidate) as archive:
        container = ET.fromstring(archive.read("META-INF/container.xml"))
        rootfile = container.find(f".//{{{CONTAINER_NS}}}rootfile")
        if rootfile is None:
            raise ReleaseError("EPUB container has no rootfile")
        package_path = rootfile.attrib.get("full-path", "")
        package = ET.fromstring(archive.read(package_path))
        metadata_node = package.find(f"{{{OPF_NS}}}metadata")
        if metadata_node is None:
            raise ReleaseError("EPUB package has no metadata")
        meta_properties: dict[str, list[str]] = {}
        for element in metadata_node.findall(f"{{{OPF_NS}}}meta"):
            property_name = element.attrib.get("property", "").strip()
            if property_name:
                meta_properties.setdefault(property_name, []).append(
                    "".join(element.itertext()).strip()
                )
        metadata = {
            "title": "".join(metadata_node.findtext(f"{{{DC_NS}}}title", default="")).strip(),
            "creators": [
                "".join(element.itertext()).strip()
                for element in metadata_node.findall(f"{{{DC_NS}}}creator")
            ],
            "language": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}language", default="")
            ).strip(),
            "identifier": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}identifier", default="")
            ).strip(),
            "publisher": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}publisher", default="")
            ).strip(),
            "date": "".join(metadata_node.findtext(f"{{{DC_NS}}}date", default="")).strip(),
            "source": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}source", default="")
            ).strip(),
            "rights": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}rights", default="")
            ).strip(),
            "description": "".join(
                metadata_node.findtext(f"{{{DC_NS}}}description", default="")
            ).strip(),
            "meta_properties": meta_properties,
        }

        text_parts: list[str] = []
        image_issues: list[dict[str, str]] = []
        css_parts: list[str] = []
        for name in archive.namelist():
            if name.endswith((".xhtml", ".html", ".htm", ".opf", ".ncx")):
                raw = archive.read(name)
                try:
                    root = ET.fromstring(raw)
                except ET.ParseError as exc:
                    raise ReleaseError(f"cannot parse {name} during hygiene audit: {exc}") from exc
                text_parts.extend(root.itertext())
                for element in root.iter():
                    if element.tag != f"{{{XHTML_NS}}}img":
                        continue
                    alt = element.attrib.get("alt")
                    decorative = (
                        element.attrib.get("role") == "presentation"
                        or element.attrib.get("aria-hidden") == "true"
                    )
                    if alt is None or (not alt.strip() and not decorative):
                        image_issues.append(
                            {"document": name, "src": element.attrib.get("src", "")}
                        )
            elif name.endswith(".css"):
                css_parts.append(archive.read(name).decode("utf-8", errors="replace"))
        return metadata, "\n".join(text_parts), image_issues, "\n".join(css_parts)


def _hygiene_gate(candidate: Path, acceptance: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        metadata, text, image_issues, css = _parse_epub(candidate)
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, ReleaseError) as exc:
        return _gate("fail", f"cannot audit final EPUB hygiene: {exc}"), {}

    expected = acceptance.get("expected", {})
    if not isinstance(expected, dict):
        expected = {}
    forbidden = [str(value) for value in expected.get("forbidden_phrases", [])]
    allowed_forbidden = {
        str(value).casefold()
        for value in expected.get("allowed_forbidden_phrases", [])
        if str(value)
    }
    forbidden = list(
        dict.fromkeys(
            value
            for value in forbidden
            if value and value.casefold() not in allowed_forbidden
        )
    )
    folded_text = text.casefold()
    hits = [phrase for phrase in forbidden if phrase.casefold() in folded_text]
    missing_required = [
        str(phrase)
        for phrase in expected.get("required_phrases", [])
        if str(phrase).casefold() not in folded_text
    ]
    bad_characters = sorted(
        {
            character
            for character in text
            if character in {"\x00", "\ufffd"} or character in ZERO_WIDTH or _is_private_use(character)
        },
        key=ord,
    )

    css_warnings: list[str] = []
    for selector in ("html", "body", "p"):
        for match in re.finditer(rf"(?is)(?:^|[}}])\s*{selector}\s*{{([^}}]*)}}", css):
            declarations = match.group(1)
            if re.search(r"(?i)(?:^|;)\s*(?:background(?:-color)?|color)\s*:", declarations):
                css_warnings.append(f"{selector} fixes foreground/background color")
            if re.search(r"(?i)(?:^|;)\s*font-size\s*:\s*[0-9.]+px", declarations):
                css_warnings.append(f"{selector} fixes font size in px")

    errors: list[str] = []
    if hits:
        errors.append(f"forbidden watermark/promotional phrases found: {hits}")
    if missing_required:
        errors.append(f"required phrases missing: {missing_required}")
    if bad_characters:
        errors.append(
            "illegal/review-required Unicode found: "
            + ", ".join(f"U+{ord(character):04X}" for character in bad_characters)
        )
    if image_issues:
        errors.append(f"{len(image_issues)} non-decorative images have missing/empty alt text")
    stats = {
        "text_characters": len(text),
        "forbidden_phrases_checked": len(forbidden),
        "forbidden_hits": hits,
        "missing_required_phrases": missing_required,
        "image_alt_issues": image_issues,
        "css_warnings": sorted(set(css_warnings)),
    }
    return _gate(
        "fail" if errors else "pass",
        "final EPUB is free of configured pollution and invalid text"
        if not errors
        else "final EPUB hygiene audit failed",
        errors=errors,
        warnings=sorted(set(css_warnings)),
        stats=stats,
    ), metadata


def _metadata_gate(actual: dict[str, Any], acceptance: dict[str, Any]) -> dict[str, Any]:
    expected = acceptance.get("metadata")
    if not isinstance(expected, dict):
        return _gate("fail", "acceptance.metadata must be an object")
    errors: list[str] = []
    for key in ("title", "language"):
        wanted = str(expected.get(key, "")).strip()
        if not wanted:
            errors.append(f"expected metadata.{key} is required")
        elif actual.get(key) != wanted:
            errors.append(f"metadata {key!r}: expected {wanted!r}, got {actual.get(key)!r}")
    creators = expected.get("creators")
    if not isinstance(creators, list) or any(not isinstance(name, str) or not name.strip() for name in creators):
        errors.append("expected metadata.creators must list verified names or be [] for an unsigned source")
    else:
        wanted_creators = [name.strip() for name in creators]
        if actual.get("creators") != wanted_creators:
            errors.append(
                f"metadata creators: expected {wanted_creators!r}, got {actual.get('creators')!r}"
            )
    for key in ("identifier", "publisher", "date", "source", "rights", "description"):
        if key in expected and actual.get(key) != str(expected[key]).strip():
            errors.append(
                f"metadata {key!r}: expected {str(expected[key]).strip()!r}, got {actual.get(key)!r}"
            )
    meta_properties = actual.get("meta_properties", {})
    requirements = acceptance.get("requirements", {})
    if not isinstance(requirements, dict):
        requirements = {}
    if requirements.get("require_accessibility_metadata", False):
        required_properties = {
            "schema:accessMode",
            "schema:accessModeSufficient",
            "schema:accessibilityFeature",
            "schema:accessibilityHazard",
            "schema:accessibilitySummary",
        }
        missing = sorted(required_properties - set(meta_properties))
        if missing:
            errors.append(f"accessibility metadata properties missing: {missing}")
    if meta_properties.get("rendition:layout") != ["reflowable"]:
        errors.append("EPUB must declare rendition:layout as reflowable")
    return _gate(
        "fail" if errors else "pass",
        "final EPUB metadata matches the accepted edition"
        if not errors
        else "final EPUB metadata does not match acceptance config",
        errors=errors,
        actual=actual,
    )


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _promote(candidate: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    shutil.copyfile(candidate, temporary)
    os.replace(temporary, output)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book-dir", type=Path, required=True, help="book project directory")
    parser.add_argument(
        "--acceptance",
        type=Path,
        help="acceptance config (default: BOOK_DIR/config/acceptance.json)",
    )
    parser.add_argument(
        "--sources",
        type=Path,
        help="source inventory (default: BOOK_DIR/config/sources.json)",
    )
    parser.add_argument(
        "--epubcheck-jar",
        type=Path,
        help=(
            "EPUBCheck JAR; otherwise use EPUBCHECK_JAR, local/user cache "
            "or an epubcheck executable on PATH"
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("candidate", "release"),
        default="candidate",
        help="candidate builds for review; release additionally requires matching visual sign-off",
    )
    parser.add_argument("--report", type=Path, help="acceptance report output override")
    return parser


def release(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    book_dir = args.book_dir.resolve()
    acceptance_path = (
        args.acceptance.resolve()
        if args.acceptance
        else book_dir / "config" / "acceptance.json"
    )
    sources_path = (
        args.sources.resolve() if args.sources else book_dir / "config" / "sources.json"
    )
    acceptance = _load_json(acceptance_path, "acceptance config")
    sources_config = _load_json(sources_path, "source inventory")
    if acceptance.get("schema_version") != 1:
        raise ReleaseError("acceptance schema_version must be integer 1")
    book_id = str(acceptance.get("book_id", "")).strip()
    if not book_id or book_id != str(sources_config.get("book_id", "")).strip():
        raise ReleaseError("acceptance and source inventory must use the same non-empty book_id")

    book_path = _resolve(book_dir, acceptance.get("book"), "work/book.json")
    assets_dir = _resolve(book_dir, acceptance.get("assets"), "assets")
    output = _resolve(book_dir, acceptance.get("output"), f"dist/{book_id}.epub")
    candidate = _resolve(
        book_dir,
        acceptance.get("candidate"),
        f"work/{book_id}-release-candidate.epub",
    )
    build_candidate = (
        candidate
        if args.mode == "candidate"
        else candidate.with_name(f"{candidate.stem}-verification{candidate.suffix}")
    )
    report_path = (
        args.report.resolve()
        if args.report
        else _resolve(book_dir, acceptance.get("report"), "reports/acceptance.json")
    )
    if candidate == output or build_candidate == output:
        raise ReleaseError("candidate and final output paths must be different")

    gates: dict[str, dict[str, Any]] = {}
    gates["source_hashes"], source_records = _source_gate(book_dir, sources_config)
    gates["book_model"], common_book_report = _book_model_gate(
        book_dir, book_path, assets_dir, acceptance, acceptance_path
    )
    content_spec = acceptance.get("content_audit")
    content_refresh = _refresh_external_report(
        book_dir, content_spec, "content fidelity audit"
    )
    if content_refresh is not None and content_refresh["status"] != "pass":
        gates["content_fidelity"] = content_refresh
    else:
        gates["content_fidelity"] = _external_report_gate(
            book_dir, content_spec, "content fidelity audit"
        )
        if content_refresh is not None:
            gates["content_fidelity"]["refresh"] = content_refresh
    gates["runtime"] = _runtime_gate()

    prepackage_blocked = any(
        gate["status"] in {"fail", "incomplete"}
        for gate in (
            gates["source_hashes"],
            gates["book_model"],
            gates["content_fidelity"],
            gates["runtime"],
        )
    )
    package_report: dict[str, Any] | None = None
    artifact: dict[str, Any] = {}
    final_metadata: dict[str, Any] = {}
    if prepackage_blocked:
        gates["package"] = _gate("blocked", "pre-package quality gates did not pass")
        gates["epubcheck"] = _gate("blocked", "no candidate was packaged")
        gates["hygiene"] = _gate("blocked", "no candidate was packaged")
        gates["metadata"] = _gate("blocked", "no candidate was packaged")
        gates["visual_review"] = _gate("blocked", "no candidate was packaged")
        gates["release_policy"] = _gate("blocked", "no candidate was packaged")
    else:
        gates["package"], package_report = _package_gate(
            book_dir, book_path, assets_dir, build_candidate
        )
        if gates["package"]["status"] == "pass":
            if isinstance(content_spec, dict) and content_spec.get("builtin") == "intoepub":
                gates["content_fidelity"] = _builtin_audit_gate(book_dir, build_candidate)
            artifact = {
                "candidate_path": str(build_candidate),
                "reviewed_candidate_path": str(candidate),
                "size_bytes": build_candidate.stat().st_size,
                "sha256": _sha256(build_candidate),
            }
            jar = _resolve_epubcheck_jar(args.epubcheck_jar)
            gates["epubcheck"] = _epubcheck_gate(book_dir, build_candidate, jar)
            gates["hygiene"], final_metadata = _hygiene_gate(build_candidate, acceptance)
            gates["metadata"] = _metadata_gate(final_metadata, acceptance)
            gates["visual_review"] = _visual_review_gate(
                book_dir,
                acceptance.get("visual_review"),
                artifact["sha256"],
                book_id,
                candidate,
            )
            gates["release_policy"] = _release_policy_gate(
                args.mode, acceptance, sources_config, gates["visual_review"]
            )
        else:
            gates["epubcheck"] = _gate("blocked", "candidate packaging failed")
            gates["hygiene"] = _gate("blocked", "candidate packaging failed")
            gates["metadata"] = _gate("blocked", "candidate packaging failed")
            gates["visual_review"] = _gate("blocked", "candidate packaging failed")
            gates["release_policy"] = _gate("blocked", "candidate packaging failed")

    automated_names = (
        "source_hashes",
        "book_model",
        "content_fidelity",
        "runtime",
        "package",
        "epubcheck",
        "hygiene",
        "metadata",
        "release_policy",
    )
    optional_content = bool(
        isinstance(acceptance.get("content_audit"), dict)
        and not acceptance["content_audit"].get("required", False)
    )
    automated_pass = all(
        gates[name]["status"] == "pass"
        or (name == "content_fidelity" and optional_content and gates[name]["status"] == "skipped")
        for name in automated_names
    )
    visual_spec = acceptance.get("visual_review")
    visual_required = not isinstance(visual_spec, dict) or bool(
        visual_spec.get("required", True)
    )
    visual_pass = gates["visual_review"]["status"] == "pass" or (
        not visual_required and gates["visual_review"]["status"] == "skipped"
    )

    if args.mode == "candidate":
        status = "candidate" if automated_pass else "fail"
        exit_code = 0 if automated_pass else 2
    else:
        if automated_pass and visual_pass:
            _promote(build_candidate, output)
            artifact["path"] = str(output)
            artifact["sha256"] = _sha256(output)
            artifact["size_bytes"] = output.stat().st_size
            status = "pass"
            exit_code = 0
        elif automated_pass:
            status = "incomplete"
            exit_code = 2
        else:
            status = "fail"
            exit_code = 2

    report = {
        "schema_version": 1,
        "status": status,
        "mode": args.mode,
        "book_id": book_id,
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "project": {
            "book_dir": str(book_dir),
            "acceptance": str(acceptance_path),
            "sources": str(sources_path),
            "book": str(book_path),
            "assets": str(assets_dir),
            "output": str(output),
            "candidate": str(candidate),
            "verification_candidate": str(build_candidate),
        },
        "sources": source_records,
        "artifact": artifact,
        "gates": gates,
        "stats": (common_book_report or {}).get("stats", {}),
        "package_stats": package_report or {},
        "tool_versions": {
            "python": sys.version.split()[0],
            "package_epub": str(PACKAGE_EPUB),
        },
    }
    _atomic_json(report_path, report)
    return report, exit_code


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report, exit_code = release(args)
    except (OSError, ReleaseError, ValueError, zipfile.BadZipFile) as exc:
        report = {
            "schema_version": 1,
            "status": "fail",
            "errors": [str(exc)],
        }
        exit_code = 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
