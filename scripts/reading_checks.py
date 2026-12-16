"""Read-only checks on the packaged reading order, navigation and text."""
from collections import Counter
import re
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .package_epub import EPUB_NS, XHTML_NS, _archive_target, validate_epub
    from .source_adapters import digest
else:
    from package_epub import EPUB_NS, XHTML_NS, _archive_target, validate_epub
    from source_adapters import digest

EPUB_TYPE = f'{{{EPUB_NS}}}type'
RULES = {
    'suspect-symbol': re.compile(r'[�□\ue000-\uf8ff]'),
    'doubled-punctuation': re.compile(r'([，。；：、])\1+'),
    'repeated-phrase': re.compile(r'([\u3400-\u9fff]{4,24})\1'),
    'suspect-escape': re.compile(
        r'(?<=[\u3400-\u9fff])\s*\\\s*(?=[\u3400-\u9fff])|\\[a-zA-Z_]\w*\([^()\n]*\)\\|'
        r'(?<![a-zA-Z0-9_:\\/])[a-zA-Z][a-zA-Z0-9_]*\\_[a-zA-Z0-9_]+'
    ),
    'suspect-year': re.compile(r'(?<![A-Za-z0-9])[0-9OoIil]{4}(?=年)'),
}
SUFFIX = re.compile(r'(?:_\d+|[（(]?续\s*[一二三四五六七八九十0-9]*[）)]?)$')


def toc_entries(parent, doc, ncx=False, parents=()):
    """Retain the entire hierarchy, including the identity of each parent."""
    for i, node in enumerate(parent.findall('{*}navPoint' if ncx else '{*}ol/{*}li')):
        label = node.find('{*}navLabel/{*}text' if ncx else '{*}a')
        link = node.find('{*}content') if ncx else label
        ref = link.get('src' if ncx else 'href') if link is not None else None
        target = _archive_target(doc, ref) if ref else None
        if not target or label is None or not ''.join(label.itertext()).strip():
            raise ValueError(f'Invalid table of contents entry in {doc} at {parents + (i,)}')
        yield parents, ' '.join(''.join(label.itertext()).split()), target
        yield from toc_entries(node, doc, ncx, parents + (i,))


def navigation(archive, documents, errors, warnings):
    nav_doc = documents['nav']
    nav = ET.fromstring(archive.read(nav_doc))
    toc = next(n for n in nav.iter() if 'toc' in n.get(EPUB_TYPE, '').split())
    entries = list(toc_entries(toc, nav_doc))
    if not entries:
        errors.append('Empty table of contents')
    if 'ncx' in documents:
        ncx_doc = documents['ncx']
        navmap = ET.fromstring(archive.read(ncx_doc)).find('{*}navMap')
        if navmap is None or entries != list(toc_entries(navmap, ncx_doc, ncx=True)):
            errors.append('EPUB navigation and NCX differ in hierarchy, titles or destinations')
    seen, siblings = set(), {}
    for parents, title, target in entries:
        if target in seen:
            errors.append(f'Repeated TOC destination: {target}')
        seen.add(target)
        key = parents, SUFFIX.sub('', title).strip()
        if key in siblings:
            warnings.append({'rule': 'similar-toc-title', 'title': title, 'related': siblings[key],
                             'document': target[0], 'anchor': target[1]})
        siblings[key] = title
    order = []
    for _, _, (name, _) in entries:
        if not order or order[-1] != name:
            order.append(name)
    if order != documents['chapters']:
        errors.append('Chapter order or coverage differs between TOC and spine')
    return len(entries)


def reading_documents(archive):
    package_path = ET.fromstring(archive.read('META-INF/container.xml')).find('.//{*}rootfile').get('full-path')
    opf = ET.fromstring(archive.read(package_path))
    result = {'images': set()}
    files = {}
    for item in opf.findall('{*}manifest/{*}item'):
        name = _archive_target(package_path, item.get('href'))[0]
        files[item.get('id')] = name
        if item.get('media-type', '').startswith('image/'):
            result['images'].add(name)
        if 'nav' in item.get('properties', '').split():
            result['nav'] = name
        if item.get('media-type') == 'application/x-dtbncx+xml':
            result['ncx'] = name
    result['chapters'] = [files[item.get('idref')] for item in opf.findall('{*}spine/{*}itemref')
                          if item.get('idref') != 'cover-page']
    return result


def paragraph_text(node, page, ancestor=None):
    """Keep offsets for a match spanning two lines, including an inline page anchor."""
    parts, prose, locations = [], [], []
    size = 0

    def append(value, uid, literal):
        nonlocal size
        if value:
            parts.append(value)
            prose.append('\0' * len(value) if literal else value)
            locations.append((size, size + len(value), uid, page))
            size += len(value)

    def walk(element, uid, literal=False):
        nonlocal page
        types = element.get(EPUB_TYPE, '').split()
        if 'backlink' in types or element.get('role') == 'doc-backlink':
            return
        if 'pagebreak' in types:
            page = element.get('aria-label', element.get('title'))
        uid = element.get('id', uid)
        literal = literal or element.tag.rsplit('}', 1)[-1] in {'code', 'kbd', 'samp', 'math', 'a'}
        append(element.text, uid, literal)
        for child in element:
            if is_text_block(child):
                append(' ', uid, True)
            else:
                walk(child, uid, literal)
            append(child.tail, uid, literal)

    walk(node, ancestor)
    return ''.join(parts), locations, ''.join(prose)


