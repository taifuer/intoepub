"""Create and refine independent EPUB projects from TXT, DOCX, PDF and scanned images."""
import argparse
from collections import defaultdict
import copy
import datetime as dt
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from . import package_epub, release_book
    from .docx_source import MIME as DOCX_MIME
    from .proof import proof, snapshot, check_decisions
    from .layout import check_layout
    from .reading_checks import inspect_epub
    from .reading_flow import PROFILES, append_paragraph, heading_level, stylesheet, text_key
    from .raster_cover import cover_png
    from .source_adapters import available_cpus, digest, save, extract, page_image, run
else:
    import package_epub, release_book
    from docx_source import MIME as DOCX_MIME
    from proof import proof, snapshot, check_decisions
    from layout import check_layout
    from reading_checks import inspect_epub
    from reading_flow import PROFILES, append_paragraph, heading_level, stylesheet, text_key
    from raster_cover import cover_png
    from source_adapters import available_cpus, digest, save, extract, page_image, run

NS = 'http://www.w3.org/1999/xhtml'
EPUB = 'http://www.idpf.org/2007/ops'


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def compact(text):
    return re.sub(r'\s+', '', text)


def fragment_text(value):
    root = ET.fromstring(f'<div xmlns="{NS}" xmlns:epub="{EPUB}">{value}</div>')
    def walk(node):
        if 'backlink' in node.get(f'{{{EPUB}}}type', '').split() or node.get('role') == 'doc-backlink':
            return ''
        value = (node.text or '') + ''.join(walk(c) + (c.tail or '') for c in node)
        if node.tag.rsplit('}', 1)[-1] in {'br', 'p', 'div', 'td', 'th', 'li', 'tr', 'caption'}:
            return ' ' + value + ' '
        return value
    return walk(root).strip()


def issue(identifier, description, evidence):
    fingerprint = hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {'id': identifier, 'description': description, 'fingerprint': fingerprint, 'status': 'pending'}


