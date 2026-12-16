"""Resolve source lines into headings and paragraphs without changing their words."""
import html
import re

NUMBER = r'[一二三四五六七八九十百千零〇两0-9０-９]+'
CHINESE = re.compile(rf'第\s*{NUMBER}\s*(部分|[章节卷部幕篇回场])(.*)')
ENGLISH = re.compile(r'(chapter|part|book|act|section|scene)\s+(?:\d+|[ivxlcdm]+)\b(.*)', re.I)
CJK = r'\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af\u3040-\u30ff'
PUNCT = '，。！？；：、…—“”‘’（）《》〈〉【】「」『』'
PROFILES = ('prose', 'academic', 'poetry', 'drama')
ROLES = {'body', 'interview', 'quotation', 'bibliography', 'attribution', 'stage', 'speech', 'verse'}

CSS = """body { overflow-wrap: break-word; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
ul, ol { padding-left: 1.6em; }
li p, td p, th p, aside p, caption, figcaption { text-indent: 0; }
table { max-width: 100%; } th, td { overflow-wrap: anywhere; }
blockquote, p.quotation, p.interview {
  border-left: .1em solid currentColor; padding-left: .75em;
  margin: .8em .25em; font-size: .95em;
}
p.quotation { text-indent: 0; }
p.bibliography { padding-left: 1.6em; text-indent: -1.6em; text-align: left; }
p.attribution { text-indent: 0; text-align: right; }
p.verse { text-indent: 0; white-space: pre-wrap; text-align: left; margin: 0; }
p.verse.stanza { margin-top: 1.2em; }
p.speech, p.stage { text-indent: 0; text-align: left; }
.speaker { font-weight: bold; }
p.stage { font-size: .92em; margin: .5em 1em; }
"""


def stylesheet(cfg):
    chinese = cfg['language'].lower().startswith('zh')
    indent = '2em' if chinese and cfg['profile'] in ('prose', 'academic') else '0'
    style = f'p {{ text-indent: {indent}; }}\n' + CSS
    style += 'p.interview { text-indent: ' + ('2em' if chinese else '0') + '; }\n'
    if cfg['profile'] == 'poetry':
        style += 'p { white-space: pre-wrap; text-align: left; }\n'
    return style + cfg.get('css', '')


def heading_level(text):
    if text in ('序幕', '尾声', '前言', '序言', '后记', '附录', '参考文献'):
        return 1
    match = CHINESE.fullmatch(text) or ENGLISH.fullmatch(text)
    if not match or len(text) > 70:
        return 0
    kind, rest = match.groups()
    # A sentence can refer to a chapter even when wrapping cuts off the period.
    if re.search(r'[。；，！？]|[.!?;,]$', rest) or re.match(
            r'\s+(?:describes|discusses|explains|covers|introduces|is|was|will)\b', rest):
        return 0
    # 场 and 部 also count events and works. Require a separator for a subtitle
    # after those classifiers. Do not reject genuine titles beginning with 中.
    if kind in ('场', '部') and rest and not re.match(r'[\s:：、.．—（(]', rest):
        return 0
    if kind == '节' and re.match(r'课(?:$|上|下|刚|是|开始|结束)', rest):
        return 0
    if re.match(r'(?:[中里](?:的|所|曾|有|提|讲|说|指|讨|介|写|已)|的|所述|将|是|已|提到|指出|'
                r'(?:讨论|介绍|讲述|总结)了|分为|见|条)', rest):
        return 0
    return 2 if kind.lower() in ('节', '场', 'section', 'scene') else 1


def text_key(text):
    """Allow typographical whitespace, but retain boundaries within non-CJK words."""
    # Compare both the characters and offsets of word breaks. A pair of table
    # cells or a line break counts as whitespace in the XHTML text traversal.
    parts = re.split(r'\s+', text.strip())
    offsets = []
    length = 0
    for left, right in zip(parts, parts[1:]):
        length += len(left)
        if (left[-1].isalnum() and right[0].isalnum()
                and not re.search(f'[{CJK}]', left[-1] + right[0])):
            offsets.append(length)
    return ''.join(parts), offsets


def separator(left, right):
    if (re.match(f'[{CJK}{PUNCT}]', left[-1]) or re.match(f'[{CJK}{PUNCT}]', right[0])
            or left[-1] in '([{-/' or right[0] in '.,;:!?)]}'):
        return ''
    return ' '


