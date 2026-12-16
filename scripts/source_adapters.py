"""Local source adapters. Coordinates are points for PDF, pixels for images."""
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET


if __package__:
    from .docx_source import read_docx
else:
    from docx_source import read_docx


def available_cpus():
    return len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else (os.cpu_count() or 1)


def digest(path):
    checksum = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def run(args, **kwargs):
    result = subprocess.run([str(a) for a in args], capture_output=True, check=False, **kwargs)
    if result.returncode:
        err = result.stderr.decode(errors='replace') if isinstance(result.stderr, bytes) else result.stderr
        raise ValueError(f'{args[0]} failed: {err[-1600:]}')
    return result.stdout


def require(*names):
    missing = [n for n in names if not shutil.which(n)]
    if missing:
        raise ValueError('Missing tools: ' + ', '.join(missing) + '; run doctor for dependencies')


def rect(node):
    x, y = float(node.get('left', 0)), float(node.get('top', 0))
    return [x, y, x + float(node.get('width', 0)), y + float(node.get('height', 0))]


def pdf_xml(path):
    """Poppler can emit legacy bytes in font names even with -enc UTF-8."""
    data = path.read_bytes()
    # Only font IDs and sizes are used. Discard the unused attribute before
    # parsing, leaving the original XML cache and all text bytes untouched.
    data = re.sub(rb'(?m)^([ \t]*<fontspec\b[^<>\r\n]*?)\s+family="[^"<>\r\n]*"', rb'\1', data)
    return ET.fromstring(data)


def decoded(path, encoding=None):
    data = path.read_bytes()
    if not encoding:
        encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    try:
        return data.decode(encoding).replace('\r\n', '\n').replace('\r', '\n'), encoding
    except (UnicodeError, LookupError) as exc:
        raise ValueError('Cannot decode text losslessly; set --encoding (for example gb18030 or big5)') from exc


def page_image(project, cfg, page, dpi=None, cache=None):
    from PIL import Image
    source = project / cfg['source']
    if source.suffix.lower() != '.pdf':
        with Image.open(source) as image:
            image.seek(page - 1)
            return image.convert('RGB').copy()
    require('pdftoppm')
    dpi = dpi or cfg['dpi']
    output = (cache or project / 'work/cache') / f'page-{page:04}-{dpi}'
    path = output.with_suffix('.png')
    if not path.exists():
        output.parent.mkdir(parents=True, exist_ok=True)
        run(['pdftoppm', '-f', page, '-l', page, '-r', dpi, '-singlefile', '-png', source, output])
    with Image.open(path) as image:
        return image.convert('RGB').copy()


def ocr_page(project, cfg, page, width, height):
    require('tesseract')
    from PIL import Image
    cache = project / 'work/cache' / f'ocr-{page:04}.json'
    key = {k: cfg[k] for k in ('source_sha256', 'dpi', 'ocr_language')}
    key['engine'] = run(['tesseract', '--version']).decode(errors='replace').splitlines()[0]
    if cache.exists():
        old = json.loads(cache.read_text(encoding="utf-8"))
        if old.get('key') == key:
            return old['units']
    image = page_image(project, cfg, page)
    path = project / 'work/cache' / f'ocr-input-{page:04}.png'
    image.save(path)
    env = dict(os.environ, OMP_THREAD_LIMIT='1', OMP_NUM_THREADS='1')
    tsv = run(['tesseract', path, 'stdout', '-l', cfg['ocr_language'], 'tsv'], env=env).decode('utf-8')
    groups = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter='\t'):
        if row.get('level') != '5' or not row.get('text', '').strip():
            continue
        group = (row['block_num'], row['par_num'], row['line_num'])
        groups.setdefault(group, []).append(row)
    units = []
    for index, rows in enumerate(groups.values(), 1):
        words = [r['text'] for r in rows]
        text = ' '.join(words)
        text = re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])', '', text)
        x1 = min(int(r['left']) for r in rows); y1 = min(int(r['top']) for r in rows)
        x2 = max(int(r['left']) + int(r['width']) for r in rows)
        y2 = max(int(r['top']) + int(r['height']) for r in rows)
        units.append({'id': f'p{page:04}-t{index:04}', 'kind': 'text', 'page': page,
                      'text': text, 'bbox': [x1*width/image.width, y1*height/image.height,
                                            x2*width/image.width, y2*height/image.height],
                      'method': 'ocr', 'confidence': min(float(r['conf']) for r in rows),
                      'paragraph': rows[0]['block_num'] + '-' + rows[0]['par_num']})
    save(cache, {'key': key, 'units': units})
    return units


