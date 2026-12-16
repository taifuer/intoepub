#!/usr/bin/env python3
"""Extract a local EPUB layout preview; this is not an EPUB-reader certification."""
import argparse
import html
import json
from pathlib import Path, PurePosixPath
import posixpath
import sys
import xml.etree.ElementTree as ET
import zipfile


def preview(epub, output):
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Preview output must be empty')
    with zipfile.ZipFile(epub) as archive:
        for name in archive.namelist():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
                raise ValueError('Unsafe EPUB member path: ' + name)
        container = ET.fromstring(archive.read('META-INF/container.xml'))
        package = container.find('.//{*}rootfile').get('full-path')
        opf = ET.fromstring(archive.read(package))
        files = {item.get('id'): item.get('href') for item in opf.findall('{*}manifest/{*}item')}
        chapters = [posixpath.normpath(posixpath.join(posixpath.dirname(package), files[item.get('idref')]))
                    for item in opf.findall('{*}spine/{*}itemref')]
        if not chapters or any(path not in archive.namelist() for path in chapters):
            raise ValueError('Missing EPUB spine document')
        for path in chapters:
            if PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts:
                raise ValueError('Unsafe spine path')
        output.mkdir(parents=True, exist_ok=True)
        archive.extractall(output/'book')
    options = ''.join(f'<option value="book/{html.escape(path, quote=True)}">{index}: {html.escape(path)}</option>' for index, path in enumerate(chapters, 1))
    page = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>EPUB layout preview</title><style>body{margin:1em;font-family:system-ui;background:#eee;color:#222}label{display:inline-block;margin:.4em}iframe{display:block;height:80vh;border:1px solid #999;background:white}header{max-width:70em}</style>
<header><h1>EPUB layout preview</h1><p>Browser layout inspection only. Verify the exact EPUB in its target reader before release.</p>
<label>Document <select id="chapter">OPTIONS</select></label>
<label>Width <select id="width"><option>320</option><option selected>430</option><option>768</option></select> px</label>
<label>Font <select id="font"><option>80</option><option selected>100</option><option>160</option></select>%</label>
<label>Theme <select id="theme"><option>light</option><option>dark</option></select></label></header>
<iframe id="frame" title="Book document" sandbox="allow-same-origin"></iframe>
<script>
const frame=document.getElementById('frame'), chapter=document.getElementById('chapter');
const width=document.getElementById('width'), font=document.getElementById('font'), theme=document.getElementById('theme');
function style(){frame.style.width=width.value+'px'; const doc=frame.contentDocument;if(!doc||!doc.body)return;
let rules=doc.getElementById('preview-controls');if(!rules){rules=doc.createElement('style');rules.id='preview-controls';doc.head.append(rules)}
const dark=theme.value==='dark'; rules.textContent='html,body{background:'+(dark?'#171717':'#fff')+'!important;color:'+(dark?'#eee':'#111')+'!important}body{font-size:'+font.value+'%!important}a{color:'+(dark?'#9ccfff':'#154fa0')+'}';}
frame.onload=style;chapter.onchange=()=>{frame.src=chapter.value};for(const control of [width,font,theme])control.onchange=style;frame.src=chapter.value;style();
</script></html>'''.replace('OPTIONS', options)
    (output/'index.html').write_text(page, encoding='utf-8')
    return {'status': 'preview', 'index': str(output/'index.html'), 'spine_documents': len(chapters),
            'serve': f'python3 -m http.server --bind 127.0.0.1 --directory "{output}" 8000',
            'url': 'http://127.0.0.1:8000/', 'reader_certification': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('epub', type=Path); parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(preview(args.epub, args.output), ensure_ascii=False, indent=2)); return 0
    except (ValueError, OSError, KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
        print(json.dumps({'status': 'fail', 'error': str(exc)})); return 2


if __name__ == '__main__':
    sys.exit(main())
