"""Source fidelity, real adapters and distribution-independent conversion tests."""
import contextlib
import argparse
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

from scripts import cli
from scripts import release_book
from scripts.source_adapters import save


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'book'

    def initialize(self, data, suffix='.txt', extra=()):
        source = self.root / ('input' + suffix)
        source.write_bytes(data)
        with contextlib.redirect_stdout(io.StringIO()):
            result = cli.main(['init', str(source), '--project', str(self.project),
                                    '--title', 'Test Book', '--author', 'Test Author',
                                    '--language', 'en', '--ocr-language', 'eng', *extra])
        self.assertEqual(result, 0)

    def edits(self):
        return cli.load(self.project/'config/edits.json')

    def write_edits(self, edits):
        save(self.project/'config/edits.json', edits)

    def test_txt_reflow_nested_navigation_and_raster_cover(self):
        self.initialize(b'Chapter 1\nFirst line\ncontinues here.\n\nSection A\nSubsection\nBody.\nChapter 2\nEnd.')
        edits = self.edits(); edits['headings'] = {'l000005': 2, 'l000006': 3}; self.write_edits(edits)
        report = cli.build(self.project)
        self.assertEqual(report['content_audit'], 'pass')
        model = cli.load(self.project/'work/book.json')
        self.assertEqual(len(model['chapters']), 2)
        self.assertEqual(model['chapters'][0]['nav_children'][0]['children'][0]['id'], 'l000006')
        self.assertIn('continues here.', model['chapters'][0]['blocks'][1]['html'])
        with zipfile.ZipFile(report['artifact']) as archive:
            self.assertEqual(archive.infolist()[0].filename, 'mimetype')
            png = archive.read('EPUB/images/cover.png')
        from PIL import Image
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.format, 'PNG'); self.assertEqual(image.size, (1200, 1800))

    def test_unsigned_document_can_be_a_candidate_but_still_needs_reader_review(self):
        source = self.root / 'report.txt'
        source.write_text('Chapter 1\nNo byline.', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['init', str(source), '--project', str(self.project),
                                       '--title', 'Report', '--language', 'en']), 0)
        cli.build(self.project)
        args = argparse.Namespace(book_dir=self.project, acceptance=None, sources=None,
                                  mode='candidate', epubcheck_jar=None, report=None)
        with mock.patch.object(release_book, '_epubcheck_gate', return_value=release_book._gate('pass', 'fixture')):
            report, code = release_book.release(args)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['gates']['metadata']['actual']['creators'], [])
        self.assertEqual(report['gates']['visual_review']['status'], 'incomplete')
        self.assertFalse(list((self.project/'dist').glob('*.epub')))

    def test_ocr_jobs_respect_process_affinity(self):
        with mock.patch('scripts.source_adapters.os.sched_getaffinity', create=True, return_value={2}):
            self.assertEqual(cli.available_cpus(), 1)
            self.assertEqual(cli.doctor()['available_cpus'], 1)

    def test_page_evidence_only_reopens_affected_pages(self):
        self.initialize(b'Placeholder')
        raw = {'mode': 'native-text', 'pages': [{'number': n, 'method': 'native'} for n in range(1, 4)],
               'units': [{'id': f'u{n}', 'page': n, 'kind': 'text', 'method': 'native', 'text': f'Line {n}',
                          'bbox': [10, 10, 50, 25]} for n in range(1, 4)]}
        edits = self.edits()
        with mock.patch.object(cli, 'extract', return_value=raw):
            first = cli.assemble(self.project)[3]
            edits['reviewed_issues'] = [dict(item, status='accepted', evidence='verified fixture') for item in first]

            def pending():
                self.write_edits(edits)
                return [i['id'] for i in cli.assemble(self.project)[3] if i['status'] == 'pending']

            self.assertEqual(pending(), [])
            edits['corrections'] = [{'id': 'u2', 'original': 'Line 2', 'replacement': 'Line two',
                                     'reason': 'fixture', 'evidence': 'fixture'}]
            self.assertEqual(pending(), ['layout-page-2'])
            edits['paragraphs'] = {'u2': 'join-space'}
            self.assertEqual(pending(), ['layout-page-1', 'layout-page-2'])
            edits['paragraphs'] = {}
            edits['order'] = ['u1', 'u3', 'u2']
            self.assertEqual(pending(), ['layout-page-1', 'layout-page-2', 'layout-page-3'])

    def test_project_specific_hygiene_rules_survive_rebuild(self):
        self.initialize(b'Plain text.')
        settings = self.project/'config/project.json'
        config = cli.load(settings)
        config['forbidden_phrases'] = ['watermark.invalid']
        save(settings, config)
        cli.build(self.project)
        acceptance = cli.load(self.project/'config/acceptance.json')
        self.assertEqual(acceptance['expected']['forbidden_phrases'], ['watermark.invalid'])
        config['forbidden_phrases'] = 'accidental string'
        save(settings, config)
        with self.assertRaisesRegex(ValueError, 'forbidden_phrases'):
            cli.build(self.project)

    def test_strict_encoding_and_frozen_source(self):
        self.initialize('第一章\n准确的正文。'.encode('gb18030'))
        with self.assertRaisesRegex(ValueError, 'encoding|UTF'):
            cli.build(self.project)
        cfg = cli.load(self.project/'config/project.json'); cfg['encoding'] = 'gb18030'; save(self.project/'config/project.json', cfg)
        self.assertEqual(cli.build(self.project)['content_audit'], 'pass')
        (self.project/'source/input.txt').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'hash changed'):
            cli.build(self.project)

    def test_corrections_require_exact_evidence_and_reject_cache_changes(self):
        self.initialize(b'Chapter 1\nA typo.')
        cli.build(self.project)
        edits = self.edits(); edits['corrections'] = [{'id': 'l000002', 'original': 'wrong', 'replacement': 'A correction.', 'reason': 'transcription', 'evidence': 'source line 2'}]
        self.write_edits(edits)
        with self.assertRaisesRegex(ValueError, 'exact current'):
            cli.build(self.project)
        edits['corrections'][0]['original'] = 'A typo.'; self.write_edits(edits)
        self.assertEqual(cli.build(self.project)['content_audit'], 'pass')
        (self.project/'work/extraction.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'cache was edited'):
            cli.build(self.project)

    def test_semantic_markup_and_unattributed_epub_text(self):
        self.initialize(b'Chapter 1\nA quotation.\nA B 1 2')
        edits = self.edits(); edits['render'] = {
            'l000002': '<blockquote><p>A quotation.</p></blockquote>',
            'l000003': '<table><thead><tr><th scope="col">A</th><th scope="col">B</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>'}
        self.write_edits(edits); report = cli.build(self.project)
        self.assertEqual(report['content_audit'], 'pass')
        artifact = Path(report['artifact']); tampered = self.root/'tampered.epub'
        with zipfile.ZipFile(artifact) as src, zipfile.ZipFile(tampered, 'w') as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == 'EPUB/text/chapter-001.xhtml':
                    data = data.replace(b'</body>', b'<p>Invented text</p></body>')
                dst.writestr(name, data)
        self.assertFalse(cli.audit(self.project, tampered)['ok'])
        edits['render']['l000002'] = '<p>Invented text</p>'; self.write_edits(edits)
        with self.assertRaisesRegex(ValueError, 'preserve corrected text'):
            cli.build(self.project)

    def test_builtin_audit_rejects_tampered_final_epub(self):
        self.initialize(b'Chapter 1\nOriginal source text.')
        cli.build(self.project)
        args = argparse.Namespace(book_dir=self.project, acceptance=None, sources=None,
                                  mode='candidate', epubcheck_jar=None, report=None)
        package_gate = release_book._package_gate

        def corrupt_after_packaging(book_dir, book_path, assets_dir, candidate):
            result = package_gate(book_dir, book_path, assets_dir, candidate)
            with zipfile.ZipFile(candidate) as archive:
                entries = [(info, archive.read(info.filename)) for info in archive.infolist()]
            with zipfile.ZipFile(candidate, 'w') as archive:
                for info, data in entries:
                    if info.filename == 'EPUB/text/chapter-001.xhtml':
                        data = data.replace(b'Original source text.', b'Invented source text.')
                    archive.writestr(info, data)
            return result

        with mock.patch.object(release_book, '_epubcheck_gate', return_value=release_book._gate('pass', 'fixture')):
            report, code = release_book.release(args)
            self.assertEqual(code, 0, report)
            self.assertEqual(report['gates']['content_fidelity']['status'], 'pass')
            with mock.patch.object(release_book, '_package_gate', side_effect=corrupt_after_packaging):
                report, code = release_book.release(args)
            self.assertNotEqual(code, 0)
            self.assertEqual(report['gates']['content_fidelity']['status'], 'fail')
            self.assertFalse(list((self.project/'dist').glob('*.epub')))

    @unittest.skipUnless(shutil.which('pdftohtml') and shutil.which('pdftoppm'), 'Poppler required')
    def test_native_pdf_coordinates_and_review_invalidation(self):
        # Small valid PDF with two independent lines, no third-party PDF writer.
        objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                   b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 500] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
                   b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
        stream = b'BT /F1 18 Tf 40 440 Td (Chapter 1) Tj 0 -35 Td (Accurate source text.) Tj ET'
        objects.append(b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream')
        data = b'%PDF-1.4\n'; offsets = [0]
        for index, obj in enumerate(objects, 1):
            offsets.append(len(data)); data += f'{index} 0 obj\n'.encode() + obj + b'\nendobj\n'
        xref = len(data); data += b'xref\n0 6\n0000000000 65535 f \n'
        data += b''.join(f'{pos:010} 00000 n \n'.encode() for pos in offsets[1:])
        data += f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
        self.initialize(data, '.pdf'); report = cli.build(self.project)
        self.assertEqual(report['review_remaining'], 1)
        raw = cli.load(self.project/'work/extraction.json')
        self.assertEqual(raw['pages'][0]['method'], 'native')
        self.assertTrue(all(u['bbox'] for u in raw['units']))
        view = cli.proof(self.project, self.root/'proof', pages='1')
        self.assertEqual(view['selected'], 1)
        self.assertTrue((self.root/'proof/source-1.png').is_file())
        self.assertIn('Accurate source text.', Path(view['index']).read_text())
        edits = self.edits(); issues = cli.load(self.project/'reports/review-queue.json')['issues']
        edits['reviewed_issues'] = [dict(i, status='accepted', evidence='Fixture contents and single-column order checked') for i in issues]
        self.write_edits(edits); self.assertEqual(cli.build(self.project)['content_audit'], 'pass')
        edits['regions'] = [{'page': 1, 'kind': 'table', 'bbox': [30, 65, 370, 130], 'reason': 'Fixture crop covers second source line', 'alt': 'Accurate source text.', 'caption': ''}]
        self.write_edits(edits); cropped = cli.build(self.project)
        self.assertGreater(cropped['review_remaining'], 0)
        transcript = cli.load(self.project/'work/transcript.json')
        self.assertEqual(transcript['excluded'][0]['text'], 'Accurate source text.')
        self.assertTrue((self.project/'assets/region-0001.png').is_file())
        edits['regions'] = []
        edits['corrections'] = [{'id': raw['units'][1]['id'], 'original': 'Accurate source text.', 'replacement': 'Edited text.', 'reason': 'test invalidation', 'evidence': 'test'}]
        self.write_edits(edits); self.assertGreater(cli.build(self.project)['review_remaining'], 0)

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract required')
    def test_scan_ocr_requires_review(self):
        from PIL import Image, ImageDraw, ImageFont
        canvas = Image.new('RGB', (1200, 500), 'white')
        font = ImageFont.truetype('DejaVuSans.ttf', 44)
        ImageDraw.Draw(canvas).text((70, 90), 'Chapter 1\nAccurate source text.', font=font, fill='black', spacing=35)
        for suffix, format_name in [('.png', 'PNG'), ('.pdf', 'PDF')]:
            if suffix == '.pdf' and not shutil.which('pdftohtml'):
                continue
            with self.subTest(format=format_name):
                self.project = self.root / ('book-' + format_name.lower())
                buffer = io.BytesIO(); canvas.save(buffer, format_name)
                self.initialize(buffer.getvalue(), suffix); report = cli.build(self.project)
                self.assertEqual(report['review_remaining'], 2)
                raw = cli.load(self.project/'work/extraction.json')
                self.assertEqual(raw['mode'], 'scan-ocr')
                self.assertIn('Accurate source text.', ' '.join(u.get('text', '') for u in raw['units']))
                self.assertFalse(cli.audit(self.project)['ok'])


if __name__ == '__main__':
    unittest.main()
