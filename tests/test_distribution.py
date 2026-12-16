import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from scripts import build_dist
from scripts.preview_epub import preview


class DistributionTests(unittest.TestCase):
    def test_agent_can_use_checkout_from_a_separate_workspace_without_installing(self):
        root = build_dist.ROOT
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            source = work / 'Morning notes.txt'
            source.write_text('Chapter 1\nOne boat crossed\nthe river.\n\nThen another.\nChapter 2\nDusk.', encoding='utf-8')
            original = source.read_bytes()
            project = work / 'Reading copy'

            def run(*args):
                proc = subprocess.run([sys.executable, '-B', str(root/'scripts/intoepub'), *map(str, args)],
                                      cwd=work, text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                return json.loads(proc.stdout)

            self.assertTrue(run('doctor')['python_supported'])
            run('init', source, '--project', project, '--title', 'Morning notes', '--language', 'en')
            built = run('build', '--project', project)
            self.assertEqual(built['status'], 'draft')
            self.assertEqual(built['content_audit'], 'pass')
            epub = Path(built['artifact'])
            self.assertTrue(epub.is_relative_to(project))
            self.assertEqual(run('inspect', epub)['toc_entries'], 2)
            plan = run('proof', '--project', project, '--output', work/'review')
            self.assertFalse(plan['review_completed'])
            self.assertEqual(source.read_bytes(), original)
            model = json.loads((project/'work/book.json').read_text(encoding='utf-8'))
            self.assertEqual(model['metadata']['creators'], [])
            self.assertEqual(model['cover']['alt'], 'Morning notes')
            with zipfile.ZipFile(epub) as archive:
                opf = ET.fromstring(archive.read('EPUB/package.opf'))
                self.assertEqual(opf.findtext('.//{*}title'), 'Morning notes')
                self.assertIsNone(opf.find('.//{*}creator'))
                self.assertIsNone(ET.fromstring(archive.read('EPUB/toc.ncx')).find('.//{*}docAuthor'))
                body = ET.fromstring(archive.read('EPUB/text/chapter-001.xhtml'))
                self.assertEqual([''.join(p.itertext()) for p in body.findall('.//{*}p')],
                                 ['One boat crossed the river.', 'Then another.'])
            self.assertFalse(list((project/'dist').glob('*.epub')))

    def test_deterministic_skill_works_outside_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = build_dist.build_skill(root/'a')
            self.assertEqual(artifact, build_dist.build_skill(root/'b'))
            version = (build_dist.ROOT/'VERSION').read_text().strip()
            name = f'intoepub-skill-{version}.zip'
            self.assertEqual(artifact['file'], name)
            self.assertEqual({p.name for p in (root/'a').iterdir()}, {name, 'SHA256SUMS'})
            package = root/'a'/name
            self.assertEqual(package.read_bytes(), (root/'b'/name).read_bytes())
            digest = hashlib.sha256(package.read_bytes()).hexdigest()
            self.assertEqual((root/'a/SHA256SUMS').read_text(), f'{digest}  {name}\n')
            with zipfile.ZipFile(package) as archive:
                for member in archive.namelist():
                    self.assertTrue(member.startswith('intoepub/'), member)
                    self.assertNotIn('/books/', member)
                    self.assertNotIn('/.tools/', member)
                    self.assertFalse(member.endswith(('.epub', '.pdf')), member)
                for file in ('LICENSE', 'VERSION'):
                    self.assertEqual(archive.read('intoepub/' + file), (build_dist.ROOT/file).read_bytes())
                archive.extractall(root)
            skill = root/'intoepub'
            self.assertTrue((skill/'templates/book/scripts/build_book.py').is_file())
            instructions = (skill/'SKILL.md').read_text(encoding='utf-8')
            self.assertIn('references/custom-adapters.md', instructions)
            env = os.environ.copy()
            env.pop('PYTHONDONTWRITEBYTECODE', None)
            source = root/'sample.txt'
            source.write_text('Chapter 1\nA portable source.\n', encoding='utf-8')
            guide = skill/'references/slide-books.md'
            self.assertIn('references/slide-books.md', instructions)
            self.assertIn('--max-bytes', guide.read_text(encoding='utf-8'))
            helper = skill/'scripts/intoepub'
            project = root/'book'
            preview_dir = root/'preview'
            before = {str(p.relative_to(skill)): p.read_bytes() for p in skill.rglob('*') if p.is_file()}

            def run(*args):
                result = subprocess.run([sys.executable, str(helper), *map(str, args)], cwd=root, env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)

            self.assertTrue(run('doctor')['python_supported'])
            self.assertTrue((skill/'scripts/layout.cjs').is_file())
            run('init', source, '--project', project, '--title', 'Portable', '--author', 'Example', '--language', 'en')
            built = run('build', '--project', project)
            self.assertEqual(built['content_audit'], 'pass')
            checked = run('inspect', built['artifact'])
            self.assertEqual(checked['errors'], [])
            self.assertEqual(checked['toc_entries'], 1)
            comparison = run('proof', '--project', project, '--output', root/'proof')
            self.assertFalse(comparison['review_completed'])
            self.assertTrue(Path(comparison['index']).is_file())
            self.assertEqual(comparison['findings'], 0)
            config = json.loads((project/'config/acceptance.json').read_text())
            self.assertEqual(config['content_audit']['builtin'], 'intoepub')
            report = preview(Path(built['artifact']), preview_dir)
            self.assertFalse(report['reader_certification'])
            self.assertTrue((preview_dir/'index.html').is_file())
            jar = Path(os.getenv('EPUBCHECK_JAR') or build_dist.ROOT/'.tools/epubcheck/epubcheck.jar')
            if jar.is_file():
                candidate = run('candidate', '--project', project, '--epubcheck-jar', jar)
                self.assertEqual(candidate['status'], 'candidate')
                self.assertEqual(candidate['gates']['visual_review']['status'], 'incomplete')
                self.assertFalse(list((project/'dist').glob('*.epub')))
            after = {str(p.relative_to(skill)): p.read_bytes() for p in skill.rglob('*') if p.is_file()}
            self.assertEqual(before, after)

    def test_source_checkout_has_no_tracked_projects_or_build_outputs(self):
        root = build_dist.ROOT
        if not (root/'.git').exists():
            self.skipTest('Source archive without a Git index')
        ignored = subprocess.check_output(['git', 'ls-files', '--cached', '--ignored',
                                           '--exclude-per-directory=.gitignore'], cwd=root)
        self.assertEqual(ignored, b'', 'Remove local files from the Git index')
        tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split(chr(0))
        for name in filter(None, tracked):
            path = Path(name)
            self.assertFalse({'books', 'dist', 'work', 'generated', '.tools'} & set(path.parts), name)
            if path.parts[:2] != ('templates', 'book'):
                self.assertFalse({'reports', 'config', 'source'} & set(path.parts), name)
            self.assertNotIn(path.suffix.lower(), {'.pdf', '.docx', '.epub', '.zip', '.jpg', '.png', '.tiff'}, name)

    def test_preview_rejects_zip_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); archive = root/'bad.epub'
            with zipfile.ZipFile(archive, 'w') as zipped:
                zipped.writestr('../escape.txt', 'bad')
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                preview(archive, root/'preview')
            self.assertFalse((root/'escape.txt').exists())


if __name__ == '__main__':
    unittest.main()