TEXT_BLOCKS = {f'h{i}' for i in range(1, 7)} | {'p', 'li', 'td', 'th', 'caption', 'figcaption', 'dt', 'dd'}


def is_text_block(node):
    return node.tag.rsplit('}', 1)[-1] in TEXT_BLOCKS


def inspect_chapter(data, name, warnings, limit, references, returns, errors, image_uses):
    root = ET.fromstring(data)
    size = len(data.decode('utf-8').encode('utf-16-le')) // 2
    if size >= limit:
        warnings.append({'rule': 'long-xhtml', 'document': name, 'utf16_units': size, 'threshold': limit})
    page = previous = None
    count = paragraphs = 0
    ancestors = {}
    for node in root.iter():
        anchor = node.get('id', ancestors.pop(node, None))
        if anchor:
            for child in node:
                ancestors[child] = anchor
        types = node.get(EPUB_TYPE, '').split()
        if 'pagebreak' in types:
            page = node.get('aria-label', node.get('title'))
        if node.tag == f'{{{XHTML_NS}}}img' and node.get('src'):
            target = _archive_target(name, node.get('src'))
            if target:
                use = image_uses.setdefault(target[0], {'document': name, 'page': page, 'body_uses': 0})
                use['body_uses'] += 1
        if 'noteref' in types:
            destination = _archive_target(name, node.get('href', ''))
            if not node.get('id') or not destination:
                errors.append(f'Note reference lacks a return anchor or local target in {name}')
            else:
                references.setdefault(destination, set()).add((name, node.get('id')))
        if 'footnote' in types:
            key = (name, node.get('id'))
            returns[key] = {_archive_target(name, a.get('href')) for a in node.findall('.//{*}a')
                            if a.get('href')}
        if node.tag == f'{{{XHTML_NS}}}p':
            paragraphs += 1
        if not is_text_block(node):
            continue
        count += 1
        text, locations, prose = paragraph_text(node, page, anchor)
        def emit(rule, start, end):
            hits = [(uid, pg) for a, b, uid, pg in locations if a < end and b > start]
            warnings.append({'rule': rule, 'document': name, 'paragraph': count, 'element': node.tag.rsplit('}', 1)[-1],
                             'ids': list(dict.fromkeys(uid for uid, pg in hits if uid)),
                             'pages': list(dict.fromkeys(pg for uid, pg in hits if pg)),
                             'offset': start, 'context': text[max(0, start-18):min(end, start+48)+18]})
        for rule, pattern in RULES.items():
            # Keep exact character offsets even across inline elements.
            sample = prose if rule in ('suspect-escape', 'repeated-phrase', 'doubled-punctuation') else text
            for m in pattern.finditer(sample):
                if rule == 'suspect-year' and m[0].isdigit():
                    continue
                emit(rule, *m.span())
        if len(text.strip()) >= 12 and text.strip() == previous:
            emit('duplicate-paragraph', 0, len(text))
        previous = text.strip()
    return {'document': name, 'title': root.findtext('{*}head/{*}title'), 'paragraphs': paragraphs, 'text_blocks': count,
            'utf16_units': size, 'bytes': len(data)}


def image_sizes(archive, names, image_uses):
    """Rank distinct manifest resources by their actual ZIP payload."""
    images = [archive.getinfo(name) for name in names]
    images.sort(key=lambda info: (-info.compress_size, info.filename))
    return {
        'image_resources': len(images),
        'compressed_image_bytes': sum(info.compress_size for info in images),
        'largest_images': [
            {'path': info.filename, 'compressed_bytes': info.compress_size,
             **image_uses.get(info.filename, {'body_uses': 0})}
            for info in images[:10]
        ],
    }


def inspect_epub(path, limit=100_000, *, max_bytes=None):
    """Inspect IntoEPUB output. Length is a review hint, never a mandatory split."""
    if limit <= 0:
        raise ValueError('XHTML length threshold must be positive')
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes <= 0):
        raise ValueError('EPUB size limit must be a positive integer in bytes')
    package = validate_epub(path)
    warnings, errors = [], []
    size = package['size_bytes']
    if max_bytes is not None and size > max_bytes:
        errors.append(f'EPUB is {size} bytes, limit is {max_bytes} bytes (bytes over budget: {size - max_bytes})')
    image_uses = {}
    references, returns = {}, {}
    with zipfile.ZipFile(path) as archive:
        documents = reading_documents(archive)
        toc_count = navigation(archive, documents, errors, warnings)
        chapters = [inspect_chapter(archive.read(name), name, warnings, limit, references, returns, errors, image_uses)
                    for name in documents['chapters']]
        sizes = image_sizes(archive, documents['images'], image_uses)
    for note, anchors in references.items():
        for anchor in sorted(anchors - returns.get(note, set())):
            errors.append(f'Missing note backlink from {note} to {anchor}')
    for note in sorted(returns.keys() - references.keys(), key=str):
        errors.append(f'Unreferenced footnote: {note}')
    return {'schema_version': 1, 'epub_sha256': digest(path), 'errors': errors,
            'size_bytes': size, 'max_bytes': max_bytes, **sizes,
            'toc_entries': toc_count, 'ncx_present': 'ncx' in documents,
            'noterefs': package['footnote_references'], 'chapters': chapters,
            'warning_counts': dict(Counter(w['rule'] for w in warnings)), 'warnings': warnings}
