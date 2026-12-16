"""Small, synthetic WordprocessingML inputs with no external dependencies."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from scripts import cli
from scripts.docx_source import MIME, W, read_docx


class WordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/'input.docx'
        self.project = self.root/'project'

    def write(self, body):
        with ZipFile(self.source, 'w') as archive:
            archive.writestr('word/document.xml',
                             f'<w:document xmlns:w="{W[1:-1]}"><w:body>{body}</w:body></w:document>')
            archive.writestr('word/styles.xml', f'<w:styles xmlns:w="{W[1:-1]}">'
                             '<w:style w:type="paragraph" w:styleId="local"><w:name w:val="标题 1"/>'
                             '</w:style></w:styles>')

    def test_word_order_heading_levels_paragraphs_emphasis_and_table(self):
        self.write("""
        <w:p><w:pPr><w:pStyle w:val="local"/></w:pPr><w:r><w:t>上游</w:t></w:r></w:p>
        <w:p><w:r><w:t>Chapter 3</w:t></w:r></w:p>
        <w:p><w:r><w:t>Keep </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>A &amp; B</w:t></w:r>
        <w:r><w:rPr><w:i/></w:rPr><w:br/><w:t>together.</w:t></w:r></w:p>
        <w:p/>
        <w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>渡船</w:t></w:r></w:p>
        <w:tbl>
          <w:tr><w:trPr><w:tblHeader/></w:trPr><w:tc><w:p><w:r><w:t>A B</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>1O20年</w:t></w:r></w:p></w:tc></w:tr>
        </w:tbl>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>下游</w:t></w:r></w:p>
        """)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['init', str(self.source), '--project', str(self.project),
                                       '--title', 'River', '--author', 'Example']), 0)
        report = cli.build(self.project)
        self.assertEqual(report['content_audit'], 'pass')
        self.assertEqual(cli.load(self.project/'config/sources.json')['sources'][0]['media_type'], MIME)
        model = cli.load(self.project/'work/book.json')
        self.assertEqual([c['title'] for c in model['chapters']], ['上游', '下游'])
        self.assertEqual(model['chapters'][0]['nav_children'], [{'title': '渡船', 'id': 'w000005'}])
        blocks = model['chapters'][0]['blocks']
        self.assertEqual([b['type'] for b in blocks], ['heading', 'paragraph', 'paragraph', 'heading', 'raw_html'])
        self.assertIn('<strong>A &amp; B</strong><em><br/>together.</em>', blocks[2]['html'])
        self.assertIn('<th scope="col">A B</th>', blocks[4]['html'])
        plan = cli.load(cli.proof(self.project, self.root/'proof')['plan'])
        self.assertEqual(plan['unit'], 'docx-blocks')
        self.assertEqual(plan['findings'][0]['ids'], ['w000006'])
        edits = cli.load(self.project/'config/edits.json')
        edits['corrections'] = [{'id': 'w000006', 'original': 'A B 1O20年', 'replacement': 'A B 1020年',
                                 'reason': 'letter for zero', 'evidence': 'synthetic example'}]
        cli.save(self.project/'config/edits.json', edits)
        with self.assertRaisesRegex(ValueError, 'matching render'):
            cli.build(self.project)
        edits['render'] = {'w000006': blocks[4]['html'].split('>', 1)[1].removesuffix('</div>').replace('1O20','1020')}
        cli.save(self.project/'config/edits.json', edits)
        self.assertEqual(cli.build(self.project)['reading_warnings'], 0)

    def test_unsupported_word_content_never_disappears_silently(self):
        for xml in ['<w:p><w:r><w:drawing/></w:r></w:p>', '<w:ins/>', '<w:tbl><w:gridSpan/></w:tbl>',
                    '<w:p><w:r><w:footnoteReference/></w:r></w:p>', '<w:p><w:pPr><w:numPr/></w:pPr></w:p>',
                    '<w:p><w:hyperlink/></w:p>', '<w:sectPr><w:headerReference/></w:sectPr>']:
            with self.subTest(xml=xml):
                self.write(xml)
                with self.assertRaisesRegex(ValueError, 'Unsupported DOCX'):
                    read_docx(self.source)
