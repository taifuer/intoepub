#!/usr/bin/env python3
"""Test and package the standalone IntoEPUB Skill."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ('intoepub', 'audit_book.py', 'package_epub.py', 'release_book.py', 'raster_cover.py',
           'docx_source.py', 'source_adapters.py', 'reading_flow.py', 'reading_checks.py', 'cli.py', 'preview_epub.py',
           'proof.py', 'layout.py')
RESOURCES = ('proof.html', 'layout.cjs')
REFERENCES = ('book-schema.md', 'precision-epub-workflow.md', 'source-adapters.md',
              'typography.md', 'slide-books.md', 'custom-adapters.md')
TEMPLATES = ('scripts/build_book.py', 'scripts/audit_content.py',
             'config/corrections.json', 'config/sources.json',
             'config/acceptance.json', 'reports/visual-review.json')


def rewrite(value):
    return value.replace('../../scripts/', 'scripts/').replace('../../docs/', 'references/')


def check_links(root):
    errors = []
    for path in root.rglob('*.md'):
        for target in re.findall(r'\]\(([^)]+)\)', path.read_text(encoding='utf-8')):
            target = target.strip('<>').split('#', 1)[0]
            if not target or re.match(r'[a-zA-Z]+:', target):
                continue
            resolved = (path.parent/target).resolve()
            if not resolved.is_relative_to(root.resolve()) or not resolved.exists():
                errors.append(f'{path.relative_to(root)} -> {target}')
    if errors:
        raise ValueError('Broken or external package links: ' + '; '.join(errors))


def stage_skill(destination):
    destination.mkdir(parents=True)
    source = ROOT/'skills/intoepub'
    (destination/'SKILL.md').write_text(rewrite((source/'SKILL.md').read_text(encoding="utf-8")), encoding='utf-8')
    (destination/'agents').mkdir()
    shutil.copyfile(source/'agents/openai.yaml', destination/'agents/openai.yaml')
    for folder, names, origin in (
        ('scripts', RUNTIME + RESOURCES, ROOT/'scripts'),
        ('references', REFERENCES, ROOT/'docs'),
        ('templates/book', TEMPLATES, ROOT/'templates/book'),
    ):
        for name in names:
            target = destination/folder/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin/name, target)
    for name in ('VERSION', 'requirements.txt', 'LICENSE'):
        shutil.copyfile(ROOT/name, destination/name)
    check_links(destination)
    entry = (destination/'SKILL.md').read_text(encoding="utf-8")
    if not entry.startswith('---\nname: intoepub\ndescription:') or '../../scripts/' in entry:
        raise ValueError('Invalid or non-portable skill entry point')
    for name in RUNTIME:
        compile((destination/'scripts'/name).read_bytes(), name, 'exec')


def zip_tree(root):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(root.rglob('*')):
            if path.is_file():
                info = zipfile.ZipInfo(str(path.relative_to(root.parent)).replace('\\', '/'), (2020, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = (0o100755 if path.name == 'intoepub' else 0o100644) << 16
                archive.writestr(info, path.read_bytes(), compresslevel=9)
    return buffer.getvalue()


def build_skill(output):
    version = (ROOT/'VERSION').read_text(encoding='utf-8').strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('VERSION must use major.minor.patch')
    with tempfile.TemporaryDirectory(prefix='intoepub-dist-') as temporary:
        skill = Path(temporary)/'intoepub'
        stage_skill(skill)
        data = zip_tree(skill)

    output.mkdir(parents=True, exist_ok=True)
    target = output/f'intoepub-skill-{version}.zip'
    temp = target.with_suffix('.tmp')
    temp.write_bytes(data)
    temp.replace(target)
    digest = hashlib.sha256(data).hexdigest()
    (output/'SHA256SUMS').write_text(f'{digest}  {target.name}\n', encoding='utf-8')
    return {'file': target.name, 'size_bytes': len(data), 'sha256': digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT/'dist')
    args = parser.parse_args()
    tests = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'],
                           cwd=ROOT, stdout=sys.stderr)
    if tests.returncode:
        print(json.dumps({'status': 'fail', 'stage': 'regression-tests'}))
        return tests.returncode

    output = args.output_dir.resolve()
    try:
        artifact = build_skill(output)
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'fail', 'error': str(exc)}))
        return 2
    print(json.dumps({'status': 'pass', 'output': str(output), 'artifact': artifact}, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
