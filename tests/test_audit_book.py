#!/usr/bin/env python3
from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_book.py"
FIXTURE = ROOT / "tests" / "fixtures" / "book.json"
FIXTURE_ASSETS = FIXTURE.parent / "assets"


class AuditBookTests(unittest.TestCase):
    def prepare(self, directory: str) -> tuple[Path, Path, dict]:
        root = Path(directory)
        assets = root / "assets"
        shutil.copytree(FIXTURE_ASSETS, assets)
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        book = root / "book.json"
        self.write_json(book, payload)
        return book, assets, payload

    @staticmethod
    def write_json(path: Path, value: object) -> None:
        path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def run_audit(
        self,
        book: Path,
        assets: Path,
        expect: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict]:
        command = [
            sys.executable,
            str(SCRIPT),
            "--book",
            str(book),
            "--assets",
            str(assets),
        ]
        if expect is not None:
            command.extend(["--expect-config", str(expect)])
        result = subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result, json.loads(result.stdout)

    @staticmethod
    def error_codes(report: dict) -> set[str]:
        return {error["code"] for error in report["errors"]}

    def test_valid_fixture_has_stable_report_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, _payload = self.prepare(directory)
            result, report = self.run_audit(book, assets)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(report["ok"])
        self.assertEqual(
            list(report),
            [
                "schema_version",
                "ok",
                "book",
                "assets",
                "expect_config",
                "book_id",
                "stats",
                "errors",
                "warnings",
            ],
        )
        self.assertEqual(report["schema_version"], 1)
        self.assertIsNone(report["expect_config"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(
            report["stats"],
            {
                "chapter_documents": 2,
                "bodymatter_documents": 1,
                "nav_items": 1,
                "pagebreaks": 3,
                "footnotes": 1,
                "noterefs": 1,
                "images": 1,
                "cover_images": 1,
                "headings": 2,
                "paragraphs": 2,
                "required_phrases_checked": 0,
                "forbidden_phrases_checked": 0,
                "forbidden_phrase_hits": 0,
            },
        )

    def test_expect_config_checks_identity_order_counts_and_phrases(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, _payload = self.prepare(directory)
            expect = Path(directory) / "acceptance.json"
            config = {
                "schema_version": 1,
                "book_id": "fixture-book",
                "metadata": {
                    "title": "EPUB 打包测试样书",
                    "creators": ["测试作者"],
                    "language": "zh-CN",
                },
                "expected": {
                    "chapter_ids": ["frontmatter", "chapter-one"],
                    "counts": {
                        "chapter_documents": 2,
                        "bodymatter_documents": 1,
                        "pagebreaks": 3,
                        "footnotes": 1,
                        "noterefs": 1,
                    },
                    "required_phrases": ["正文含一个脚注"],
                    "forbidden_phrases": ["example-watermark.invalid"],
                },
            }
            self.write_json(expect, config)
            result, report = self.run_audit(book, assets, expect)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(report["ok"])
            self.assertEqual(report["book_id"], "fixture-book")
            self.assertEqual(report["expect_config"], str(expect.resolve()))
            self.assertEqual(report["stats"]["required_phrases_checked"], 1)
            self.assertEqual(report["stats"]["forbidden_phrases_checked"], 1)

            config["metadata"]["title"] = "错误书名"
            config["expected"]["counts"]["pagebreaks"] = 4
            config["expected"]["forbidden_phrases"] = ["测试样书"]
            self.write_json(expect, config)
            failed, failed_report = self.run_audit(book, assets, expect)

        self.assertEqual(failed.returncode, 2)
        self.assertFalse(failed_report["ok"])
        self.assertTrue(
            {"metadata-mismatch", "count-mismatch", "forbidden-phrase"}.issubset(
                self.error_codes(failed_report)
            )
        )
        self.assertGreater(failed_report["stats"]["forbidden_phrase_hits"], 0)

    def test_expect_config_can_require_a_real_png_or_jpeg_cover(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, payload = self.prepare(directory)
            expect = Path(directory) / "acceptance.json"
            self.write_json(
                expect,
                {
                    "schema_version": 1,
                    "requirements": {"require_raster_cover": True},
                },
            )

            svg_result, svg_report = self.run_audit(book, assets, expect)
            self.assertEqual(svg_result.returncode, 2)
            self.assertIn("cover-format", self.error_codes(svg_report))

            png_path = assets / "cover.png"
            png_path.write_bytes(
                base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
                    "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
                )
            )
            payload["cover"]["src"] = "assets/cover.png"
            self.write_json(book, payload)
            png_result, png_report = self.run_audit(book, assets, expect)
            self.assertEqual(png_result.returncode, 0, png_result.stderr)
            self.assertTrue(png_report["ok"])

            png_path.write_bytes((assets / "cover.svg").read_bytes())
            fake_result, fake_report = self.run_audit(book, assets, expect)

        self.assertEqual(fake_result.returncode, 2)
        self.assertIn("cover-signature", self.error_codes(fake_report))

    def test_unsigned_book_must_not_hide_an_existing_byline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, payload = self.prepare(directory)
            payload["metadata"]["creators"] = []
            self.write_json(book, payload)
            result, report = self.run_audit(book, assets)
            self.assertEqual(result.returncode, 2)
            self.assertIn("conflicting-creator", self.error_codes(report))

    def test_metadata_unicode_assets_and_alt_text_are_audited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, payload = self.prepare(directory)
            payload["metadata"]["creator"] = ""
            payload["metadata"]["language"] = ""
            payload["chapters"][0]["blocks"][1]["text"] += "\ufffd"
            image = payload["chapters"][1]["blocks"][4]
            image["alt"] = ""
            image["src"] = "missing-diagram.svg"
            self.write_json(book, payload)
            result, report = self.run_audit(book, assets)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(
            {
                "missing-creator",
                "missing-language",
                "invalid-unicode",
                "missing-image",
                "missing-alt",
            }.issubset(self.error_codes(report))
        )

    def test_duplicate_ids_broken_navigation_and_duplicate_pages_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, payload = self.prepare(directory)
            chapter = payload["chapters"][1]
            chapter["blocks"][2]["id"] = "chapter-one-title"
            chapter["nav_children"][0]["id"] = "missing-section"
            paragraph = chapter["blocks"][3]
            paragraph["html"] = paragraph["html"].replace('id="page-2"', 'id="page-i"')
            self.write_json(book, payload)
            result, report = self.run_audit(book, assets)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(
            {"duplicate-id", "broken-nav-anchor", "duplicate-pagebreak-id"}.issubset(
                self.error_codes(report)
            )
        )
        self.assertEqual(report["stats"]["pagebreaks"], 3)

    def test_footnote_reference_and_backlink_must_form_a_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book, assets, payload = self.prepare(directory)
            chapter = payload["chapters"][1]
            paragraph = chapter["blocks"][3]
            paragraph["html"] = paragraph["html"].replace('href="#fn-1"', 'href="#fn-missing"')
            note = chapter["blocks"][5]["notes"][0]
            note["ref_ids"] = ["fnref-elsewhere"]
            self.write_json(book, payload)
            result, report = self.run_audit(book, assets)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(
            {"broken-noteref", "broken-footnote-backlink"}.issubset(
                self.error_codes(report)
            )
        )
        self.assertEqual(report["stats"]["footnotes"], 1)
        self.assertEqual(report["stats"]["noterefs"], 1)

    def test_invalid_input_still_emits_the_stable_report_shape(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            assets = Path(directory) / "assets"
            result, report = self.run_audit(missing, assets)

        self.assertEqual(result.returncode, 2)
        self.assertFalse(report["ok"])
        self.assertEqual(report["errors"][0]["code"], "audit-input")
        self.assertEqual(report["stats"], {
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
        })


if __name__ == "__main__":
    unittest.main()