def join_lines(last, unit, cfg, line_left=None):
    """Only infer joins within a page. Explicit editorial joins are handled separately."""
    if last.get('page') != unit.get('page') or last['method'] != unit['method']:
        return False
    if unit['method'] == 'docx':
        return False
    if unit['method'] == 'text':
        mode = cfg['txt_paragraphs']
        if mode == 'lines' or unit.get('break_before') or unit['line'] != last['line'] + 1:
            return False
        if mode == 'blank':
            return True
        return not (unit.get('indent') or re.match(r'^(?:[“「『]|[—-]\s)', unit['text']))
    if unit.get('paragraph') != last.get('paragraph'):
        return False
    a, b = last['bbox'], unit['bbox']
    height = max(1, a[3] - a[1])
    if abs(unit.get('font_size', 0) - last.get('font_size', 0)) >= 1:
        return False
    # Same baseline, small horizontal gap. Do not join across column gutters.
    if abs(b[1] - a[1]) <= height * .25:
        return a[0] < b[0] and -height <= b[0] - a[2] <= height * .8
    if unit.get('indent') or not -height * .1 <= b[1] - a[3] < height * .85:
        return False
    # A first line can start two em to the right of its continuation.
    start = a[0] if line_left is None else line_left
    return -2.5 * height <= b[0] - start < height * .75


def paragraph(unit, role, cfg):
    text = unit.get('inline') or html.escape(unit['text'])
    if not role:
        if cfg['profile'] == 'poetry':
            role = 'verse'
        elif cfg['profile'] == 'drama':
            role = 'stage' if re.fullmatch(r'（.+）|\(.+\)|【.+】|\[.+\]', unit['text']) else 'speech'
    if role == 'verse':
        text = unit.get('indent', '') + text
        if unit.get('break_before'):
            role += ' stanza'
    elif role == 'speech' and 'inline' not in unit:
        text = re.sub(r'^([^\s：:，。！？]{1,12}[：:])', r'<span class="speaker">\1</span>', text)
    block = {'type': 'paragraph', 'html': f'<span id="{unit["id"]}">{text}</span>'}
    if role:
        block['class'] = role
    return block


def append_paragraph(blocks, unit, cfg, edits, page_start):
    uid = unit['id']
    role = edits['roles'].get(uid)
    boundary = edits['paragraphs'].get(uid)
    if uid in edits['roles'] and (not isinstance(role, str) or role not in ROLES):
        raise ValueError('Unknown paragraph role: ' + uid)
    if uid in edits['paragraphs'] and boundary not in ('break', 'join', 'join-space'):
        raise ValueError('Invalid paragraph boundary: ' + uid)
    prior = blocks[-1] if blocks else {}
    last = prior.get('_last_unit')
    explicit = boundary in ('join', 'join-space')
    if explicit and (not last or role or (last['page'] != unit['page'] and
                    (not page_start or unit['page'] != last['page'] + 1))):
        raise ValueError('Join requires a preceding paragraph on this or the preceding page, without a new role: ' + uid)
    auto = (last and not role and not boundary and prior.get('class') in (None, 'body')
            and cfg['profile'] in ('prose', 'academic') and join_lines(last, unit, cfg, prior.get('_line_left')))
    page = unit['page']
    if explicit or auto:
        gap = (' ' if boundary == 'join-space' else '') if explicit else separator(last['text'], unit['text'])
        marker = (f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{page}" '
                  f'aria-label="{page}" title="{page}"></span>') if page_start else ''
        content = unit.get('inline') or html.escape(unit['text'])
        prior['html'] += gap + marker + f'<span id="{uid}">{content}</span>'
        if 'bbox' in unit:
            a, b = last['bbox'], unit['bbox']
            if page_start or abs(b[1] - a[1]) > max(1, a[3] - a[1]) * .25:
                prior['_line_left'] = b[0]
        prior['_last_unit'] = unit
        return
    if page_start:
        blocks.append({'type': 'pagebreak', 'id': f'page-{page}', 'page': page})
    block = paragraph(unit, role, cfg)
    block['_last_unit'] = unit
    if 'bbox' in unit:
        block['_line_left'] = unit['bbox'][0]
    blocks.append(block)