def init_project(args):
    project, source = args.project.resolve(), args.input.resolve()
    if not source.is_file() or source.suffix.lower() not in {'.txt', '.docx', '.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff'}:
        raise ValueError('Input must be a TXT, DOCX, PDF, PNG, JPEG or TIFF file')
    if project.exists() and any(project.iterdir()):
        raise ValueError('Project directory must be empty; existing projects are never overwritten')
    if not 1 <= args.jobs <= available_cpus():
        raise ValueError('--jobs must be between 1 and the available logical CPU count')
    if not 72 <= args.dpi <= 600:
        raise ValueError('--dpi must be between 72 and 600')
    title = args.title.strip()
    if not title:
        raise ValueError('Title cannot be empty')
    author = args.author.strip()
    from PIL import Image
    cover_data = None
    if args.cover:
        with Image.open(args.cover) as image:
            if image.format not in ('PNG', 'JPEG') or args.cover.suffix.lower() not in ('.png', '.jpg', '.jpeg'):
                raise ValueError('Cover must be a genuine JPG or PNG file')
            image.verify()
        cover_data = args.cover.read_bytes()
    else:
        cover_data = cover_png(title, author, args.font)
    for folder in ('source', 'config', 'assets', 'work', 'reports', 'dist'):
        (project / folder).mkdir(parents=True, exist_ok=True)
    destination = project / 'source' / ('input' + source.suffix.lower())
    shutil.copyfile(source, destination)
    cover = 'cover' + (args.cover.suffix.lower() if args.cover else '.png')
    (project / 'assets' / cover).write_bytes(cover_data)
    book_id = re.sub('[^a-z0-9-]+', '-', project.name.lower()).strip('-') or 'book'
    cfg = {'schema_version': 1, 'book_id': book_id, 'title': title, 'author': author,
           'language': args.language, 'description': args.description, 'source': str(destination.relative_to(project)),
           'source_name': source.name, 'source_sha256': digest(destination), 'encoding': args.encoding,
           'mode': args.mode, 'ocr_language': args.ocr_language, 'dpi': args.dpi, 'jobs': args.jobs,
           'profile': args.profile, 'txt_paragraphs': args.txt_paragraphs, 'target_reader': args.reader, 'cover': cover,
           'cover_sha256': digest(project / 'assets' / cover), 'release_level': 'reading',
           'modified': dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')}
    save(project / 'config/project.json', cfg)
    save(project / 'config/edits.json', {'corrections': [], 'exclude': [], 'regions': [], 'headings': {},
                                       'order': [], 'paragraphs': {}, 'roles': {}, 'render': {}, 'image_descriptions': {}, 'reviewed_issues': []})
    visual = {'schema_version': 1, 'book_id': book_id, 'status': 'incomplete', 'artifact_sha256': '',
              'viewport_matrix': [{'width_css_px': width, 'font_scale_percent': size, 'theme': theme, 'status': 'pending'}
                                  for width in (320, 430) for size in (80, 100, 160) for theme in ('light', 'dark')],
              'coverage': {key: 'pending' for key in ('navigation', 'chapter_boundaries', 'all_layouts', 'images_tables', 'notes', 'text_selection')},
              'reader_tests': [{'reader': args.reader, 'platform': '', 'import': 'pending', 'navigation': 'pending',
                                'font_and_theme': 'pending', 'search_copy': 'pending', 'evidence': []}],
              'issues': [], 'full_source_proofread': {'completed': False},
              'high_risk_second_pass': {'completed': False}, 'reviewer': '', 'reviewed_at': ''}
    save(project / 'reports/visual-review.json', visual)
    (project / 'README.md').write_text(
        f'# {title}\n\n'
        '把此目录交给使用 IntoEPUB 的 Agent 即可继续校订。保留原稿和 `config/edits.json` 中的编辑记录。\n\n'
        '检查 `reports/review-queue.json` 和 `reports/content-audit.json` 后再判断交付状态。\n\n'
        '- 草稿 `work/draft.epub`\n- 候选书 `work/candidate.epub`\n'
        f'- 验收通过后生成 `dist/{book_id}.epub`\n', encoding='utf-8')
    return {'status': 'initialized', 'project': str(project)}


def page_reviews(cfg, raw, units, edits):
    """Hash page-local evidence and reading-order boundaries in a single pass."""
    original, retained, decisions = defaultdict(list), defaultdict(list), defaultdict(list)
    pages = {}
    for u in raw['units']:
        original[u['page']].append(u)
        pages[u['id']] = u['page']
    for i, region in enumerate(edits['regions'], 1):
        pages[f'region-{i:04}'] = region['page']
        decisions[region['page']].append(region)
    for field in ('exclude', 'corrections'):
        for item in edits[field]:
            decisions[pages[item['id']]].append((field, item))
    previous = None
    for u in units:
        uid, page = u['id'], u['page']
        retained[page].append(u)
        for field in ('headings', 'roles', 'paragraphs', 'render', 'image_descriptions'):
            if uid in edits.get(field, {}):
                decisions[page].append((field, uid, edits[field][uid]))
        if previous and previous['page'] != page:
            join = edits['paragraphs'].get(uid) in ('join', 'join-space')
            edge = (previous['id'], uid, edits['paragraphs'].get(uid))
            if join:
                edge += (previous.get('text'), u.get('text'), edits['roles'].get(previous['id']))
            decisions[previous['page']].append(edge)
            decisions[page].append(edge)
        previous = u
    for spec in raw['pages']:
        page = spec['number']
        evidence = {'source': cfg['source_sha256'], 'page': spec, 'profile': cfg['profile'],
                    'original': original[page], 'retained': retained[page], 'edits': decisions[page]}
        layout = issue(f'layout-page-{page}', 'Check reading order, headers, footers, figures and vector/table content against the page', evidence)
        yield layout
        if spec['method'] == 'ocr':
            yield issue(f'ocr-page-{page}', 'Proofread OCR text against the page, including low-confidence words',
                        {'task': 'ocr', 'page_fingerprint': layout['fingerprint']})


def assemble(project):
    cfg = load(project / 'config/project.json'); edits = load(project / 'config/edits.json')
    if cfg['profile'] not in PROFILES or cfg['txt_paragraphs'] not in ('auto', 'lines', 'blank'):
        raise ValueError('Invalid profile or txt_paragraphs setting')
    forbidden = cfg.get('forbidden_phrases', [])
    if not isinstance(forbidden, list) or not all(isinstance(s, str) and s.strip() for s in forbidden):
        raise ValueError('forbidden_phrases must be a list of non-empty strings')
    if digest(project / 'assets' / cfg['cover']) != cfg['cover_sha256']:
        raise ValueError('Cover changed; explicitly review it and update cover_sha256')
    raw = extract(project, cfg)
    units = copy.deepcopy(raw['units']); issues = []; removals = []
    pages = {p['number']: p for p in raw['pages']}
    for i, region in enumerate(edits['regions'], 1):
        page = pages.get(region['page'])
        if not page or region['kind'] not in ('image', 'table', 'exclude') or not region.get('reason'):
            raise ValueError('Regions need a valid page, kind (image/table/exclude), bbox and reason')
        box = region['bbox']
        if len(box) != 4 or not 0 <= box[0] < box[2] <= page['width'] or not 0 <= box[1] < box[3] <= page['height']:
            raise ValueError('Region bbox must stay inside the source page')
        kept, removed = [], []
        for u in units:
            b = u.get('bbox')
            inside = b and u['page'] == region['page'] and box[0] <= (b[0]+b[2])/2 <= box[2] and box[1] <= (b[1]+b[3])/2 <= box[3]
            (removed if inside else kept).append(u)
        units = kept
        removals.extend({'id': u['id'], 'text': u.get('text', ''), 'reason': region['reason'], 'region': i} for u in removed)
        if region['kind'] != 'exclude':
            image = page_image(project, cfg, region['page'])
            sx, sy = image.width / page['width'], image.height / page['height']
            crop = image.crop((round(box[0]*sx), round(box[1]*sy), round(box[2]*sx), round(box[3]*sy)))
            name = f'region-{i:04}.png'; crop.save(project / 'assets' / name)
            units.append({'id': f'region-{i:04}', 'kind': 'image', 'page': region['page'], 'bbox': box,
                          'src': name, 'alt': region.get('alt', ''), 'caption': region.get('caption', '')})
    if raw['pages']:
        units.sort(key=lambda u: (u['page'], u.get('bbox', [0, 0])[1], u.get('bbox', [0, 0])[0], u['id']))
    by_id = {u['id']: u for u in units}
    excluded = set()
    for item in edits['exclude']:
        if item['id'] not in by_id or item['id'] in excluded or not item.get('reason'):
            raise ValueError('Exclusions must identify an existing unit once and include a reason')
        excluded.add(item['id']); u = by_id[item['id']]
        removals.append({'id': u['id'], 'text': u.get('text', ''), 'reason': item['reason']})
    units = [u for u in units if u['id'] not in excluded]
    by_id = {u['id']: u for u in units}
    for change in edits['corrections']:
        unit = by_id.get(change['id'])
        if (not unit or unit['kind'] != 'text' or unit['text'] != change['original']
                or not isinstance(change.get('replacement'), str) or not change['replacement'].strip()
                or not change.get('reason') or not change.get('evidence')):
            raise ValueError('Corrections require an exact current unit text, reason and evidence')
        if ('inline' in unit or 'markup' in unit) and unit['id'] not in edits['render']:
            raise ValueError('Supply matching render markup when correcting formatted DOCX content: ' + unit['id'])
        unit['text'] = change['replacement']
    if edits['order']:
        if len(edits['order']) != len(units) or set(edits['order']) != set(by_id):
            raise ValueError('order must contain each retained unit exactly once')
        units = [by_id[uid] for uid in edits['order']]
    for key in ('headings', 'render', 'roles', 'paragraphs', 'image_descriptions'):
        kind = 'image' if key == 'image_descriptions' else 'text'
        if any(uid not in by_id or by_id[uid]['kind'] != kind for uid in edits.get(key, {})):
            raise ValueError(f'{key} requires retained {kind} units')
    for u in units:
        if u['kind'] == 'image':
            description = edits['image_descriptions'].get(u['id'], {})
            if set(description) - {'alt', 'caption'}:
                raise ValueError('image_descriptions supports only alt and caption')
            u.update(description)
            if not u.get('alt', '').strip():
                issues.append(issue('alt-' + u['id'], 'Describe this figure/table after inspecting it', {'unit': u, 'sha256': digest(project/'assets'/u['src'])}))
        elif '\ufffd' in u['text'] or any(0xe000 <= ord(c) <= 0xf8ff for c in u['text']):
            issues.append(issue('unicode-' + u['id'], 'Correct damaged or private-use text with source evidence', u))
    if raw['pages']:
        issues[:0] = page_reviews(cfg, raw, units, edits)
    reviewed = {item['id']: item for item in edits['reviewed_issues']}
    for item in issues:
        decision = reviewed.get(item['id'], {})
        # Missing alternatives and damaged Unicode require actual repairs, not acknowledgement.
        if not item['id'].startswith(('alt-', 'unicode-')) and decision.get('fingerprint') == item['fingerprint'] and decision.get('status') == 'accepted' and decision.get('evidence'):
            item.update(status='resolved', evidence=decision['evidence'])
    author = cfg['author'].strip()
    metadata = {'title': cfg['title'], 'creators': [author] if author else [], 'language': cfg['language'],
                'identifier': 'urn:uuid:' + str(uuid.uuid5(uuid.NAMESPACE_URL, cfg['source_sha256'] + cfg['title'])),
                'modified': cfg['modified'], 'source': cfg['source_name'], 'access_modes': ['textual', 'visual'],
                'access_modes_sufficient': ['textual,visual'] if any(u['kind']=='image' for u in units) else ['textual'],
                'accessibility_features': ['tableOfContents', 'structuralNavigation'],
                'accessibility_hazards': ['none'], 'accessibility_summary': 'Reflowable text; figures and source fidelity are checked in the project review reports.'}
    if cfg.get('description'):
        metadata['description'] = cfg['description']
    for key in ('publisher', 'date', 'rights', 'subjects'):
        if cfg.get(key):
            metadata[key] = cfg[key]
    chapters = []; current = None; seen_pages = set(); nav_stack = []
    def chapter(title):
        item = {'id': f'ch-{len(chapters)+1:04}', 'title': title, 'kind': 'bodymatter chapter', 'blocks': []}
        chapters.append(item)
        return item
    for u in units:
        uid = u['id']; text = u.get('text', '')
        level = edits['headings'].get(uid)
        styled = uid in edits['roles'] or uid in edits['paragraphs']
        rendered = uid in edits['render'] or 'markup' in u
        automatic = u['heading_level'] if 'heading_level' in u else heading_level(text)
        if uid not in edits['headings']:
            if edits['paragraphs'].get(uid) in ('join', 'join-space') and automatic:
                raise ValueError('Disable automatic heading detection before joining a title: ' + uid)
            level = 0 if styled or rendered else automatic
        if type(level) is not int or not 0 <= level <= 6:
            raise ValueError('Heading levels must be integers 0–6; 0 disables automatic detection')
        if (level and (styled or rendered)) or (styled and rendered):
            raise ValueError('Conflicting heading, render or paragraph instructions: ' + uid)
        if current is None or level == 1:
            current = chapter(text if level == 1 else ('正文' if cfg['language'].startswith('zh') else 'Text'))
            nav_stack = []
        blocks = current['blocks']
        page_start = bool(u['page'] and u['page'] not in seen_pages)
        if page_start:
            seen_pages.add(u['page'])
        if u['kind'] == 'text' and not rendered and not level:
            append_paragraph(blocks, u, cfg, edits, page_start)
            continue
        if page_start:
            blocks.append({'type': 'pagebreak', 'id': f'page-{u["page"]}', 'page': u['page']})
        if u['kind'] == 'image':
            block = {'type': 'image', 'id': uid, 'src': u['src'], 'alt': u.get('alt', ''), 'caption': u.get('caption', '')}
        elif rendered:
            markup = edits['render'].get(uid, u.get('markup'))
            if text_key(fragment_text(markup)) != text_key(text):
                raise ValueError('Semantic markup must preserve corrected text: ' + uid)
            block = {'type': 'raw_html', 'html': f'<div id="{uid}">{markup}</div>'}
        else:
            block = {'type': 'heading', 'level': level, 'id': uid, 'text': text}
            if level > 1:
                while nav_stack and nav_stack[-1][0] >= level:
                    nav_stack.pop()
                entry = {'title': text, 'id': uid}
                parent = nav_stack[-1][1].setdefault('children', []) if nav_stack else current.setdefault('nav_children', [])
                parent.append(entry)
                nav_stack.append((level, entry))
        blocks.append(block)
    for ch in chapters:
        for block in ch['blocks']:
            block.pop('_last_unit', None)
            block.pop('_line_left', None)
    if not chapters:
        raise ValueError('No content remains after exclusions')
    cover_alt = cfg['title'] + (' — ' + author if author else '')
    model = {'schema_version': 1, 'metadata': metadata, 'cover': {'src': cfg['cover'], 'alt': cover_alt},
             'chapters': chapters, 'css': stylesheet(cfg)}
    return model, units, removals, issues, raw


def audit(project, epub=None):
    expected, units, removed, issues, raw = assemble(project)
    actual = load(project / 'work/book.json')
    errors = []
    warnings = []
    if actual != expected:
        errors.append('book.json differs from reproducible source/configuration build')
    pending = [i for i in issues if i['status'] != 'resolved']
    errors.extend(i['id'] + ': ' + i['description'] for i in pending)
    decisions = project / 'config/proof-decisions.json'
    unresolved, stale = {}, []
    if decisions.exists() and not epub:
        epub = project / 'work/draft.epub'
    if epub:
        epub = Path(epub)
        reading = inspect_epub(epub)
        save(project / 'reports/reading-checks.json', reading)
        errors.extend(reading['errors'])
        warnings = list(reading['warnings'])
        if decisions.exists() and not reading['errors']:
            source_id = load(project / 'config/project.json')['source_sha256']
            transcript = {'units': units, 'excluded': removed}
            unresolved, stale = check_decisions(project, epub, reading, source_id, raw, transcript)
            errors.extend('Proof needs-edit: ' + ', '.join(ids) for ids in unresolved.values())
            warnings.extend({'rule': 'stale-proof-decision', 'fingerprint': key} for key in stale)
        with tempfile.TemporaryDirectory(prefix='intoepub-audit-') as temporary:
            reference, _ = package_epub.build_epub(project/'work/book.json', project/'assets', Path(temporary)/'expected.epub')
            with zipfile.ZipFile(reference) as baseline, zipfile.ZipFile(epub) as supplied:
                if sorted(baseline.namelist()) != sorted(supplied.namelist()):
                    errors.append('EPUB entries differ from reproducible build')
                for name in set(baseline.namelist()) & set(supplied.namelist()):
                    if baseline.read(name) != supplied.read(name):
                        errors.append('EPUB resource differs from reproducible build: ' + name)
        with zipfile.ZipFile(epub) as archive:
            nodes = {}
            for name in archive.namelist():
                if name.startswith('EPUB/text/chapter-') and name.endswith('.xhtml'):
                    root = ET.fromstring(archive.read(name))
                    for node in root.iter():
                        uid = node.get('id')
                        if uid:
                            if uid in nodes:
                                errors.append('Duplicate EPUB anchor: ' + uid)
                            nodes[uid] = node
            for unit in units:
                node = nodes.get(unit['id'])
                if node is None:
                    errors.append('Missing source unit in EPUB: ' + unit['id'])
                elif unit['kind'] == 'text':
                    value = fragment_text(ET.tostring(node, encoding='unicode'))
                    if text_key(value) != text_key(unit['text']):
                        errors.append('EPUB text changed: ' + unit['id'])
    report = {'schema_version': 1, 'ok': not errors, 'status': 'pass' if not errors else 'fail', 'errors': errors,
              'warnings': warnings, 'stats': {'source_units': len(raw['units']), 'retained_units': len(units),
              'accounted_exclusions': len(removed), 'unresolved_review_items': len(pending), 'needs_edit': len(unresolved),
              'stale_decisions': len(stale),
              'source_characters': sum(len(compact(u.get('text',''))) for u in raw['units']),
              'approved_characters': sum(len(compact(u.get('text',''))) for u in units)},
              'evidence': {'source_sha256': load(project/'config/project.json')['source_sha256'],
                           'epub_sha256': digest(epub) if epub else None, 'edits': 'config/edits.json', 'full_page_proofread': False}}
    save(project / 'reports/content-audit.json', report)
    return report


def build(project):
    model, units, removed, issues, raw = assemble(project)
    cfg = load(project / 'config/project.json')
    save(project / 'work/book.json', model)
    save(project / 'work/transcript.json', {'units': units, 'excluded': removed})
    save(project / 'reports/review-queue.json', {'issues': issues, 'remaining': sum(i['status'] != 'resolved' for i in issues)})
    media = {'.pdf': 'application/pdf', '.txt': 'text/plain', '.docx': DOCX_MIME,
             '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.tif': 'image/tiff', '.tiff': 'image/tiff'}
    source = {'id': 'primary', 'path': cfg['source'], 'sha256': cfg['source_sha256'], 'role': 'text_authority',
              'media_type': media[Path(cfg['source']).suffix], 'physical_pages': len(raw['pages'])}
    save(project / 'config/sources.json', {'schema_version': 1, 'book_id': cfg['book_id'], 'source_mode': raw['mode'], 'has_ocr': any(p['method']=='ocr' for p in raw['pages']),
         'status': 'pass', 'sources': [source], 'page_disposition': {'pages': raw['pages'], 'excluded_units': removed}})
    acceptance = {'schema_version': 1, 'book_id': cfg['book_id'], 'book': 'work/book.json', 'assets': 'assets',
                  'candidate': 'work/candidate.epub', 'output': 'dist/' + cfg['book_id'] + '.epub',
                  'report': 'reports/acceptance.json', 'release_level': cfg['release_level'],
                  'metadata': model['metadata'], 'requirements': {'require_raster_cover': True, 'require_accessibility_metadata': True},
                  'expected': {'chapter_ids': [c['id'] for c in model['chapters']],
                               'forbidden_phrases': cfg.get('forbidden_phrases', [])},
                  'content_audit': {'report': 'reports/content-audit.json', 'required': True, 'builtin': 'intoepub'},
                  'visual_review': {'report': 'reports/visual-review.json', 'required': True, 'target_reader': cfg['target_reader'], 'require_evidence': True}}
    save(project / 'config/acceptance.json', acceptance)
    # Drafts may have explicit review issues; they cannot be promoted by this command.
    target, package = package_epub.build_epub(project/'work/book.json', project/'assets', project/'work/draft.epub')
    report = audit(project, target)
    save(project / 'work/proof-inputs.json', snapshot(project))
    return {'status': 'draft', 'artifact': str(target), 'package': package,
            'review_remaining': report['stats']['unresolved_review_items'] + report['stats']['needs_edit'], 'content_audit': report['status'],
            'reading_warnings': len(report['warnings'])}


def doctor():
    return {'python': sys.version.split()[0], 'python_supported': sys.version_info >= (3, 10),
            'available_cpus': available_cpus(), 'modules': {'Pillow': bool(importlib.util.find_spec('PIL'))},
            'commands': {k: shutil.which(k) for k in ('pdftohtml', 'pdftoppm', 'tesseract', 'java', 'epubcheck', 'fc-match')},
            'epubcheck_jar': str(release_book._resolve_epubcheck_jar(None) or ''),
            'ocr_languages': run(['tesseract', '--list-langs']).decode(errors='replace').splitlines()[1:] if shutil.which('tesseract') else []}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('doctor')
    check = commands.add_parser('inspect', help='Check an IntoEPUB book without changing the file')
    check.add_argument('epub', type=Path)
    check.add_argument('--max-bytes', type=int, help='Fail if the complete EPUB exceeds this byte count')
    check.add_argument('--warn-utf16', type=int, default=100_000, help='Advisory XHTML size in UTF-16 units')
    compare = commands.add_parser('proof', help='Compare source pages with the current draft offline')
    compare.add_argument('--project', required=True, type=Path)
    compare.add_argument('--output', required=True, type=Path)
    compare.add_argument('--sample', type=int, help='Draw this many stratified pages, plus risk pages')
    compare.add_argument('--seed', type=int, default=0)
    compare.add_argument('--pages', help='Additional pages or TXT/DOCX groups, e.g. 1,3-5')
    compare.add_argument('--exclude-from', type=Path, action='append', default=[],
                         help='Exclude prior selections from the random draw only')
    layout = commands.add_parser('layout', help='Test EPUB layout and links in Chromium via Playwright')
    layout.add_argument('epub', type=Path)
    layout.add_argument('--output', required=True, type=Path)
    layout.add_argument('--link-limit', type=int, default=12, help='Clicks per link type, 0 for all')
    p = commands.add_parser('init'); p.add_argument('input', type=Path); p.add_argument('--project', type=Path, required=True)
    p.add_argument('--title', required=True)
    p.add_argument('--author', default='', help='Verified byline. Omit for unsigned documents.')
    p.add_argument('--language', default='zh-CN')
    p.add_argument('--description', default=''); p.add_argument('--encoding'); p.add_argument('--mode', choices=('auto','native','ocr'), default='auto')
    p.add_argument('--ocr-language', default='chi_sim+eng'); p.add_argument('--dpi', type=int, default=200)
    p.add_argument('--jobs', type=int, default=1); p.add_argument('--cover', type=Path); p.add_argument('--font')
    p.add_argument('--txt-paragraphs', choices=('auto', 'lines', 'blank'), default='auto')
    p.add_argument('--profile', choices=PROFILES, default='prose'); p.add_argument('--reader', default='standard-epub')
    for name in ('build', 'audit', 'candidate', 'release', 'render-page'):
        p = commands.add_parser(name); p.add_argument('--project', type=Path, required=True)
        if name == 'audit': p.add_argument('--epub', type=Path)
        if name in ('candidate', 'release'): p.add_argument('--epubcheck-jar', type=Path)
        if name == 'render-page': p.add_argument('--page', type=int, required=True); p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'doctor': result = doctor()
        elif args.command == 'proof':
            result = proof(args.project.resolve(), args.output.resolve(), args.sample, args.seed,
                           args.pages, args.exclude_from)
        elif args.command == 'layout':
            result = check_layout(args.epub.resolve(), args.output.resolve(), args.link_limit)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result['status'] == 'pass' else 2
        elif args.command == 'inspect':
            result = inspect_epub(args.epub, args.warn_utf16, max_bytes=args.max_bytes)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if result['errors'] else 0
        elif args.command == 'init': result = init_project(args)
        else:
            project = args.project.resolve()
            if args.command == 'build': result = build(project)
            elif args.command == 'audit':
                result = audit(project, args.epub)
                print(json.dumps(result, ensure_ascii=False, indent=2)); return 0 if result['ok'] else 2
            elif args.command == 'render-page':
                cfg = load(project/'config/project.json'); data = extract(project, cfg)
                if args.page not in {p['number'] for p in data['pages']}: raise ValueError('Page outside source range')
                args.output.parent.mkdir(parents=True, exist_ok=True)
                page_image(project, cfg, args.page).save(args.output)
                result = {'status': 'rendered', 'path': str(args.output)}
            else:
                report = audit(project)
                if not report['ok']:
                    print(json.dumps(report, ensure_ascii=False, indent=2)); return 2
                ns = argparse.Namespace(book_dir=project, acceptance=None, sources=None, report=None,
                                        mode=args.command, epubcheck_jar=args.epubcheck_jar)
                result, code = release_book.release(ns)
                if code == 0:
                    ep = project / ('work/candidate.epub' if args.command == 'candidate' else 'dist/' + load(project/'config/project.json')['book_id'] + '.epub')
                    verification = audit(project, ep)
                    if not verification['ok']: raise ValueError('Post-package source-text verification failed')
                print(json.dumps(result, ensure_ascii=False, indent=2)); return code
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    except (ValueError, OSError, ET.ParseError, ImportError, zipfile.BadZipFile,
            package_epub.PackagingError, release_book.ReleaseError) as exc:
        print(json.dumps({'status': 'fail', 'error': str(exc)}, ensure_ascii=False)); return 2
