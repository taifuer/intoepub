#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "package_epub.py"
FIXTURE = ROOT / "tests" / "fixtures" / "book.json"
EPUB_NS = "http://www.idpf.org/2007/ops"
XHTML_NS = "http://www.w3.org/1999/xhtml"


class PackageEpubTests(unittest.TestCase):
    def test_asset_directory_wins_over_working_previews(self) -> None:
        from scripts.audit_book import resolve_asset
        from scripts.package_epub import build_epub
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets, work = root / "assets", root / "work"
            assets.mkdir()
            work.mkdir()
            book = work / "book.json"
            for name in ("cover.png", "diagram.png"):
                Image.new("RGB", (20, 30), "blue").save(assets / name)
                Image.new("RGB", (2, 3), "red").save(work / name)
                self.assertEqual(resolve_asset(name, book, assets), (assets / name).resolve())
            Image.new("RGB", (3, 4), "green").save(work / "local.png")
            self.assertEqual(resolve_asset("local.png", book, assets), (work / "local.png").resolve())
            model = {
                "metadata": {"title": "Asset test", "language": "en", "creator": "Tester"},
                "chapters": [{"title": "One", "blocks": [
                    {"type": "image", "src": "diagram.png", "alt": "Main diagram"},
                    {"type": "image", "src": "local.png", "alt": "Local image"},
                ]}],
            }
            for explicit in (False, True):
                with self.subTest(explicit=explicit):
                    if explicit:
                        model["cover"] = {"src": "cover.png"}
                    book.write_text(json.dumps(model), encoding="utf-8")
                    output, _ = build_epub(book, assets, root / "test.epub")
                    with zipfile.ZipFile(output) as archive:
                        self.assertEqual(archive.read("EPUB/images/cover.png"), (assets / "cover.png").read_bytes())
                        self.assertEqual(archive.read("EPUB/images/image-001.png"), (assets / "diagram.png").read_bytes())
                        self.assertEqual(archive.read("EPUB/images/image-002.png"), (work / "local.png").read_bytes())

    def test_fixture_builds_valid_epub3(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fixture.epub"
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--book", str(FIXTURE), "-o", str(output)],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["chapters"], 2)
            self.assertEqual(report["footnote_references"], 1)
            self.assertEqual(report["pagebreaks"], 3)

            with zipfile.ZipFile(output) as archive:
                stylesheet = archive.read("EPUB/styles/book.css").decode("utf-8")
            self.assertIn('[epub|type~="pagebreak"]', stylesheet)
            self.assertIn("display: inline;", stylesheet)

            with zipfile.ZipFile(output) as archive:
                infos = archive.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
                for info in infos:
                    info.filename.encode("ascii")

                nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                nav_types = {
                    token
                    for element in nav.findall(f".//{{{XHTML_NS}}}nav")
                    for token in element.attrib.get(f"{{{EPUB_NS}}}type", "").split()
                }
                self.assertTrue({"toc", "landmarks", "page-list"}.issubset(nav_types))
                nav_hrefs = {
                    element.attrib.get("href")
                    for element in nav.findall(f".//{{{XHTML_NS}}}a")
                }
                self.assertIn("text/chapter-002.xhtml#page-2", nav_hrefs)

                chapter = ET.fromstring(archive.read("EPUB/text/chapter-002.xhtml"))
                self.assertEqual(chapter.attrib["lang"], "en")
                self.assertEqual(
                    chapter.attrib["{http://www.w3.org/XML/1998/namespace}lang"], "en"
                )
                chapter_title = chapter.find(f".//{{{XHTML_NS}}}h1")
                self.assertIsNotNone(chapter_title)
                self.assertIn("chapter-title", chapter_title.attrib.get("class", "").split())
                types = [
                    element.attrib.get(f"{{{EPUB_NS}}}type", "")
                    for element in chapter.iter()
                ]
                self.assertIn("footnote", types)
                self.assertIn("noteref", types)

    def test_same_named_h2_does_not_suppress_chapter_h1(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            altered = json.loads(FIXTURE.read_text(encoding="utf-8"))
            altered["chapters"][1]["blocks"][1]["level"] = 2
            book = Path(directory) / "book.json"
            book.write_text(json.dumps(altered, ensure_ascii=False), encoding="utf-8")
            output = Path(directory) / "fixture.epub"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--book",
                    str(book),
                    "--assets",
                    str(FIXTURE.parent / "assets"),
                    "-o",
                    str(output),
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(output) as archive:
                chapter = ET.fromstring(archive.read("EPUB/text/chapter-002.xhtml"))
            headings = chapter.findall(f".//{{{XHTML_NS}}}h1")
            self.assertEqual(len(headings), 1)
            self.assertEqual(headings[0].text, "第一章 测试章")
            self.assertIn("chapter-title", headings[0].attrib.get("class", "").split())

    def test_english_metadata_localizes_navigation_labels(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            altered = json.loads(FIXTURE.read_text(encoding="utf-8"))
            altered["metadata"]["language"] = "en"
            altered["metadata"]["title"] = "English Fixture"
            altered["metadata"]["access_modes"] = ["textual"]
            altered["metadata"]["accessibility_features"] = ["tableOfContents"]
            altered["metadata"]["accessibility_hazards"] = ["none"]
            altered["metadata"]["access_modes_sufficient"] = ["textual"]
            altered["metadata"]["accessibility_summary"] = "Structured English fixture."
            book = Path(directory) / "book.json"
            book.write_text(json.dumps(altered, ensure_ascii=False), encoding="utf-8")
            output = Path(directory) / "fixture.epub"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--book",
                    str(book),
                    "--assets",
                    str(FIXTURE.parent / "assets"),
                    "-o",
                    str(output),
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(output) as archive:
                nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                cover = ET.fromstring(archive.read("EPUB/text/cover.xhtml"))
                ncx = ET.fromstring(archive.read("EPUB/toc.ncx"))
                package = ET.fromstring(archive.read("EPUB/package.opf"))
            self.assertIn("Contents", [element.text for element in nav.iter()])
            self.assertIn("Pages", [element.text for element in nav.iter()])
            self.assertIn("Pages", [element.text for element in ncx.iter()])
            self.assertEqual(
                cover.find(f".//{{{XHTML_NS}}}title").text,
                "English Fixture — Cover",
            )
            schema_metadata = {
                element.attrib.get("property"): element.text
                for element in package.iter()
                if element.attrib.get("property", "").startswith("schema:")
            }
            self.assertEqual(schema_metadata["schema:accessMode"], "textual")
            self.assertEqual(schema_metadata["schema:accessibilityFeature"], "tableOfContents")
            self.assertEqual(schema_metadata["schema:accessibilityHazard"], "none")
            self.assertEqual(schema_metadata["schema:accessModeSufficient"], "textual")
            self.assertEqual(
                schema_metadata["schema:accessibilitySummary"],
                "Structured English fixture.",
            )

    def test_standalone_validator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fixture.epub"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--book", str(FIXTURE), "-o", str(output)],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--validate", str(output)],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreater(json.loads(result.stdout)["checked_internal_references"], 0)


if __name__ == "__main__":
    unittest.main()