def extract(project, cfg):
    source = project / cfg['source']
    if digest(source) != cfg['source_sha256']:
        raise ValueError('Frozen source hash changed; create a new project for a different source')
    cached = project / 'work/extraction.json'
    key = {k: cfg[k] for k in ('source_sha256', 'encoding', 'mode', 'ocr_language', 'dpi')}
    lock = project / 'config/extraction-lock.json'
    if cached.exists() and lock.exists():
        previous = json.loads(lock.read_text(encoding="utf-8"))
        if previous['key'] == key:
            if digest(cached) != previous['sha256']:
                raise ValueError('Extraction cache was edited; use config/edits.json for corrections')
            result = json.loads(cached.read_text(encoding="utf-8"))
            for unit in result['units']:
                if unit['kind'] == 'image' and digest(project / 'assets' / unit['src']) != unit['sha256']:
                    raise ValueError('Extracted image changed; rebuild the extraction cache from the frozen source')
            return result
        # OCR settings are part of the key. Render cache names also include DPI.
    (project / 'work/cache').mkdir(parents=True, exist_ok=True)
    units, pages, ocr_jobs = [], [], []
    suffix = source.suffix.lower()
    if suffix == '.txt':
        text, encoding = decoded(source, cfg['encoding'])
        # Every non-empty physical line is retained with an exact source location.
        lines = text.splitlines()
        for number, line in enumerate(lines, 1):
            if line.strip():
                units.append({'id': f'l{number:06}', 'kind': 'text', 'text': line.strip(),
                              'page': None, 'line': number, 'method': 'text',
                              'indent': line[:len(line) - len(line.lstrip())],
                              'break_before': number == 1 or not lines[number-2].strip()})
        result = {'units': units, 'pages': [], 'encoding': encoding, 'mode': 'native-text'}
    elif suffix == '.docx':
        units = read_docx(source)
        result = {'units': units, 'pages': [], 'mode': 'native-text'}
    elif suffix == '.pdf':
        require('pdftohtml', 'pdftoppm')
        prefix = project / 'work/cache/native'
        run(['pdftohtml', '-q', '-xml', '-hidden', '-zoom', '1', '-enc', 'UTF-8', source, prefix])
        document = pdf_xml(prefix.with_suffix('.xml'))
        # Poppler declares a font on first use and references its ID on later pages.
        fonts = {}
        for page in document.findall('page'):
            fonts.update({f.attrib['id']: float(f.attrib['size']) for f in page.findall('fontspec')})
            number = int(page.attrib['number'])
            width, height = float(page.attrib['width']), float(page.attrib['height'])
            texts = page.findall('text')
            content = ''.join(''.join(t.itertext()) for t in texts).strip()
            bad = '\ufffd' in content or any(0xe000 <= ord(c) <= 0xf8ff for c in content)
            method = 'ocr' if cfg['mode'] == 'ocr' or (cfg['mode'] == 'auto' and (not content or bad)) else 'native'
            pages.append({'number': number, 'width': width, 'height': height, 'method': method})
            if method == 'ocr':
                ocr_jobs.append((number, width, height))
                continue
            for index, node in enumerate(texts, 1):
                value = ''.join(node.itertext())
                text = value.strip()
                if text:
                    units.append({'id': f'p{number:04}-t{index:04}', 'kind': 'text', 'page': number,
                                  'text': text, 'bbox': rect(node), 'method': 'native',
                                  'indent': value[:len(value) - len(value.lstrip())],
                                  'font_size': fonts.get(node.get('font'), 0)})
            for index, node in enumerate(page.findall('image'), 1):
                path = Path(node.attrib['src'])
                if not path.is_absolute():
                    path = prefix.parent / path.name
                path = path.resolve()
                if not path.is_relative_to(prefix.parent.resolve()) or not path.is_file():
                    raise ValueError('PDF image reference is outside the extraction cache')
                from PIL import Image
                destination = project / 'assets' / f'p{number:04}-image{index:04}.png'
                with Image.open(path) as image:
                    image.convert('RGB').save(destination)
                units.append({'id': f'p{number:04}-i{index:04}', 'kind': 'image', 'page': number,
                              'src': destination.name, 'sha256': digest(destination), 'bbox': rect(node), 'method': 'native'})
        if not pages:
            raise ValueError('No PDF pages were extracted')
        result = {'pages': pages}
    else:
        from PIL import Image
        with Image.open(source) as image:
            for index in range(getattr(image, 'n_frames', 1)):
                image.seek(index)
                number = index + 1
                pages.append({'number': number, 'width': image.width, 'height': image.height, 'method': 'ocr'})
                ocr_jobs.append((number, image.width, image.height))
        result = {'pages': pages}
    if ocr_jobs:
        with ThreadPoolExecutor(max_workers=min(cfg['jobs'], available_cpus())) as executor:
            futures = [executor.submit(ocr_page, project, cfg, *job) for job in ocr_jobs]
            for future in futures:
                units.extend(future.result())
    if suffix not in ('.txt', '.docx'):
        units.sort(key=lambda u: (u['page'], u['bbox'][1], u['bbox'][0], u['id']))
        methods = {p['method'] for p in pages}
        result['mode'] = 'hybrid' if len(methods) > 1 else ('scan-ocr' if 'ocr' in methods else 'native-text')
        result['units'] = units
    if not any(u.get('text', '').strip() for u in units):
        raise ValueError('No readable text found; inspect source images and OCR language')
    save(cached, result)
    save(lock, {'key': key, 'sha256': digest(cached)})
    return result
