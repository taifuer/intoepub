"""Reader width overrides and final ZIP size checks for illustrated books."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from scripts import cli
from scripts.audit_book import audit_book
from scripts.layout import check_layout
from scripts.package_epub import build_epub, EPUB_NS, PackagingError
from scripts.reading_checks import inspect_epub

FIXTURE = Path(__file__).parent / 'fixtures'


class IllustratedBooks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'book.json'
        self.book = json.loads((FIXTURE / 'book.json').read_text(encoding='utf-8'))
        blocks = self.book['chapters'][1]['blocks']
        self.image = next(b for b in blocks if b['type'] == 'image')
        self.image['id'] = 'formula'
        self.image['class'] = 'equation'
        blocks.append({'type': 'image', 'src': self.image['src'], 'alt': 'Repeated slide'})

    def build(self):
        self.path.write_text(json.dumps(self.book), encoding='utf-8')
        return build_epub(self.path, FIXTURE, self.root / 'book.epub')[0]

    def test_course_guide_preface_preserves_the_first_slide_and_lecture_entry(self):
        guide = (FIXTURE.parents[1] / 'docs/slide-books.md').read_text(encoding='utf-8')
        samples = [json.loads(s) for s in re.findall(r'```json\n(.*?)\n```', guide, re.S)]
        self.book['chapters'] = next(s for s in samples if isinstance(s, list) and s and 'blocks' in s[0])
        slides = self.root / 'slides'
        slides.mkdir()
        Image.new('RGB', (160, 90), 'white').save(slides / '01-001.png')
        self.assertTrue(audit_book(self.book, self.path, FIXTURE)['ok'])
        path = self.build()
        self.assertFalse(inspect_epub(path)['errors'])
        with zipfile.ZipFile(path) as z:
            nav = ET.fromstring(z.read('EPUB/nav.xhtml'))
            ncx = ET.fromstring(z.read('EPUB/toc.ncx'))
            preface = ET.fromstring(z.read('EPUB/text/chapter-001.xhtml'))
            lecture = ET.fromstring(z.read('EPUB/text/chapter-002.xhtml'))
        role = f'{{{EPUB_NS}}}type'
        self.assertIn('preface', preface.find('{*}body').get(role).split())
        self.assertEqual([a.text for a in preface.findall('.//{*}a')], ['课程主页', '第一讲录像'])
        toc = nav.find(".//{*}nav[@id='toc']")
        self.assertEqual([a.text for a in toc.findall('.//{*}a')], ['前言', '第一讲　诊断过拟合', '训练与验证'])
        body = 'text/chapter-002.xhtml'
        self.assertEqual(nav.find(f".//{{*}}a[@{role}='bodymatter']").get('href'), body)
        self.assertEqual(toc.find(".//{*}a[.='训练与验证']").get('href'), body + '#curves')
        target = body + '#slide-01-001'
        pages = nav.find(".//{*}nav[@id='page-list']")
        self.assertEqual([(a.text, a.get('href')) for a in pages.findall('.//{*}a')], [('1', target)])
        self.assertEqual([n.get('src') for n in ncx.findall('.//{*}pageTarget/{*}content')], [target])
        self.assertIsNotNone(lecture.find(".//{*}figure[@id='curves']"))
        self.assertEqual([el.tag.split('}')[-1] for el in lecture.find('{*}body')],
                         ['h1', 'span', 'figure', 'p', 'p'])
        links = lecture.findall('.//{*}a')
        self.assertEqual([a.text for a in links], ['原始课件', '课堂录像'])
        self.assertEqual(links, lecture.find('{*}body')[-1].findall('.//{*}a'))

    def test_width_applies_to_the_wrapper_and_preserves_caption_and_unsized_images(self):
        self.image['max_width_em'] = 8.25
        self.assertTrue(audit_book(self.book, self.path, FIXTURE)['ok'])
        with zipfile.ZipFile(self.build()) as z:
            doc = ET.fromstring(z.read('EPUB/text/chapter-002.xhtml'))
        sized, untouched = doc.findall('.//{*}figure')
        self.assertIn('max-width: 8.25em', sized.get('style'))
        self.assertEqual(sized.get('class'), 'equation')
        self.assertEqual(sized.get('id'), 'formula')
        self.assertIn('width: 100%', sized.find('{*}img').get('style'))
        self.assertEqual(sized.findtext('{*}figcaption'), self.image['caption'])
        self.assertIsNone(untouched.get('style'))
        self.assertIsNone(untouched.find('{*}img').get('style'))

    def test_invalid_width_rejected_by_audit_and_packager(self):
        for bad in [True, None, 0, -2, float('inf'), float('nan'), '8; color: red']:
            with self.subTest(width=bad):
                self.image['max_width_em'] = bad
                errors = audit_book(self.book, self.path, FIXTURE)['errors']
                self.assertIn('invalid-image-width', [e['code'] for e in errors])
                with self.assertRaisesRegex(PackagingError, 'max_width_em'):
                    self.build()

    def test_inspect_counts_shared_images_once_and_tracks_body_references(self):
        path = self.build()
        stats = inspect_epub(path)
        with zipfile.ZipFile(path) as z:
            images = [f for f in z.infolist() if f.filename.startswith('EPUB/images/')]
        self.assertEqual(stats['size_bytes'], path.stat().st_size)
        self.assertEqual(stats['image_resources'], 2)
        self.assertEqual(stats['compressed_image_bytes'], sum(f.compress_size for f in images))
        self.assertEqual([x['compressed_bytes'] for x in stats['largest_images']],
                         sorted([f.compress_size for f in images], reverse=True))
        picture = next(x for x in stats['largest_images'] if x['body_uses'])
        self.assertEqual(picture['body_uses'], 2)
        self.assertEqual(picture['document'], 'EPUB/text/chapter-002.xhtml')
        self.assertEqual(picture['page'], '2')

    def test_literal_examples_and_reader_prose_keep_distinct_offsets(self):
        lead = r'<code>get\_name 一直移动一直移动。。</code><em>最后</em>'
        body = r'调用 get\_name，笔记中 \ 此处留白。再执行 \fn(1)\。'
        self.book['chapters'][1]['blocks'].append(
            {'type': 'paragraph', 'id': 'demo', 'html': lead + body})
        report = inspect_epub(self.build())
        self.assertFalse(report['errors'])
        self.assertEqual(report['warning_counts'], {'suspect-escape': 3})
        first = report['warnings'][0]
        self.assertEqual(first['ids'], ['demo'])
        self.assertEqual(first['offset'], len(r'get\_name 一直移动一直移动。。最后调用 '))

    def test_limit_applies_to_final_file_and_never_changes_it(self):
        path = self.build()
        original = path.read_bytes()
        for extra, expected in [([], 0), (['--max-bytes', str(len(original))], 0),
                                (['--max-bytes', str(len(original) - 1)], 2)]:
            with contextlib.redirect_stdout(io.StringIO()) as log:
                result = cli.main(['inspect', str(path), *extra])
            report = json.loads(log.getvalue())
            self.assertEqual(result, expected)
            if expected:
                self.assertIn('over budget: 1', report['errors'][0])
            self.assertEqual(original, path.read_bytes())
        for bad in [False, 0, -1, 1.5]:
            with self.assertRaisesRegex(ValueError, 'positive integer'):
                inspect_epub(path, max_bytes=bad)

    @unittest.skipUnless(shutil.which('node') and os.environ.get('INTOEPUB_CHROMIUM_EXECUTABLE'),
                         'Optional browser regression requires a configured Chromium')
    def test_reader_override_exposes_image_only_width_caps(self):
        if subprocess.run(['node', '-e', "require.resolve('playwright')"],
                          capture_output=True).returncode:
            self.skipTest('Playwright not installed')
        self.book['css'] = 'figure img {width:100%} .equation img {max-width:6em}'
        before = check_layout(self.build(), self.root / 'before')
        self.assertGreater(before['image_width_warnings'], 0)
        self.image['max_width_em'] = 6
        after = check_layout(self.build(), self.root / 'after')
        self.assertEqual(after['image_width_warnings'], 0)
        self.assertEqual(after['status'], 'pass')
