"""Build an offline, source-aligned proofreading view without modifying a draft."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .reading_checks import reading_documents, inspect_epub, is_text_block
    from .reading_flow import body_indent
    from .source_adapters import digest, page_image, save
else:
    from reading_checks import reading_documents, inspect_epub, is_text_block
    from reading_flow import body_indent
    from source_adapters import digest, page_image, save


TXT_LINES = 40
OCR_THRESHOLD = 70


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def snapshot(project):
    """Bind the review to a particular build, not to the last candidate audit."""
    files = ('config/project.json', 'config/edits.json', 'config/extraction-lock.json',
             'work/extraction.json', 'work/transcript.json', 'work/draft.epub')
    return {name: digest(project / name) for name in files}


def signature(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def choose_pages(numbers, requested, sample, seed, excluded, flagged):
    explicit = set()
    if requested is not None:
        for part in requested.split(','):
            if not re.fullmatch(r'[0-9]+(?:-[0-9]+)?', part):
                raise ValueError('Expected page numbers or ranges, e.g. 1,3-5')
            first, last = int(part.split('-')[0]), int(part.split('-')[-1])
            if first not in numbers or last not in numbers or first > last:
                raise ValueError('Invalid page range: ' + part)
            explicit.update(n for n in numbers if first <= n <= last)
    if sample is None:
        if excluded:
            raise ValueError('--exclude-from requires --sample')
        return sorted(explicit or numbers), [], sorted(explicit)
    pool = sorted(set(numbers) - excluded - explicit)
    if not 0 <= sample <= len(pool):
        raise ValueError(f'--sample must be between 0 and {len(pool)} eligible pages')
    rng = random.Random(seed)
    drawn = [pool[rng.randrange(i * len(pool) // sample, (i + 1) * len(pool) // sample)]
             for i in range(sample)]
    selected = sorted(set(drawn) | flagged | explicit)
    if not selected:
        raise ValueError('No pages selected. Supply --pages or a positive --sample.')
    return selected, drawn, sorted(explicit)


def block_text(node):
    """Separate cells and lines without dropping inline text surrounding them."""
    parts = [node.text or '']
    for child in node:
        tag = child.tag.rsplit('}', 1)[-1]
        parts.append(block_text(child))
        if tag in ('p', 'br', 'li', 'tr', 'caption', 'div'):
            parts.append('\n')
        elif tag in ('th', 'td'):
            parts.append('  ')
        parts.append(child.tail or '')
    return ''.join(parts)


def reflow_blocks(epub, page_for):
    """Use final reading order and actual paragraph boundaries, including inline page markers."""
    blocks, by_page = [], defaultdict(list)
    parents = {}
    with zipfile.ZipFile(epub) as archive:
        for name in reading_documents(archive)['chapters']:
            root = ET.fromstring(archive.read(name))
            chapter = root.findtext('{*}head/{*}title')
            paragraph = 0
            for node in root.find('{*}body'):
                tag = node.tag.rsplit('}', 1)[-1]
                ids = [e.get('id') for e in node.iter() if e.get('id') in page_for]
                for e in node.iter():
                    if is_text_block(e):
                        paragraph += 1
                        parents[name, paragraph] = ids
                if not ids:
                    continue
                pages = list(dict.fromkeys(page_for[i] for i in ids))
                label = node.get('class') or tag
                if tag == 'div':
                    label = ' / '.join(dict.fromkeys(e.tag.rsplit('}', 1)[-1] for e in node))
                text = block_text(node)
                block = {'chapter': chapter, 'ids': ids, 'pages': pages, 'role': label, 'tag': tag,
                         'text': text if 'verse' in label.split() else text.strip()}
                if tag == 'figure':
                    block['alt'] = node.find('{*}img').get('alt', '')
                for page in pages:
                    by_page[page].append(len(blocks))
                blocks.append(block)
    return blocks, by_page, parents


def locate_findings(report, page_for, parents, source_id, lines, retained):
    findings = defaultdict(list)
    occurrences = defaultdict(int)

    def record(item, ids):
        pages = sorted({page_for[i] for i in ids})
        item.update(ids=ids, pages=pages)
        # An unrelated edit can move a finding to a different chapter or block.
        evidence = {k: v for k, v in item.items() if k not in ('document', 'paragraph')}
        key = signature([source_id, evidence, [lines[i] for i in ids]])
        # Identical cells in one table still require separate decisions.
        occurrences[key] += 1
        item['fingerprint'] = signature([key, occurrences[key]])
        for page in pages:
            findings[page].append(item)

    for warning in report['warnings']:
        if 'paragraph' not in warning:
            continue
        doc = warning['document']
        ids = [uid for uid in warning['ids'] if uid in page_for]
        if not ids:
            ids = parents.get((doc, warning['paragraph']), [])
        if not ids:
            raise ValueError('Cannot locate warning in draft: ' + warning['context'])
        record(dict(warning), ids)
    for uid, unit in retained.items():
        confidence = unit.get('confidence')
        if (unit.get('method') == 'ocr' and confidence is not None
                and confidence < OCR_THRESHOLD and 'correction' not in lines[uid]):
            record({'rule': 'low-confidence', 'context': unit['text'],
                    'confidence': confidence}, [uid])
    return dict(findings)


def apply_decisions(project, findings, source_id):
    path = project / 'config/proof-decisions.json'
    if not path.exists():
        return []
    data = read(path)
    if not isinstance(data, dict) or data.get('source_sha256') != source_id:
        raise ValueError('Proof decisions belong to a different source')
    if not isinstance(data.get('decisions'), list):
        raise ValueError('Missing proof decisions array')
    current = {item['fingerprint']: item for group in findings.values() for item in group}
    stale, seen = [], set()
    for row in data['decisions']:
        key = row.get('fingerprint') if isinstance(row, dict) else None
        if (not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key) or key in seen
                or row.get('status') not in ('as-printed', 'needs-edit')
                or not isinstance(row.get('evidence'), str) or not row['evidence'].strip()):
            raise ValueError('Each proof decision needs a unique fingerprint, status and evidence')
        seen.add(key)
        if key in current:
            current[key]['decision'] = row
        else:
            stale.append(key)
    return stale


def review_map(project, epub, report, source_id, raw, transcript):
    source = {u['id']: u for u in raw['units']}
    retained = {u['id']: u for u in transcript['units']}
    removed = {u['id']: u['reason'] for u in transcript['excluded']}
    page_specs = {p['number']: p for p in raw['pages']}
    kind = 'page' if page_specs else ('docx-blocks' if any(u.get('method') == 'docx' for u in source.values()) else 'txt-lines')
    page_for, lines, groups = {}, {}, defaultdict(list)
    regions = {k: v for k, v in retained.items() if k not in source}
    for key, unit in (source | regions).items():
        n = unit['page'] or (unit['line'] - 1) // TXT_LINES + 1
        page_for[key] = n
        line = {'id': key, 'text': unit.get('indent', '') + unit.get('text', ''),
                'bbox': unit.get('bbox'), 'excluded': removed.get(key)}
        if key in retained and retained[key].get('text') != unit.get('text'):
            line['correction'] = retained[key]['text']
        if key not in source:
            line['region'] = True
        lines[key] = line
        groups[n].append(line)
    blocks, by_page, parents = reflow_blocks(epub, page_for)
    findings = locate_findings(report, page_for, parents, source_id, lines, retained)
    stale = apply_decisions(project, findings, source_id)
    return page_specs, kind, groups, blocks, by_page, findings, stale


def check_decisions(project, epub, report, source_id, raw, transcript):
    *_, findings, stale = review_map(project, epub, report, source_id, raw, transcript)
    pending = {item['fingerprint']: item['ids'] for group in findings.values() for item in group
               if item.get('decision', {}).get('status') == 'needs-edit'}
    return pending, stale


def proof(project, output, sample=None, seed=0, pages=None, exclude_from=()):
    stamp = project / 'work/proof-inputs.json'
    if not stamp.is_file() or read(stamp) != snapshot(project):
        raise ValueError('Missing or stale proof inputs. Run build before proof.')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Proof output must be empty')
    cfg = read(project / 'config/project.json')
    source_id = cfg['source_sha256']
    if digest(project / cfg['source']) != source_id:
        raise ValueError('Frozen source hash changed')
    raw = read(project / 'work/extraction.json')
    transcript = read(project / 'work/transcript.json')
    epub = project / 'work/draft.epub'
    report = inspect_epub(epub)
    if report['errors']:
        raise ValueError('Draft failed structural checks: ' + report['errors'][0])
    page_specs, kind, groups, blocks, by_page, findings, stale = review_map(
        project, epub, report, source_id, raw, transcript)
    numbers = sorted(page_specs or groups)
    population = set(numbers)
    prior = set()
    for path in exclude_from:
        old = read(path)
        if (not isinstance(old, dict) or old.get('source_sha256') != source_id or old.get('unit') != kind
                or old.get('txt_lines') != TXT_LINES or not isinstance(old.get('selected'), list)
                or not all(type(i) is int and i in population for i in old['selected'])):
            raise ValueError('The previous plan uses a different source or page grouping')
        prior.update(old['selected'])
    risks = {n for n in page_specs if any(len(blocks[i]['pages']) > 1 for i in by_page[n])}
    flagged = set(findings) | risks
    selected, drawn, explicit = choose_pages(population, pages, sample, seed, prior, flagged)
    subset = {f['fingerprint']: f for n in selected for f in findings.get(n, ())}
    carried = {f['fingerprint']: f['decision'] for group in findings.values() for f in group
               if 'decision' in f and f['fingerprint'] not in subset}
    plan = {'schema_version': 1, 'source_sha256': source_id, 'epub_sha256': report['epub_sha256'],
            'unit': kind, 'txt_lines': TXT_LINES, 'population': numbers, 'seed': seed,
            'sample': sample, 'random': drawn, 'explicit': explicit, 'prior': sorted(prior),
            'cross_page': sorted(risks), 'flagged': sorted(findings), 'selected': selected,
            'stale_decisions': stale, 'findings': list(subset.values()), 'ocr_threshold': OCR_THRESHOLD,
            'other_decisions': list(carried.values()),
            'other_warnings': [w for w in report['warnings'] if 'paragraph' not in w]}
    output.mkdir(parents=True, exist_ok=True)
    # A long paragraph may span many TXT groups. Store it once in the output.
    views = []
    indices = sorted({i for n in selected for i in by_page[n]})
    chosen = {i: blocks[i] for i in indices}
    for n in selected:
        rows = groups[n]
        view = {'number': n, 'lines': rows, 'blocks': by_page[n], 'findings': findings.get(n, [])}
        if page_specs:
            rows.sort(key=lambda row: row['bbox'][1::-1])
            spec = page_specs[n]
            with tempfile.TemporaryDirectory(prefix='intoepub-proof-') as cache, \
                    page_image(project, cfg, n, dpi=144, cache=Path(cache)) as image:
                view['image'] = f'source-{n}.png'
                view['size'] = [spec['width'], spec['height']]
                image.save(output / view['image'])
        views.append(view)
    save(output / 'plan.json', plan)
    payload = json.dumps({'title': cfg['title'], 'plan': plan, 'views': views, 'blocks': chosen}, ensure_ascii=False)
    template = Path(__file__).with_name('proof.html').read_text(encoding='utf-8')
    template = template.replace('BODY_INDENT', body_indent(cfg))
    (output / 'index.html').write_text(template.replace('PROOF_DATA', payload.replace('<', r'\u003c')), encoding='utf-8')
    return {'status': 'prepared', 'index': str(output / 'index.html'), 'plan': str(output / 'plan.json'),
            'selected': len(selected), 'random': len(drawn), 'findings': len(plan['findings']),
            'stale_decisions': len(stale), 'review_completed': False}
