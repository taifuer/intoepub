"""Read a simple Word document in original block order, without a Word runtime."""
from html import escape
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
UNSUPPORTED = {W + name for name in ('ins', 'del', 'moveFrom', 'moveTo', 'vMerge', 'hMerge',
                                      'gridSpan', 'headerReference', 'footerReference', 'vanish')}


def unsupported(part):
    raise ValueError(f'Unsupported DOCX content ({part}). Export to PDF for page review or use a custom adapter.')


def enabled(node):
    return node is not None and node.get(W+'val', '1') not in ('0', 'false', 'off')


def heading(node, catalog):
    props = node.find(W+'pPr')
    style = node.find(W+'pPr/'+W+'pStyle')
    key = style.get(W+'val') if style is not None else ''
    definition = catalog.get(key)
    label = definition.find(W+'name') if definition is not None else None
    for attributes in (props, definition.find(W+'pPr') if definition is not None else None):
        if attributes is None:
            continue
        if attributes.find(W+'numPr') is not None:
            unsupported('automatic numbering')
        level = attributes.find(W+'outlineLvl')
        if level is not None:
            value = level.get(W+'val')
            if value == '9':
                return 0
            if value not in ('0', '1', '2', '3', '4', '5'):
                unsupported('outline level')
            return int(value) + 1
    name = label.get(W+'val', '') if label is not None else key
    if re.fullmatch(r'List (Bullet|Number).*', name, re.I):
        unsupported('list numbering')
    if re.fullmatch(r'(?:heading|标题)\s*[789]', name, re.I):
        unsupported('heading level')
    match = re.fullmatch(r'(?:heading|标题)\s*([1-6])', name, re.I)
    return int(match[1]) if match else 0


def paragraph(node):
    plain, markup = [], []
    for child in node:
        if child.tag in (W+'pPr', W+'bookmarkStart', W+'bookmarkEnd', W+'proofErr'):
            continue
        if child.tag != W+'r':
            unsupported(child.tag.split('}')[-1])
        parts = []
        for elem in child:
            if elem.tag in (W+'rPr', W+'lastRenderedPageBreak'):
                continue
            if elem.tag == W+'t':
                text = elem.text or ''
                parts.append(escape(text))
            elif elem.tag in (W+'cr', W+'br'):
                text = '\n'
                parts.append('<br/>')
            elif elem.tag == W+'tab':
                text = '\t'
                parts.append(' ')
            else:
                unsupported(elem.tag.split('}')[-1])
            plain.append(text)
        run = ''.join(parts)
        if run:
            for prop, tag in (('b', 'strong'), ('i', 'em')):
                if enabled(child.find(W+'rPr/'+W+prop)):
                    run = f'<{tag}>{run}</{tag}>'
            markup.append(run)
    return ''.join(plain).strip(), ''.join(markup).strip()


def table(node, catalog):
    rows, text = [], []
    columns = None
    for row in node:
        if row.tag in (W+'tblPr', W+'tblGrid'):
            continue
        if row.tag != W+'tr':
            unsupported('table structure')
        title = enabled(row.find(W+'trPr/'+W+'tblHeader'))
        cells = []
        for cell in row:
            if cell.tag == W+'trPr':
                continue
            if cell.tag != W+'tc':
                unsupported('table row')
            content = []
            for part in cell:
                if part.tag == W+'tcPr':
                    continue
                if part.tag != W+'p' or heading(part, catalog):
                    unsupported('nested table or heading in a cell')
                value, markup = paragraph(part)
                text.append(value)
                content.append(markup)
            value = '<br/>'.join(content)
            cells.append(f'<th scope="col">{value}</th>' if title else f'<td>{value}</td>')
        if not cells or columns not in (None, len(cells)):
            unsupported('uneven table')
        columns = len(cells)
        rows.append('<tr>' + ''.join(cells) + '</tr>')
    if not any(text):
        unsupported('empty table')
    return {'text': ' '.join(text).strip(), 'markup': '<table>' + ''.join(rows) + '</table>'}


def read_docx(path):
    with ZipFile(path) as archive:
        if 'word/document.xml' not in archive.namelist():
            raise ValueError('DOCX is missing word/document.xml')
        body = ET.fromstring(archive.read('word/document.xml')).find(W+'body')
        catalog = {}
        if 'word/styles.xml' in archive.namelist():
            root = ET.fromstring(archive.read('word/styles.xml'))
            catalog = {s.get(W+'styleId'): s for s in root.findall(W+'style') if s.get(W+'type') == 'paragraph'}
    if body is None:
        raise ValueError('Missing Word document body')
    for item in body.iter():
        if item.tag in UNSUPPORTED:
            unsupported(item.tag.split('}')[-1])
    units = []
    for number, block in enumerate(body, 1):
        if block.tag == W+'sectPr':
            continue
        if block.tag == W+'tbl':
            fields = table(block, catalog)
        elif block.tag == W+'p':
            level = heading(block, catalog)
            value, markup = paragraph(block)
            if not value:
                continue
            fields = {'text': value, 'heading_level': level}
            if not level and markup != escape(value):
                fields['inline'] = markup
        else:
            unsupported(block.tag.split('}')[-1])
        units.append({'id': f'w{number:06}', 'kind': 'text', 'method': 'docx',
                      'page': None, 'line': number, **fields})
    return units
