"""Optional, offline browser checks for IntoEPUB archives."""
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

if __package__:
    from .preview_epub import preview
    from .reading_checks import inspect_epub, reading_documents
    from .source_adapters import digest, save
else:
    from preview_epub import preview
    from reading_checks import inspect_epub, reading_documents
    from source_adapters import digest, save


def check_layout(epub, output, link_limit=12):
    if link_limit < 0:
        raise ValueError('--link-limit must be nonnegative')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Layout output must be empty')
    report = inspect_epub(epub)
    if report['errors']:
        raise ValueError('EPUB failed structural checks: ' + report['errors'][0])
    with tempfile.TemporaryDirectory(prefix='intoepub-layout-') as tmp:
        directory = Path(tmp)
        preview(epub, directory)
        with zipfile.ZipFile(epub) as archive:
            docs = reading_documents(archive)
        settings = {'root': str(directory / 'book'), 'nav': docs['nav'], 'limit': link_limit,
                    'chapters': docs['chapters'], 'output': str(output)}
        try:
            process = subprocess.run(['node', str(Path(__file__).with_name('layout.cjs'))],
                                     input=json.dumps(settings), text=True, capture_output=True)
        except FileNotFoundError as exc:
            raise ValueError('layout requires Node.js, Playwright and Chromium') from exc
        if process.returncode:
            raise ValueError(process.stderr.strip()[-1500:] or 'Browser checks did not finish')
        result = json.loads(process.stdout)
    if digest(epub) != report['epub_sha256']:
        raise ValueError('EPUB changed during browser checks')
    failed = result['failures'] or result.get('link_error')
    summary = {'status': 'fail' if failed else 'pass', 'epub_sha256': report['epub_sha256'],
               'reader_certification': False, 'documents': len(docs['chapters']),
               'layouts': len(result['cases']), 'failed_layouts': len(result['failures']),
               'image_width_warnings': sum(len(c.get('widthWarnings', [])) for c in result['cases']),
               'navigation_clicks': result['navigation_clicks'], 'note_round_trips': result['note_round_trips']}
    if result.get('link_error'):
        summary['link_error'] = result['link_error']
    save(output / 'layout.json', {'schema_version': 1, **result, **summary})
    return {**summary, 'report': str(output / 'layout.json')}
