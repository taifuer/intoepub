"""Deterministic typography-only PNG covers; Pillow is loaded on demand."""
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess


def cover_png(title, author, font_path=None):
    from PIL import Image, ImageDraw, ImageFont
    font_path = font_path or os.environ.get('EPUB_COVER_FONT')
    if not font_path and shutil.which('fc-match'):
        family = 'sans:lang=zh-cn' if any(ord(c) > 255 for c in title + author) else 'sans'
        font_path = subprocess.check_output(
            ['fc-match', '-f', '%{file}', family], text=True).strip()
    if not font_path:
        if any(ord(c) > 255 for c in title + author):
            raise ValueError('Set EPUB_COVER_FONT to a font supporting the cover text')
        font_path = 'DejaVuSans.ttf'
    canvas = Image.new('RGB', (1200, 1800), '#f4f0e7')
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((70, 70, 1130, 1730), outline='#595448', width=3)
    for size in range(100, 19, -2):
        font = ImageFont.truetype(str(font_path), size)
        lines, line = [], ''
        for char in title:
            if char == '\n' or (line and draw.textlength(line + char, font=font) > 960):
                lines.append(line)
                line = ''
            if char != '\n':
                line += char
        if line:
            lines.append(line)
        if len(lines) * size * 1.5 <= 850:
            break
    else:
        raise ValueError('Title is too long for the generated cover; supply a cover image')
    y = 760 - len(lines) * size * .75
    for line in lines:
        draw.text((600, y), line, font=font, anchor='mt', fill='#25231e')
        y += size * 1.5
    if author:
        for size in range(46, 15, -1):
            small = ImageFont.truetype(str(font_path), size)
            if draw.textlength(author, font=small) <= 960:
                break
        draw.text((600, 1370), author, font=small, anchor='mt', fill='#595448')
    stream = BytesIO()
    canvas.save(stream, format='PNG', optimize=False)
    return stream.getvalue()
