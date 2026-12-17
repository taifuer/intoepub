"""Proofing and browser checks on synthetic sources only."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

from scripts import cli as tool
from scripts.layout import check_layout
from scripts.proof import choose_pages, proof, snapshot


class ProofTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'project'

    def initialize(self, text):
        source = self.root / 'source.txt'
        source.write_text(text, encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            result = tool.main(['init', str(source), '--project', str(self.project),
                                '--title', 'Test', '--author', 'Editor', '--txt-paragraphs', 'lines'])
        self.assertEqual(result, 0)
        self.edits = tool.load(self.project/'config/edits.json')

    def build(self):
        tool.save(self.project/'config/edits.json', self.edits)
        return Path(tool.build(self.project)['artifact'])

    def review(self, name, **kwargs):
        result = proof(self.project, self.root/name, **kwargs)
        self.assertFalse(result['review_completed'])
        return tool.load(Path(result['plan']))

    def test_interview_preserves_paragraphs_and_restores_body_indent(self):
        self.initialize('第一章\n我问他。\n“天刚亮就有人了。”\n“雾大时也能听见脚步声。”\n他说完，递来缆绳。')
        self.edits['roles'] = {'l000003': 'interview', 'l000004': 'interview', 'l000005': 'body'}
        config = self.project/'config/project.json'
        cfg = tool.load(config)
        for lang, indent in [('zh-CN', '2em'), ('en', '0')]:
            with self.subTest(lang=lang):
                tool.save(config, {**cfg, 'language': lang})
                with zipfile.ZipFile(self.build()) as archive:
                    css = archive.read('EPUB/styles/book.css').decode()
                self.assertRegex(css, r'p\.interview\s*\{[^}]*text-indent:\s*0;')
                self.assertEqual(css.count('p.interview'), 1)
                self.review(lang)
                page = (self.root/lang/'index.html').read_text(encoding='utf-8')
                self.assertIn('article.body p{text-indent:' + indent + '}', page)
                self.assertRegex(page, r'article\.interview p\{[^}]*text-indent:0[;}]')
                data = json.loads(page.split('id="data" type="application/json">')[1].split('</script>')[0])
                paragraphs = [b for b in data['blocks'].values() if b['tag'] == 'p']
                self.assertEqual([b['role'] for b in paragraphs], ['p', 'interview', 'interview', 'body'])
                self.assertEqual([b['ids'] for b in paragraphs], [[f'l{i:06}'] for i in range(2, 6)])

    @unittest.skipUnless(shutil.which('node') and os.environ.get('INTOEPUB_CHROMIUM_EXECUTABLE'),
                         'Optional browser regression requires a configured Chromium')
    def test_layout_checks_each_interview_paragraph(self):
        if subprocess.run(['node', '-e', "require.resolve('playwright')"], capture_output=True).returncode:
            self.skipTest('Playwright not installed')
        self.initialize('第一章\n岸边。\n“天亮了。”\n“雾很大。”\n船靠岸了。')
        self.edits['roles'] = {'l000003': 'interview', 'l000004': 'interview'}
        good = check_layout(self.build(), self.root/'good')
        self.assertEqual(good['status'], 'pass')
        for case in tool.load(good['report'])['cases']:
            self.assertEqual(case['indents']['interview'], 0)
        config = self.project/'config/project.json'
        tool.save(config, {**tool.load(config), 'css': 'p.interview + p.interview {text-indent:2em}'})
        bad = check_layout(self.build(), self.root/'bad')
        self.assertEqual(bad['status'], 'fail')
        for case in tool.load(bad['report'])['cases']:
            self.assertIn('Unexpected interview indent 2.00em', case['errors'])

    def test_plan_reproducible_stratified_with_separate_targeted_pages(self):
        population = set(range(1, 21))
        args = population, '5,7-8', 4, 42, {1, 3, 4}, {3, 19}
        selected, drawn, explicit = choose_pages(*args)
        self.assertEqual(choose_pages(*args), (selected, drawn, explicit))
        self.assertEqual(explicit, [5, 7, 8])
        self.assertEqual(set(selected), set(drawn) | {3, 5, 7, 8, 19})
        pool = sorted(population - {1, 3, 4, 5, 7, 8})
        for i, n in enumerate(drawn):
            self.assertIn(n, pool[i*len(pool)//4:(i+1)*len(pool)//4])
        for pages in ('0', '2-1', '21', '1-50', '1,abc', '1,-1'):
            with self.assertRaises(ValueError):
                choose_pages(population, pages, None, 0, set(), set())
        with self.assertRaises(ValueError):
            choose_pages(population, None, 21, 0, set(), set())

    def test_txt_evidence_and_followup_do_not_change_queue_or_draft(self):
        self.initialize('第一章\n</script><img src=x>\n书中写着 i960年。\n' + '原文。\n'*158)
        self.edits['render'] = {'l000003': '<aside><p>书中写着 <em>i960</em>年。</p></aside>'}
        self.build()
        original = snapshot(self.project)
        queue = (self.project/'reports/review-queue.json').read_bytes()
        first = self.review('first', sample=1, seed=8)
        self.assertEqual(first['population'], [1, 2, 3, 4, 5])
        self.assertEqual(first['flagged'], [1])
        self.assertEqual(first['findings'][0]['ids'], ['l000003'])
        self.assertNotIn('</script><img', (self.root/'first/index.html').read_text())
        self.assertIn('\\u003c/script>', (self.root/'first/index.html').read_text())
        next_plan = self.review('more', sample=1, seed=8, exclude_from=[self.root/'first/plan.json'])
        self.assertTrue(set(first['selected']).isdisjoint(next_plan['random']))
        self.assertIn(1, next_plan['selected'])
        self.assertEqual(snapshot(self.project), original)
        self.assertEqual((self.project/'reports/review-queue.json').read_bytes(), queue)
        with self.assertRaisesRegex(ValueError, 'empty'):
            self.review('first')
        first['source_sha256'] = 'other'
        tool.save(self.root/'plan.json', first)
        with self.assertRaisesRegex(ValueError, 'different source'):
            self.review('foreign', sample=1, exclude_from=[self.root/'plan.json'])

    def test_cross_group_finding_and_record_invalidation(self):
        self.initialize('第一章\n'+'\n'*38+'上一行，\n，下一行')
        self.edits['paragraphs'] = {'l000041': 'join'}
        self.build()
        first = self.review('first', sample=0)
        self.assertEqual(first['cross_page'], [])
        self.assertEqual(first['flagged'], [1, 2])
        self.assertEqual(len(first['findings']), 1)
        hit = first['findings'][0]
        self.assertEqual(hit['ids'], ['l000040', 'l000041'])
        key = hit['fingerprint']
        record = {'fingerprint': key, 'status': 'as-printed', 'evidence': 'source lines 40 and 41'}
        tool.save(self.project/'config/proof-decisions.json',
                  {'source_sha256': first['source_sha256'], 'decisions': [record]})
        self.assertEqual(self.review('second', pages='2')['findings'][0]['decision'], record)
        self.edits['paragraphs'] = {}
        self.build()
        plan = self.review('after')
        self.assertEqual(plan['findings'], [])
        self.assertEqual(plan['stale_decisions'], [key])

    def test_needs_edit_blocks_the_candidate_until_corrected(self):
        self.initialize('早晨，，起雾了。')
        draft = self.build()
        original = self.review('first')
        record = {'fingerprint': original['findings'][0]['fingerprint'], 'status': 'needs-edit',
                  'evidence': 'One comma was duplicated in the original note.'}
        tool.save(self.project/'config/proof-decisions.json',
                  {'source_sha256': original['source_sha256'], 'decisions': [record]})
        for epub in (None, draft):
            audit = tool.audit(self.project, epub)
            self.assertFalse(audit['ok'])
            self.assertEqual(audit['stats']['needs_edit'], 1)
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(tool.release_book, 'release') as release:
            self.assertEqual(tool.main(['candidate', '--project', str(self.project)]), 2)
            release.assert_not_called()
        self.edits['corrections'] = [{'id': 'l000001', 'original': '早晨，，起雾了。',
                                      'replacement': '早晨，起雾了。', 'reason': 'extra comma', 'evidence': 'original note'}]
        checked = tool.audit(self.project, self.build())
        self.assertTrue(checked['ok'])
        self.assertEqual(checked['stats']['stale_decisions'], 1)
        self.assertEqual(checked['stats']['needs_edit'], 0)

    def test_proof_tracks_headings_lists_captions_and_cells_once(self):
        self.initialize('第一章 起雾。。\n甲，，乙 丙，，丁 戊，，己 庚，，辛')
        self.edits['headings'] = {'l000001': 1}
        self.edits['render'] = {'l000002': '<ul><li>甲，，乙</li><li><p>丙，，丁</p></li></ul>'
                                          '<table><caption>戊，，己</caption><tr><td>庚，，辛</td></tr></table>'}
        self.build()
        found = self.review('proof')['findings']
        self.assertEqual([i['element'] for i in found], ['h1', 'li', 'p', 'caption', 'td'])
        self.assertEqual([i['ids'] for i in found], [['l000001']] + [['l000002']] * 4)

    def test_identical_cell_findings_are_independent(self):
        self.initialize('甲，，乙 甲，，乙')
        self.edits['render'] = {'l000001': '<table><tr><td>甲，，乙</td><td>甲，，乙</td></tr></table>'}
        self.build()
        hits = self.review('proof')['findings']
        self.assertEqual(len({hit['fingerprint'] for hit in hits}), 2)

    def test_proof_rejects_invalid_or_foreign_decisions(self):
        self.initialize('测试，，重复。')
        self.build()
        first = self.review('first')
        key = first['findings'][0]['fingerprint']
        data = {'source_sha256': first['source_sha256'],
                'decisions': [{'fingerprint': key, 'status':'needs-edit', 'evidence':'  '}]}
        path = self.project/'config/proof-decisions.json'
        tool.save(path, data)
        with self.assertRaisesRegex(ValueError, 'evidence'):
            self.review('invalid')
        data['source_sha256'] = 'other'
        tool.save(path, data)
        with self.assertRaisesRegex(ValueError, 'different source'):
            self.review('foreign')

    def test_missing_or_altered_inputs_rejected(self):
        self.initialize('Chapter 1\nThe sky is clear.')
        with self.assertRaisesRegex(ValueError, 'Run build'):
            self.review('before')
        self.build()
        for name in ['config/edits.json','work/draft.epub','work/transcript.json','source/input.txt']:
            path = self.project/name
            original = path.read_bytes()
            path.write_bytes(original+b' ')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'stale|hash changed'):
                self.review('after')
            path.write_bytes(original)

    def test_page_image_coordinates_and_low_confidence(self):
        from PIL import Image
        self.initialize('Placeholder')
        raw = {'mode': 'scan-ocr', 'pages': [{'number': 1, 'width': 300, 'height': 400, 'method': 'ocr'}],
               'units': [{'page': 1, 'id': 'p0001-t0001', 'kind': 'text', 'text': 'SaW',
                          'method': 'ocr', 'confidence': 55, 'bbox':[22,30,200,55]}]}
        def extract(project, cfg):
            tool.save(project/'work/extraction.json', raw)
            tool.save(project/'config/extraction-lock.json', {})
            return raw
        with mock.patch.object(tool, 'extract', side_effect=extract), mock.patch(
                'scripts.proof.page_image', side_effect=lambda *a, **k: Image.new('RGB',(600,800),'white')):
            self.build()
            first = self.review('before', sample=0)
            self.assertEqual(first['findings'][0]['rule'], 'low-confidence')
            self.assertTrue((self.root/'before/source-1.png').is_file())
            self.assertIn('[22, 30, 200, 55]', (self.root/'before/index.html').read_text())
            self.edits['corrections'] = [{'id': 'p0001-t0001', 'original': 'SaW', 'replacement': 'saw',
                                          'reason': 'case', 'evidence': 'synthetic scan, line one'}]
            self.build()
            self.assertEqual(self.review('after')['findings'], [])
            self.assertEqual(tool.load(self.project/'reports/review-queue.json')['remaining'], 2)

    def test_browser_output_bound_to_epub_without_visual_acceptance(self):
        self.initialize('Chapter 1\nThe sky is clear.')
        epub = self.build()
        before = (self.project/'reports/visual-review.json').read_bytes()
        metrics = {'browser':'Test stub', 'cases':[{'errors':['Clipped table']}], 'failures':[0],
                   'navigation_clicks':1,'note_round_trips':0}
        def browser(cmd, **kwargs):
            settings = json.loads(kwargs['input'])
            self.assertTrue((Path(settings['root'])/settings['nav']).is_file())
            self.assertEqual(settings['limit'], 0)
            return mock.Mock(returncode=0, stdout=json.dumps(metrics))
        with mock.patch('scripts.layout.subprocess.run', side_effect=browser):
            result = check_layout(epub, self.root/'layout', 0)
        self.assertEqual(result['status'], 'fail')
        self.assertFalse(result['reader_certification'])
        self.assertEqual(result['epub_sha256'], tool.digest(epub))
        self.assertEqual((self.project/'reports/visual-review.json').read_bytes(), before)
        with self.assertRaisesRegex(ValueError,'empty'):
            check_layout(epub, self.root/'layout')
        with self.assertRaisesRegex(ValueError,'nonnegative'):
            check_layout(epub, self.root/'layout2', -1)
        with mock.patch('scripts.layout.subprocess.run', side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError,'Playwright'):
                check_layout(epub, self.root/'layout2')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is optional')
    def test_layout_browser_override_is_explicit(self):
        runner = Path(tool.__file__).with_name('layout.cjs')
        module = self.root / 'node_modules' / 'playwright'
        module.mkdir(parents=True)
        (module / 'index.js').write_text(
            'exports.chromium = {launch(options) {throw Error(JSON.stringify(options))}}',
            encoding='utf-8')
        env = os.environ.copy()
        for executable in ['', str(self.root / 'trusted browser'), './relative']:
            with self.subTest(executable=executable):
                env['INTOEPUB_CHROMIUM_EXECUTABLE'] = executable
                result = subprocess.run(['node', str(runner)], cwd=self.root,
                                        input='{}', capture_output=True, text=True, env=env)
                self.assertNotEqual(result.returncode, 0)
                if executable == './relative':
                    self.assertIn('absolute path', result.stderr)
                else:
                    expected = {'headless': True}
                    if executable:
                        expected['executablePath'] = executable
                    self.assertEqual(json.loads(result.stderr), expected)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is optional')
    def test_browser_runner_syntax(self):
        subprocess.run(['node', '--check', str(Path(tool.__file__).with_name('layout.cjs'))], check=True)


if __name__ == '__main__':
    unittest.main()
