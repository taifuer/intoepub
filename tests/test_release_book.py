#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures"

import sys

sys.path.insert(0, str(ROOT))
from scripts import release_book  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReleaseBookTests(unittest.TestCase):
    def test_epubcheck_lookup_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / 'tool/.tools/epubcheck/epubcheck.jar'
            current = root / 'cache/intoepub/epubcheck/epubcheck.jar'
            for path in (local, current):
                path.parent.mkdir(parents=True)
                path.touch()
            with mock.patch.object(release_book, 'LOCAL_EPUBCHECK_JAR', local), mock.patch.dict(
                release_book.os.environ, {'XDG_CACHE_HOME': str(root / 'cache')}, clear=True
            ):
                explicit = root / 'explicit/epubcheck.jar'
                configured = root / 'configured/epubcheck.jar'
                with mock.patch.dict(release_book.os.environ, {'EPUBCHECK_JAR': str(configured)}):
                    self.assertEqual(release_book._resolve_epubcheck_jar(explicit), explicit)
                    self.assertEqual(release_book._resolve_epubcheck_jar(None), configured)
                for path in (local, current):
                    self.assertEqual(release_book._resolve_epubcheck_jar(None), path)
                    path.unlink()
                self.assertIsNone(release_book._resolve_epubcheck_jar(None))

    def make_project(self, root: Path) -> Path:
        project = root / "book"
        for directory in ("source", "config", "assets", "work", "reports", "dist"):
            (project / directory).mkdir(parents=True, exist_ok=True)

        source = project / "source" / "input.txt"
        source.write_text("frozen source edition\n", encoding="utf-8")
        shutil.copyfile(FIXTURE / "book.json", project / "work" / "book.json")
        shutil.copyfile(FIXTURE / "assets" / "cover.svg", project / "assets" / "cover.svg")
        shutil.copyfile(FIXTURE / "assets" / "diagram.svg", project / "assets" / "diagram.svg")

        sources = {
            "schema_version": 1,
            "book_id": "release-fixture",
            "source_mode": "verified-transcription",
            "status": "pass",
            "sources": [
                {
                    "id": "primary",
                    "path": "source/input.txt",
                    "sha256": sha256(source),
                    "media_type": "text/plain",
                    "role": "text_authority",
                    "notes": "unit-test authority",
                    "excluded_artifacts": [],
                }
            ],
        }
        acceptance = {
            "schema_version": 1,
            "book_id": "release-fixture",
            "book": "work/book.json",
            "assets": "assets",
            "candidate": "work/candidate.epub",
            "output": "dist/release-fixture.epub",
            "report": "reports/acceptance.json",
            "release_level": "reading",
            "metadata": {
                "title": "EPUB 打包测试样书",
                "creators": ["测试作者"],
                "language": "zh-CN",
            },
            "expected": {
                "chapter_ids": ["frontmatter", "chapter-one"],
                "counts": {
                    "chapter_documents": 2,
                    "pagebreaks": 3,
                    "footnotes": 1,
                    "noterefs": 1,
                    "images": 1,
                },
                "required_phrases": ["正文含一个脚注"],
                "forbidden_phrases": ["example-watermark.invalid"],
            },
            "content_audit": {
                "report": "reports/content-audit.json",
                "required": True,
            },
            "visual_review": {
                "report": "reports/visual-review.json",
                "required": True,
            },
        }
        (project / "config" / "sources.json").write_text(
            json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (project / "config" / "acceptance.json").write_text(
            json.dumps(acceptance, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (project / "reports" / "content-audit.json").write_text(
            json.dumps({"ok": True, "errors": [], "warnings": []}), encoding="utf-8"
        )
        return project

    @staticmethod
    def args(project: Path, mode: str) -> argparse.Namespace:
        return argparse.Namespace(
            book_dir=project,
            acceptance=None,
            sources=None,
            epubcheck_jar=None,
            mode=mode,
            report=None,
        )

    def test_unsigned_sources_require_an_explicit_empty_list_and_an_exact_match(self):
        actual = {'title': 'Report', 'language': 'en', 'creators': [],
                  'meta_properties': {'rendition:layout': ['reflowable']}}
        expectation = {'title': 'Report', 'language': 'en', 'creators': []}

        def status(metadata, observed=actual):
            return release_book._metadata_gate(observed, {'metadata': metadata})['status']

        self.assertEqual(status(expectation), 'pass')
        self.assertEqual(status(expectation, dict(actual, creators=['Invented'])), 'fail')
        self.assertEqual(status({'title': 'Report', 'language': 'en'}), 'fail')
        for names in (['Author'], [''], ['   '], [None], None, 'Author'):
            with self.subTest(names=names):
                self.assertEqual(status(dict(expectation, creators=names)), 'fail')

    def test_candidate_then_exact_reviewed_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = self.make_project(Path(directory))
            epubcheck_pass = release_book._gate(
                "pass", "mock EPUBCheck passed", exit_code=0
            )
            with mock.patch.object(
                release_book, "_epubcheck_gate", return_value=epubcheck_pass
            ):
                candidate_report, code = release_book.release(
                    self.args(project, "candidate")
                )
            self.assertEqual(code, 0)
            self.assertEqual(candidate_report["status"], "candidate")
            self.assertEqual(
                candidate_report["gates"]["visual_review"]["status"], "incomplete"
            )
            candidate = project / "work" / "candidate.epub"
            self.assertTrue(candidate.is_file())
            candidate_hash = sha256(candidate)

            (project / "reports" / "visual-review.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "book_id": "release-fixture",
                        "status": "pass",
                        "artifact_sha256": candidate_hash,
                        "reviewer": "unit test",
                        "viewport_matrix": [
                            {"width_css_px": 320, "status": "pass"},
                            {"width_css_px": 430, "status": "pass"},
                        ],
                        "coverage": {
                            "navigation": "pass",
                            "images": "pass",
                        },
                        "reader_tests": [
                            {
                                "reader": "test reader",
                                "import": "pass",
                                "toc_navigation": "pass",
                            }
                        ],
                        "issues": [],
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(
                release_book, "_epubcheck_gate", return_value=epubcheck_pass
            ):
                release_report, code = release_book.release(self.args(project, "release"))
            self.assertEqual(code, 0)
            self.assertEqual(release_report["status"], "pass")
            output = project / "dist" / "release-fixture.epub"
            self.assertTrue(output.is_file())
            self.assertEqual(sha256(output), candidate_hash)

    def test_source_hash_mismatch_fails_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = self.make_project(Path(directory))
            sources = json.loads(
                (project / "config" / "sources.json").read_text(encoding="utf-8")
            )
            sources["sources"][0]["sha256"] = "0" * 64
            gate, _records = release_book._source_gate(project, sources)
            self.assertEqual(gate["status"], "fail")
            self.assertTrue(any("hash mismatch" in error for error in gate["errors"]))

    def test_final_hygiene_rejects_configured_watermark(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = self.make_project(Path(directory))
            output = project / "work" / "fixture.epub"
            result = release_book._run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "package_epub.py"),
                    "--book",
                    str(project / "work" / "book.json"),
                    "--assets",
                    str(project / "assets"),
                    "--output",
                    str(output),
                ],
                project,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            gate, _metadata = release_book._hygiene_gate(
                output,
                {
                    "expected": {
                        "forbidden_phrases": ["正文含一个脚注"],
                        "required_phrases": [],
                    }
                },
            )
            self.assertEqual(gate["status"], "fail")
            self.assertIn("正文含一个脚注", gate["stats"]["forbidden_hits"])

    def test_configured_content_audit_is_regenerated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = self.make_project(Path(directory))
            script = project / "scripts" / "audit_content.py"
            script.parent.mkdir(parents=True)
            script.write_text(
                "from pathlib import Path\n"
                "Path('reports/content-audit.json').write_text("
                "'{\\\"status\\\": \\\"pass\\\", \\\"fresh\\\": true}', encoding='utf-8')\n",
                encoding="utf-8",
            )
            refresh = release_book._refresh_external_report(
                project,
                {"script": "scripts/audit_content.py"},
                "content fidelity audit",
            )
            self.assertIsNotNone(refresh)
            self.assertEqual(refresh["status"], "pass")
            report = json.loads(
                (project / "reports" / "content-audit.json").read_text(encoding="utf-8")
            )
            self.assertTrue(report["fresh"])

    def test_precision_hybrid_ocr_requires_proofreading(self):
        gate = release_book._release_policy_gate(
            "release", {"release_level": "precision"},
            {"source_mode": "hybrid", "has_ocr": True},
            {"result": {"full_source_proofread": {"completed": False}}},
        )
        self.assertEqual(gate["status"], "incomplete")

    def test_precision_ocr_release_requires_full_source_proofread(self) -> None:
        visual = {
            "status": "pass",
            "result": {"full_source_proofread": {"completed": False}},
        }
        gate = release_book._release_policy_gate(
            "release",
            {"release_level": "precision"},
            {"source_mode": "scan-ocr"},
            visual,
        )
        self.assertEqual(gate["status"], "incomplete")
        visual["result"]["full_source_proofread"]["completed"] = True
        gate = release_book._release_policy_gate(
            "release",
            {"release_level": "precision"},
            {"source_mode": "scan-ocr"},
            visual,
        )
        self.assertEqual(gate["status"], "pass")


if __name__ == "__main__":
    unittest.main()
