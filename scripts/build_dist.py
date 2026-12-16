#!/usr/bin/env python3
"""Test and build deterministic, self-contained IntoEPUB skill/plugin ZIPs."""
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
              'typography.md', 'slide-books.md', 'distribution.md')
TEMPLATES = ('README.md', 'scripts/build_book.py', 'scripts/audit_content.py',
             'source/README.md', 'config/corrections.json', 'config/sources.json',
             'config/acceptance.json', 'reports/visual-review.json', 'assets/README.md')


def rewrite(value):
    return value.replace('../../scripts/', 'scripts/').replace('../../docs/', 'references/').replace('../../templates/', 'templates/')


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
    for folder, names, origin in [('scripts', RUNTIME + RESOURCES, ROOT/'scripts'), ('references', REFERENCES, ROOT/'docs'), ('templates/book', TEMPLATES, ROOT/'templates/book')]:
        for name in names:
            target = destination/folder/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin/name, target)
            if folder == 'templates/book' and target.suffix == '.md':
                target.write_text(target.read_text(encoding="utf-8").replace('../../docs/', '../../references/'), encoding='utf-8')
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


def build_archives(output):
    """Low-level builder for regression tests; the CLI runs tests first."""
    version = (ROOT/'VERSION').read_text(encoding="utf-8").strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('VERSION must use major.minor.patch')
    manifest = json.loads((ROOT/'plugin/intoepub/.codex-plugin/plugin.json').read_text(encoding="utf-8"))
    if manifest.get('name') != 'intoepub' or manifest.get('version') != version or manifest.get('skills') != './skills/':
        raise ValueError('Plugin name, version or skill path differs from distribution contract')
    for field in ('displayName', 'shortDescription', 'longDescription', 'developerName'):
        if not isinstance(manifest.get('interface', {}).get(field), str) or not manifest['interface'][field].strip():
            raise ValueError('Plugin interface field is required: ' + field)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='intoepub-dist-') as temporary:
        skill = Path(temporary)/'skill/intoepub'; stage_skill(skill)
        plugin = Path(temporary)/'plugin/intoepub'
        (plugin/'.codex-plugin').mkdir(parents=True)
        (plugin/'.codex-plugin/plugin.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        shutil.copyfile(ROOT/'LICENSE', plugin/'LICENSE')
        shutil.copytree(skill, plugin/'skills/intoepub')
        artifacts = []
        for kind, tree in [('skill', skill), ('plugin', plugin)]:
            data = zip_tree(tree); name = f'intoepub-{kind}-{version}.zip'
            target = output/name; temporary_path = target.with_suffix('.tmp')
            temporary_path.write_bytes(data); temporary_path.replace(target)
            artifacts.append({'file': name, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (output/'SHA256SUMS').write_text(''.join(f'{a["sha256"]}  {a["file"]}\n' for a in artifacts), encoding='utf-8')
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT/'dist')
    args = parser.parse_args()
    result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], cwd=ROOT, text=True, capture_output=True)
    diagnostic = result.stdout + result.stderr
    sys.stderr.write(diagnostic)
    if result.returncode:
        print(json.dumps({'status': 'fail', 'stage': 'regression-tests'})); return result.returncode
    try:
        artifacts = build_archives(args.output_dir.resolve())
        doctor = subprocess.run([sys.executable, str(ROOT/'scripts/intoepub'), 'doctor'], text=True, capture_output=True)
        report = {'status': 'pass', 'version': (ROOT/'VERSION').read_text(encoding="utf-8").strip(), 'artifacts': artifacts,
                  'tests': {'exit_code': result.returncode, 'output': diagnostic},
                  'environment': json.loads(doctor.stdout) if doctor.returncode == 0 else {'error': doctor.stderr or doctor.stdout},
                  'package_checks': ['allowlisted files only', 'self-contained Markdown links', 'compiled runtime modules', 'manifest identity and version']}
        (args.output_dir/'build-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps({'status': 'pass', 'output': str(args.output_dir.resolve()), 'artifacts': artifacts}, indent=2)); return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'fail', 'error': str(exc)})); return 2


if __name__ == '__main__':
    sys.exit(main())
