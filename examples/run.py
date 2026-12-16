"""Create original fixtures and convert them with the real CLI. No network requests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

TOOL = Path(__file__).resolve().parents[1] / 'scripts/intoepub'
LOG = [
    ('Chapter 1   The Gate', 'The first boat arrived before the sun.',
     'A blue rope tapped against the gate.'),
    ('Chapter 2   The Bell', 'At noon the river was still.',
     'One clear note crossed the water.'),
]
REPORT = [
    ('River Survey', 'We counted the boats near the bend',
     'from the same bench on both days.', 'Monday brought three boats. Tuesday brought five.'),
]
CASES = {
    'note': ('纸船', 'txt', 'zh-CN', 1),
    'report': ('River Survey', 'pdf', 'en', 1),
    'book': ('The Last Ferry', 'pdf', 'en', 2),
    'scan': ('The Last Ferry', 'pdf', 'en', 2),
    'scan-report': ('River Survey', 'pdf', 'en', 1),
    'word': ('渡口手记', 'docx', 'zh-CN', 2),
}


def native_pdf(path, pages):
    from reportlab.pdfgen.canvas import Canvas
    canvas = Canvas(str(path), pagesize=(400, 520), invariant=True)
    for title, *lines in pages:
        canvas.setFont('Helvetica-Bold', 17)
        canvas.drawString(32, 455, title)
        canvas.setFont('Helvetica', 12)
        for i, line in enumerate(lines):
            y = 408 - 15*i - (12 if i == 2 else 0)
            canvas.drawString(32, y, line)
        canvas.showPage()
    canvas.save()


def scan_pdf(path, pages):
    from PIL import Image, ImageDraw, ImageFont
    images = []
    for title, *lines in pages:
        image = Image.new('L', (1120, 920), 'white')
        draw = ImageDraw.Draw(image)
        draw.text((68, 112), title, fill=0, font=ImageFont.truetype('DejaVuSans.ttf', 46))
        for i, line in enumerate(lines):
            draw.text((68, 230 + i*55), line, fill=0, font=ImageFont.truetype('DejaVuSans.ttf', 36))
        images.append(image)
    images[0].save(path, 'PDF', save_all=True, append_images=images[1:], resolution=150, quality=94)


def word(path):
    from docx import Document
    from docx.oxml import OxmlElement
    doc = Document()
    doc.add_heading('早班船', 1)
    para = doc.add_paragraph('把票根夹在')
    para.add_run('蓝色笔记本').bold = True
    para.add_run('里。')
    doc.add_paragraph('纸上的墨水还没有干。')
    doc.add_heading('两次记录', 2)
    table = doc.add_table(rows=3, cols=2)
    for row, values in zip(table.rows, [('时间', '船数'), ('清晨', '三艘'), ('傍晚', '五艘')]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    doc.add_heading('末班船', 1)
    doc.add_paragraph().add_run('灯亮了，船也靠岸了。').italic = True
    doc.save(path)


def cli(*args):
    run = subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True)
    if run.returncode:
        raise SystemExit(run.stdout + run.stderr)
    return json.loads(run.stdout)


def reconcile(project, pages, is_report, is_scan):
    """The generated source supplies a known paragraph map and exact OCR reference."""
    source = json.loads((project/'work/extraction.json').read_text(encoding='utf-8'))
    config = project/'config/edits.json'
    edits = json.loads(config.read_text(encoding='utf-8'))
    expected = []
    for number, lines in enumerate(pages, 1):
        units = [u for u in source['units'] if u['page'] == number]
        if len(units) != len(lines) or any(u['method'] != ('ocr' if is_scan else 'native') for u in units):
            raise SystemExit(f'Unexpected extraction on page {number}. Compare {project} with the PDF.')
        for index, (u, line) in enumerate(zip(units, lines)):
            if u['text'].split() != line.split():
                if not is_scan:
                    raise SystemExit(f"Unexpected native text change in {u['id']}")
                print(f"OCR difference at {u['id']}: {u['text']!r} -> {line!r}")
                edits['corrections'].append({
                    'id': u['id'], 'original': u['text'], 'replacement': line,
                    'reason': 'OCR differs from the original example string',
                    'evidence': f'examples/run.py, {"REPORT" if is_report else "LOG"}, page {number}, line {index+1}',
                })
        edits['headings'][units[0]['id']] = 1
        edits['paragraphs'][units[2]['id']] = 'join-space'
        expected.append(' '.join(lines[1:3]))
        if is_report:
            edits['paragraphs'][units[3]['id']] = 'break'
            expected.append(lines[3])
    config.write_text(json.dumps(edits, indent=2) + '\n', encoding='utf-8')
    draft = cli('build', '--project', project)
    model = json.loads((project/'work/book.json').read_text(encoding='utf-8'))
    headings = [' '.join(c['title'].split()) for c in model['chapters']]
    paragraphs = [''.join(ET.fromstring('<p>' + b['html'] + '</p>').itertext())
                  for c in model['chapters'] for b in c['blocks'] if b['type'] == 'paragraph']
    if headings != [' '.join(p[0].split()) for p in pages] or paragraphs != expected:
        raise SystemExit(f'Text or paragraph boundaries differ in {project}')
    print(f"{project.name}: verified headings and paragraphs, {len(edits['corrections'])} OCR corrections.")
    return draft


def convert(name, root):
    title, ext, lang, chapters = CASES[name]
    path = root / f'{name}.{ext}'
    project = root / name
    is_scan = name.startswith('scan')
    is_report = name.endswith('report')
    pages = REPORT if is_report else LOG
    if name == 'note':
        path.write_text('第一章 折痕\n把一张纸对折，\n沿着旧痕轻轻压平。\n\n雨停了，纸船出发。', encoding='utf-8')
    elif name == 'word':
        word(path)
    elif is_scan:
        scan_pdf(path, pages)
    else:
        native_pdf(path, pages)
    cli('init', path, '--project', project, '--title', title, '--author', 'IntoEPUB',
        '--language', lang, '--jobs', 1, '--ocr-language', 'eng', '--dpi', 150)
    draft = cli('build', '--project', project)
    if ext == 'pdf':
        draft = reconcile(project, pages, is_report, is_scan)
    if name in ('word', 'note') and draft['content_audit'] != 'pass':
        raise SystemExit(f'Unexpected audit failure in {project}')
    report = cli('inspect', draft['artifact'])
    if len(report['chapters']) != chapters or report['errors']:
        raise SystemExit(f'{name}: inspect chapter boundaries and OCR in {project}')
    view = cli('proof', '--project', project, '--output', project/'work/proof')
    print(f'{name} | {chapters} chapter(s) | {draft["review_remaining"]} review tasks | '
          f'{draft["artifact"]} | {view["index"]}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='Use an empty directory outside your sources')
    parser.add_argument('--case', choices=CASES, action='append', help='Repeat to run a subset, default all')
    args = parser.parse_args()
    root = args.output.resolve()
    if root.exists() and any(root.iterdir()):
        parser.error('Use an empty output directory to avoid overwriting a previous run.')
    root.mkdir(parents=True, exist_ok=True)
    for case in dict.fromkeys(args.case or CASES):
        convert(case, root)
