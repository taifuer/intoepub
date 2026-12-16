"""Regression books for line reflow, genre typography and read-only inspection."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

from scripts import cli as tool
from scripts import source_adapters
from scripts.reading_checks import inspect_epub
from scripts.reading_flow import heading_level, join_lines


class ReadingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / 'book'

    def initialize(self, text, profile='prose', mode='auto'):
        source = self.project.parent / 'in.txt'
        source.write_text(text, encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            code = tool.main(['init', str(source), '--project', str(self.project),
                              '--title', 'Sample', '--author', 'Example',
                              '--profile', profile, '--txt-paragraphs', mode])
        self.assertEqual(code, 0)
        self.edits = tool.load(self.project/'config/edits.json')

    def build(self):
        tool.save(self.project/'config/edits.json', self.edits)
        self.result = tool.build(self.project)
        self.epub = Path(self.result['artifact'])
        return tool.load(self.project/'work/book.json')['chapters']

    def xml(self, member='text/chapter-001.xhtml'):
        with zipfile.ZipFile(self.epub) as archive:
            return ET.fromstring(archive.read('EPUB/' + member))

    def paragraphs(self):
        return [''.join(p.itertext()) for p in self.xml().findall('.//{*}p')]

    def test_titles_paragraph_indents_and_mixed_text(self):
        self.initialize('第一章 初雪\n第一节 小城\n　　天冷了，\n人们都回了家。\n　　第二段。\n'
                        '“是吗？”\n“是的。”\n第二节 清晨\nNew\nYork\n，清晨。\n第二章 晴天\n第一章里讲过这事。')
        chapters = self.build()
        self.assertEqual(self.result['content_audit'], 'pass')
        self.assertEqual([ch['title'] for ch in chapters], ['第一章 初雪', '第二章 晴天'])
        self.assertEqual([child['title'] for child in chapters[0]['nav_children']], ['第一节 小城', '第二节 清晨'])
        self.assertEqual(self.paragraphs(), ['天冷了，人们都回了家。', '第二段。', '“是吗？”', '“是的。”', 'New York，清晨。'])
        self.assertEqual(inspect_epub(self.epub)['toc_entries'], 4)
        for title in ('第一章中提到的', '第一部分是导言。', 'Chapter 2 describes the process.'):
            self.assertEqual(heading_level(title), 0)
        self.assertEqual(heading_level('第一部分 概论'), 1)
        self.assertEqual(heading_level('Scene IV'), 2)

    def test_heading_boundaries_in_wrapped_prose(self):
        for text in ('第一场雪落在院子里', '第二部电影开始了', '第一节课开始了',
                     '第二章里的人', '第二章介绍了', 'Chapter 2 describes the process'):
            self.assertEqual(heading_level(text), 0, text)
        for text in ('第一章中国的乡村', '第二章总结与展望', '第二部：归来', 'Chapter 2 History'):
            self.assertEqual(heading_level(text), 1, text)
        for text in ('第一场 夜', '第一场（幕启）', '第一节课程概论'):
            self.assertEqual(heading_level(text), 2, text)

    def test_line_mode_and_editorial_overrides_keep_source_ids(self):
        self.initialize('第一章\n开头\n另起一段\n“这是访\n谈。”\n正文继续。\n张某，文集。\n作者', mode='lines')
        self.edits['roles'] = {'l000004': 'interview', 'l000007': 'bibliography', 'l000008': 'attribution'}
        self.edits['paragraphs'] = {'l000005': 'join'}
        self.build()
        self.assertEqual(self.paragraphs(), ['开头', '另起一段', '“这是访谈。”', '正文继续。', '张某，文集。', '作者'])
        nodes = self.xml().findall('.//{*}p')
        self.assertEqual([p.get('class') for p in nodes[2:]], ['interview', None, 'bibliography', 'attribution'])
        self.assertEqual([s.get('id') for s in nodes[2]], ['l000004', 'l000005'])
        self.assertEqual(self.result['content_audit'], 'pass')

    def test_blank_mode_respects_explicit_breaks(self):
        self.initialize('one\n    two\nthree\n\nfour', mode='blank')
        self.edits['paragraphs'] = {'l000003': 'break', 'l000005': 'join-space'}
        self.build()
        self.assertEqual(self.paragraphs(), ['one two', 'three four'])

    def test_conflicting_or_dangling_edits_are_rejected(self):
        self.initialize('Chapter 1\nBody.\nChapter 2\nNew chapter.')
        for key, overrides in [('paragraphs', {'l000002': 'join'}), ('paragraphs', {'l000003': 'join'}),
                               ('roles', {'l000002': 'unknown'}), ('roles', {'missing': 'body'}),
                               ('headings', {'l000003': True}), ('headings', {'l000003': 2.0})]:
            with self.subTest(key=key, overrides=overrides), self.assertRaises(ValueError):
                self.edits[key] = overrides
                self.build()
            self.edits[key] = {}
        self.edits['headings'] = {'l000003': 1}
        self.edits['render'] = {'l000003': '<p>Chapter 2</p>'}
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            self.build()

    def test_poetry_keeps_indentation_and_stanzas(self):
        self.initialize('第一章\n山高\n  水长\n\n春回', profile='poetry')
        self.build()
        self.assertEqual(self.paragraphs(), ['山高', '  水长', '春回'])
        self.assertEqual([p.get('class') for p in self.xml().findall('.//{*}p')], ['verse', 'verse', 'verse stanza'])
        self.assertEqual(self.result['content_audit'], 'pass')

    def test_drama_scenes_stage_and_speaker(self):
        self.initialize('第一幕\n第一场\n甲：进来。\n（静场）\n第二场\n乙：在吗？', profile='drama')
        chapters = self.build()
        self.assertEqual(len(chapters), 1)
        self.assertEqual([child['title'] for child in chapters[0]['nav_children']], ['第一场', '第二场'])
        self.assertEqual(self.xml().find('.//{*}span[@class="speaker"]').text, '甲：')
        self.assertEqual(self.xml().find('.//{*}p[@class="stage"]/{*}span').text, '（静场）')
        self.assertEqual(self.result['content_audit'], 'pass')

    def test_word_boundaries_and_nonempty_corrections(self):
        self.initialize('New York\n1920 2020', profile='academic')
        for markup in ('<p>NewYork</p>', '<p>NewYork<a epub:type="backlink">↩</a></p>'):
            self.edits['render'] = {'l000001': markup}
            with self.assertRaisesRegex(ValueError, 'preserve corrected text'):
                self.build()
        self.edits['render'] = {'l000001': '<p>New <em>York</em></p>',
                                'l000002': '<table><tr><td>1920</td><td>2020</td></tr></table>'}
        self.build()
        self.assertEqual(self.result['content_audit'], 'pass')
        self.edits['corrections'] = [{'id': 'l000001', 'original': 'New York', 'replacement': ' ',
                                      'reason': 'delete', 'evidence': 'test'}]
        with self.assertRaisesRegex(ValueError, 'Corrections'):
            self.build()

    def test_inline_pagebreak_on_reviewed_join_and_match_provenance(self):
        self.initialize('Placeholder')
        pages = [{'number': p, 'width': 300, 'height': 400, 'method': 'native'} for p in [1, 2]]
        raw = {'mode': 'native-text', 'pages': pages, 'units': [
            {'page': p, 'id': f'p{p:04}-t0001', 'kind': 'text', 'text': value,
             'method': 'native', 'bbox': [30, 40, 230, 60]} for p, value in [(1, '第一场雪化了，'), (2, '，溪水回来了')]]}
        tool.save(self.project/'work/extraction.json', raw)
        tool.save(self.project/'config/extraction-lock.json', {})
        with mock.patch.object(tool, 'extract', return_value=raw):
            self.build()
            self.assertEqual(self.paragraphs(), ['第一场雪化了，', '，溪水回来了'])
            self.edits['paragraphs'] = {'p0002-t0001': 'join'}
            self.build()
        self.assertEqual(self.paragraphs(), ['第一场雪化了，，溪水回来了'])
        self.assertIsNotNone(self.xml().find('.//{*}p/{*}span[@id="page-2"]'))
        self.assertEqual(len(self.xml('nav.xhtml').findall('.//{*}nav[@id="page-list"]//{*}a')), 2)
        self.assertEqual(len(self.xml('toc.ncx').findall('.//{*}pageTarget')), 2)
        report = tool.load(self.project/'reports/reading-checks.json')
        self.assertEqual(report['warnings'][0]['pages'], ['1', '2'])
        self.assertEqual(report['warnings'][0]['ids'], ['p0001-t0001', 'p0002-t0001'])
        self.assertEqual(self.result['review_remaining'], 2)

    def test_pdf_fragments_column_gap_and_ocr_paragraphs(self):
        a = {'method': 'native', 'bbox': [84, 94, 510, 105], 'page': 1, 'font_size': 11}
        b = dict(a, bbox=[63, 112, 513, 123])
        self.assertTrue(join_lines(a, b, {}))
        self.assertFalse(join_lines(b, dict(a, bbox=[84, 130, 510, 141]), {}))
        self.assertTrue(join_lines(a, dict(a, bbox=[504, 94, 514, 105]), {}))
        self.assertFalse(join_lines(a, dict(a, bbox=[548, 94, 568, 105]), {}))
        self.assertFalse(join_lines(dict(a, method='ocr', paragraph='1-1'), dict(b, method='ocr', paragraph='1-2'), {}))

    def test_pdf_font_name_can_use_legacy_encoding_but_body_must_be_utf8(self):
        xml = self.project.parent/'sample.xml'
        original = (b'<pdf2xml>\n<fontspec id="1" size="11" family="ABCDEE+\xcb\xce\xcc\xe5"/>\n'
                    b'<text font="1">New York</text></pdf2xml>')
        xml.write_bytes(original)
        root = source_adapters.pdf_xml(xml)
        self.assertEqual(root.find('fontspec').get('size'), '11')
        self.assertEqual(root.findtext('text'), 'New York')
        self.assertEqual(xml.read_bytes(), original)
        xml.write_bytes(original.replace(b'New York', b'\xff'))
        with self.assertRaises(ET.ParseError):
            source_adapters.pdf_xml(xml)

    def test_read_only_inspection_flags_source_candidates_and_long_titles(self):
        self.initialize('第一章 城\n日期是i960年，另一个是1960年。1912~19i4年。\n\n这一段需要检查是否重复出现。\n\n'
                        '这一段需要检查是否重复出现。\n第一章 城_1\n林间小径林间小径。')
        self.build()
        before = self.epub.read_bytes()
        report = inspect_epub(self.epub, limit=1)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['warning_counts'], {'long-xhtml': 2, 'suspect-year': 2, 'duplicate-paragraph': 1,
                                                    'repeated-phrase': 1, 'similar-toc-title': 1})
        self.assertEqual(self.epub.read_bytes(), before)
        self.assertEqual(self.result['reading_warnings'], 5)

    def test_navigation_hierarchy_and_spine_must_agree(self):
        self.initialize('第一章 城\n第一节 街道\n一条街\n第二章 山\n一座山')
        self.build()
        altered = self.project/'work/altered.epub'
        for name in ('EPUB/toc.ncx', 'EPUB/package.opf'):
            with zipfile.ZipFile(self.epub) as src, zipfile.ZipFile(altered, 'w') as dst:
                for info in src.infolist():
                    data = src.read(info)
                    if info.filename == name:
                        doc = ET.fromstring(data)
                        if name.endswith('ncx'):
                            parent = doc.find('{*}navMap')
                            child = parent[0].find('{*}navPoint')
                            parent[0].remove(child)
                            parent.insert(1, child)
                        else:
                            spine = doc.find('{*}spine')
                            spine[1], spine[2] = spine[2], spine[1]
                        data = ET.tostring(doc, encoding='utf-8')
                    dst.writestr(info, data)
            errors = inspect_epub(altered)['errors']
            self.assertIn('hierarchy' if name.endswith('ncx') else 'order', errors[0])

    def test_note_requires_backlink_to_each_reference(self):
        self.initialize('正文1\n正文2\n注释')
        self.edits['render'] = {
            'l000001': '<p>正文<a epub:type="noteref" id="r1" href="#note">1</a></p>',
            'l000002': '<p>正文<a epub:type="noteref" id="r2" href="#note">2</a></p>',
            'l000003': '<aside id="note" epub:type="footnote"><p>注释'
                       '<a epub:type="backlink" href="#r1">↩</a></p></aside>'}
        self.build()
        self.assertEqual(self.result['content_audit'], 'fail')
        self.assertIn('r2', inspect_epub(self.epub)['errors'][0])
        self.edits['render']['l000003'] = self.edits['render']['l000003'].replace(
            '</p>', '<a epub:type="backlink" href="#r2">↩</a></p>')
        self.build()
        self.assertEqual(self.result['content_audit'], 'pass')
