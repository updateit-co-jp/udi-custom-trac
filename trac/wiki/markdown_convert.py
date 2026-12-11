# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software.
# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.

"""Two-way conversion between Markdown and Trac Wiki text.

Both formats are read into one small intermediate document model that only
holds the structures both formats can express:

Blocks
  ``('p', inlines)``, ``('h', level, inlines)``, ``('quote', blocks)``,
  ``('list', ordered, start, items)`` where an item is
  ``(inlines, sublists)``, ``('code', text, language)`` and
  ``('table', header, rows)`` where header and rows hold lists of inlines.

Inlines
  ``('t', text)``, ``('b', inlines)``, ``('i', inlines)``, ``('c', text)``,
  ``('a', target, label)``, ``('img', src, alt, title)``, ``('sb',)`` and
  ``('hb',)`` (soft and hard line break).

Markdown is parsed with markdown-it-py (CommonMark with tables), Trac Wiki
with the lexical rules of `trac.wiki.parser.WikiParser`. The text generated
for the other format is read again and compared with the model of the
source, so a conversion succeeds only if text, formatting, link targets and
image attributes survive. Everything else is reported through
`ConversionError`. Embedded HTML is reduced to supported formatting before
the comparison. Previews and saved tickets use the Trac Wiki formatter.
"""

from functools import cached_property, partial
from html.parser import HTMLParser
import importlib.util
import re

from trac.mimeview.api import Mimeview, ct_mimetype, get_pygments_renderer
from trac.util.text import unquote_label
from trac.util.translation import _
from trac.wiki.api import WikiSystem
from trac.wiki.parser import WikiParser

__all__ = ['ConversionError', 'markdown_to_wiki', 'wiki_to_markdown']


class ConversionError(Exception):
    """Raised when a text can't be converted without losing information.

    `messages` is the list of reasons, suitable for display.
    """

    def __init__(self, messages):
        if isinstance(messages, str):
            messages = [messages]
        self.messages = list(dict.fromkeys(messages))
        Exception.__init__(self, '; '.join(self.messages))


class _Unsupported(Exception):
    pass


# ---------------------------------------------------------------------------
# Common helpers

_LINK_TARGET_RE = re.compile(r'(?:[a-zA-Z][-a-zA-Z0-9+._]*:|[/?#]|\.\.?(?:[/?#]|$))\S*$')
_WEB_URL_RE = re.compile(r'https?://\S+$')
_ATTACHMENT_RE = re.compile(r'[^\s:/\\,()\[\]\'"<>|!]+$')

_FENCE_RE = re.compile(r'`+')
_IMAGE_LIKE_RE = re.compile(r'!\[[^\]]*\]\([^)]*\)')

# Keep the established shorthand for known Wiki source processors. All other
# labels are handled by the scoped Pygments source processor, not by macros.
_LEGACY_CODE_LANGUAGES = frozenset(('bash', 'c', 'cpp', 'css', 'diff', 'java',
                             'js', 'json', 'python', 'ruby', 'sh', 'sql',
                             'xml', 'yaml'))
_PYGMENTS_PREFIX = 'pygments/'
_MAX_CONVERSION_SIZE = 256 * 1024
_MAX_LINE_WORK = 64 * 1024 * 1024
_MAX_WIKI_NESTING = 20
# Info string of a Markdown fenced block which holds Trac Wiki text as it
# is, for what the supported Markdown can't express.
_WIKI_FENCE = 'trac-wiki'


class _CodeLanguages:

    def __init__(self, env):
        self.env = env

    @cached_property
    def renderer(self):
        return get_pygments_renderer(self.env)

    @cached_property
    def macro_names(self):
        return {name for provider in WikiSystem(self.env).macro_providers
                for name in provider.get_macros() or ()}

    def label(self, language):
        language = language.lower()
        if language and self.renderer and \
                self.renderer.has_source_lexer(language):
            return language
        return ''

    def legacy(self, language):
        return (language in _LEGACY_CODE_LANGUAGES and
                language not in self.macro_names and self.renderer and
                self.renderer.get_quality_ratio(ct_mimetype(
                    Mimeview(self.env).get_mimetype(language))) > 1)

    def processor(self, language):
        return (language if self.legacy(language)
                else _PYGMENTS_PREFIX + language)


def _unsupported(message):
    raise _Unsupported(message)


def _valid_image_src(src):
    return bool(_WEB_URL_RE.match(src) or _ATTACHMENT_RE.match(src))


def _text_of(inlines):
    """Plain text of inlines, used for labels and messages."""
    out = []
    for node in inlines:
        kind = node[0]
        if kind in ('t', 'c'):
            out.append(node[1])
        elif kind in ('b', 'i', 's'):
            out.append(_text_of(node[1]))
        elif kind == 'a':
            out.append(node[2] or node[1])
        elif kind == 'img':
            out.append(node[2])
        elif kind in ('sb', 'hb'):
            out.append(' ')
    return ''.join(out)


def _label_text(inlines, what):
    """Return the text of a link label, which has to be plain text."""
    out = []
    for node in inlines:
        if node[0] == 't':
            out.append(node[1])
        elif node[0] == 'img':
            _unsupported(_("Images with a link are not supported."))
        else:
            _unsupported(_("Link labels must be plain text."))
    return ''.join(out)


# ---------------------------------------------------------------------------
# Normalization, used to compare two document models

_WS_RE = re.compile(r'\s+')


def _norm_inlines(inlines, preserve):
    flat = []

    def add(node):
        kind = node[0]
        if kind == 'sb' and preserve:
            kind, node = 'hb', ('hb',)
        if kind == 't':
            if not node[1]:
                return
            if flat and flat[-1][0] == 't':
                flat[-1] = ('t', flat[-1][1] + node[1])
                return
        flat.append(node)

    for node in inlines:
        kind = node[0]
        if kind in ('b', 'i', 's'):
            add((kind, _norm_inlines(node[1], preserve)))
        elif kind == 'a':
            add(('a', node[1], node[2]))
        else:
            add(node)
    # whitespace around breaks and at both ends is not significant
    out = []
    for idx, node in enumerate(flat):
        if node[0] == 't':
            text = _WS_RE.sub(' ', node[1])
            before = out[-1][0] if out else None
            after = flat[idx + 1][0] if idx + 1 < len(flat) else None
            if before in (None, 'sb', 'hb'):
                text = text.lstrip()
            if after in (None, 'sb', 'hb'):
                text = text.rstrip()
            if not text:
                continue
            node = ('t', text)
        out.append(node)
    while out and out[-1][0] == 'sb':
        out.pop()
    while out and out[0][0] == 'sb':
        out.pop(0)
    # merge text split by removed nodes
    merged = []
    for node in out:
        if node[0] == 't' and merged and merged[-1][0] == 't':
            merged[-1] = ('t', merged[-1][1] + node[1])
        else:
            merged.append(node)
    return merged


def _norm_blocks(blocks, preserve):
    out = []
    for block in blocks:
        kind = block[0]
        if kind == 'p':
            inl = _norm_inlines(block[1], preserve)
            if inl:
                out.append(('p', inl))
        elif kind == 'h':
            out.append(('h', block[1], _norm_inlines(block[2], preserve)))
        elif kind == 'quote':
            out.append(('quote', _norm_blocks(block[1], preserve)))
        elif kind == 'list':
            items = [(_norm_inlines(item[0], preserve),
                      _norm_blocks(item[1], preserve))
                     for item in block[3]]
            out.append(('list', block[1], block[2] if block[1] else 1,
                        items))
        elif kind in ('code', 'raw', 'hr'):
            out.append(block)
        elif kind == 'table':
            out.append(('table',
                        [_norm_inlines(c, preserve) for c in block[1]],
                        [[_norm_inlines(c, preserve) for c in row]
                         for row in block[2]]))
    return out


def _first_difference(source, result):
    """Return a short description of the first block that differs."""
    for src, res in zip(source, result):
        if src != res:
            return _block_summary(src)
    longer = source if len(source) > len(result) else result
    if len(source) != len(result) and longer:
        return _block_summary(longer[min(len(source), len(result))])
    return ''


def _block_summary(block):
    kind = block[0]
    if kind in ('p', 'h'):
        text = _text_of(block[-1])
    elif kind in ('code', 'raw'):
        text = block[1]
    elif kind == 'quote':
        text = _first_text(block[1])
    elif kind == 'list':
        text = _text_of(block[3][0][0]) if block[3] else ''
    elif kind == 'table':
        text = ' | '.join(_text_of(c) for c in block[1])
    else:
        text = ''
    text = ' '.join(text.split())
    return text[:40] + ('...' if len(text) > 40 else '')


def _first_text(blocks):
    for block in blocks:
        return _block_summary(block)
    return ''


# ---------------------------------------------------------------------------
# Markdown reader

_md_parser = None


def _rectangular_table(table, state, start_line, end_line, silent):
    first_token = len(state.tokens)
    if not table(state, start_line, end_line, silent):
        return False
    if not silent:
        # While the rule is running, these offsets exclude the surrounding
        # quote or list markers. The emitted cells may already be padded
        # or truncated to the width of the header.
        widths = []
        for line in range(start_line + 2, state.line):
            start = state.bMarks[line] + state.tShift[line]
            cells = re.split(r'(?<!\\)\|', state.src[start:state.eMarks[line]]
                             .strip())
            widths.append(len(cells) - (cells[0] == '') - (cells[-1] == ''))
        state.tokens[first_token].meta['body_widths'] = widths
    return True


def markdown_available():
    """Whether the optional `markdown-it-py` package is installed."""
    return importlib.util.find_spec('markdown_it') is not None


def _get_md_parser():
    global _md_parser
    if _md_parser is None:
        try:
            from markdown_it import MarkdownIt
        except ModuleNotFoundError as e:
            if e.name != 'markdown_it':
                raise
            _unsupported(_("Markdown editing is unavailable. Ask the site "
                           "administrator to install markdown-it-py."))
        from markdown_it.rules_block.table import table

        md = MarkdownIt('commonmark', {'store_labels': True}) \
            .enable(['table', 'strikethrough'])
        md.block.ruler.at('table', partial(_rectangular_table, table),
                          {'alt': ['paragraph', 'reference']})
        # Keep destinations as typed; Trac handles URLs by itself.
        md.normalizeLink = lambda url: url
        md.normalizeLinkText = lambda text: text
        _md_parser = md
    return _md_parser


class _HTMLFragment(HTMLParser):
    """Read embedded HTML as formatting and text, without emitting HTML."""

    _void = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img',
                       'input', 'link', 'meta', 'param', 'source', 'track',
                       'wbr'))
    _discard = frozenset(('script', 'style', 'iframe', 'template'))
    _emphasis = {'b': 'b', 'strong': 'b', 'i': 'i', 'em': 'i', 's': 's',
                 'strike': 's', 'del': 's'}
    _headings = {'h%d' % n: n for n in range(1, 7)}
    _containers = frozenset(('article', 'aside', 'details', 'div', 'figure',
                             'figcaption', 'footer', 'header', 'main', 'p',
                             'section', 'summary'))
    _link_schemes = frozenset(('http', 'https', 'mailto', 'ticket', 'comment',
                               'wiki', 'attachment', 'raw-attachment'))

    def __init__(self, text):
        super().__init__()
        self.nodes = []
        self._stack = [('', {}, self.nodes)]
        try:
            self.feed(text)
            self.close()
        except AssertionError:
            _unsupported(_("The HTML contains a malformed declaration."))

    def _append_tag(self, name, attrs):
        node = (name, {key: value or '' for key, value in attrs}, [])
        self._stack[-1][2].append(node)
        return node

    def handle_starttag(self, name, attrs):
        if name == 'li':
            # The end tag of an HTML list item is optional.
            for ancestor, *_rest in reversed(self._stack):
                if ancestor in ('ul', 'ol'):
                    break
                if ancestor == 'li':
                    self.handle_endtag('li')
                    break
        node = self._append_tag(name, attrs)
        if name not in self._void:
            if len(self._stack) > _MAX_WIKI_NESTING:
                _unsupported(_("The HTML has too many nested tags."))
            self._stack.append(node)

    def handle_startendtag(self, name, attrs):
        self._append_tag(name, attrs)

    def handle_endtag(self, name):
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index][0] == name:
                del self._stack[index:]
                break

    def handle_data(self, data):
        self._stack[-1][2].append(data)

    def inlines(self, nodes):
        for node in nodes:
            if isinstance(node, str):
                yield ('t', node)
                continue
            name, attrs, children = node
            if name in self._discard:
                continue
            if name == 'br':
                yield ('hb',)
                continue
            if name == 'img':
                src = attrs.get('src', '')
                alt = attrs.get('alt', '')
                if _valid_image_src(src) and not re.search(r'[,()\[\]]', src):
                    yield ('img', src, alt, attrs.get('title', ''))
                elif alt:
                    yield ('t', alt)
                continue
            inner = list(self.inlines(children))
            if name in self._emphasis and _text_of(inner).strip():
                yield (self._emphasis[name], inner)
            elif name == 'code' and _text_of(inner).strip():
                yield ('c', _WS_RE.sub(' ', _text_of(inner)).strip())
            elif name == 'a' and self._link(attrs.get('href', ''), inner):
                yield ('a', attrs['href'], _text_of(inner).strip())
            else:
                yield from inner

    def _link(self, href, inner):
        label = _text_of(inner).strip()
        scheme, colon, _ = href.partition(':')
        return (label and ']' not in label and _LINK_TARGET_RE.fullmatch(href)
                and (not colon or scheme.lower() in self._link_schemes)
                and all(node[0] != 'img' for node in inner))

    def blocks(self, nodes):
        pending = []
        for node in nodes:
            name = '' if isinstance(node, str) else node[0]
            if name in self._containers or name in self._headings or \
                    name in ('blockquote', 'hr', 'ol', 'ul', 'pre', 'table'):
                if pending:
                    yield ('p', list(self.inlines(pending)))
                    pending = []
                _, attrs, children = node
                if name in self._containers:
                    yield from self.blocks(children)
                elif name in self._headings:
                    yield ('h', self._headings[name],
                           list(self.inlines(children)))
                elif name == 'blockquote':
                    yield ('quote', list(self.blocks(children)))
                elif name == 'hr':
                    yield ('hr',)
                elif name == 'pre':
                    code = self._plain(children).removeprefix('\n')
                    if code:
                        yield ('code', code if code.endswith('\n')
                               else code + '\n', '')
                elif name == 'table':
                    yield from self._table(children)
                else:
                    yield from self._list(name, attrs, children)
            else:
                pending.append(node)
        if pending:
            yield ('p', list(self.inlines(pending)))

    def _plain(self, nodes):
        return ''.join(node if isinstance(node, str) else self._plain(node[2])
                       for node in nodes
                       if isinstance(node, str) or node[0] not in self._discard)

    def _list(self, name, attrs, children):
        items = []
        for child in children:
            if isinstance(child, str) or child[0] != 'li':
                continue
            nested, body = [], []
            for node in child[2]:
                if not isinstance(node, str) and node[0] in ('ul', 'ol'):
                    nested.append(node)
                else:
                    body.append(node)
            inlines = _norm_inlines(self.inlines(body), False)
            lists = [block for block in self.blocks(nested)
                     if block[0] == 'list']
            if inlines:
                items.append((inlines, lists))
            else:
                yield from lists
        if items:
            start = attrs.get('start', '')
            start = int(start) if re.fullmatch(r'[1-9][0-9]{0,8}', start) else 1
            yield ('list', name == 'ol', start, items)

    def _table(self, children):
        rows = []
        for node in children:
            if isinstance(node, str):
                continue
            name, _, content = node
            if name in ('thead', 'tbody', 'tfoot'):
                rows.extend(n for n in content
                            if not isinstance(n, str) and n[0] == 'tr')
            elif name == 'tr':
                rows.append(node)
            elif name == 'caption':
                yield ('p', list(self.inlines(content)))
        tags = [[cell for cell in row[2] if not isinstance(cell, str)
                 and cell[0] in ('td', 'th')] for row in rows]
        cells = [[list(self.inlines(cell[2])) for cell in row] for row in tags]
        if tags and tags[0] and all(cell[0] == 'th' for cell in tags[0]) and \
                all(len(row) == len(tags[0]) for row in tags) and \
                not any(n[0] == 'hb' for row in cells for c in row for n in c):
            yield ('table', cells[0], cells[1:])
        else:
            # The shared table model needs a rectangular table with a header.
            for row in cells:
                line = []
                for cell in row:
                    if line:
                        line.append(('t', ' | '))
                    line.extend(cell)
                yield ('p', line)


class _MarkdownReader(object):

    def __init__(self, languages, preserve):
        self.languages = languages
        self.preserve = preserve

    def parse(self, text):
        env = {}
        tokens = _get_md_parser().parse(text, env)
        used_references = {child.meta.get('label') for token in tokens
                           for child in token.children or ()}
        if env.get('references', {}).keys() - used_references:
            _unsupported(_("Reference link definitions are not supported. "
                           "Use an inline link instead."))
        blocks, idx = self._blocks(tokens, 0, None)
        return _norm_blocks(blocks, self.preserve)

    # Blocks

    def _blocks(self, tokens, idx, end):
        blocks = []
        while idx < len(tokens):
            tok = tokens[idx]
            ttype = tok.type
            if end and ttype == end:
                return blocks, idx + 1
            if ttype == 'paragraph_open':
                blocks.append(('p', self._inlines(tokens[idx + 1].children)))
                idx += 3
            elif ttype == 'heading_open':
                level = int(tok.tag[1:])
                blocks.append(('h', level,
                               self._inlines(tokens[idx + 1].children)))
                idx += 3
            elif ttype == 'blockquote_open':
                inner, idx = self._blocks(tokens, idx + 1,
                                          'blockquote_close')
                blocks.append(('quote', inner))
            elif ttype in ('bullet_list_open', 'ordered_list_open'):
                node, idx = self._list(tokens, idx)
                blocks.append(node)
            elif ttype in ('fence', 'code_block'):
                language = tok.info.strip()
                if language == _WIKI_FENCE:
                    text = tok.content[:-1] if tok.content.endswith('\n') \
                           else tok.content
                    if not text.strip():
                        _unsupported(_("Empty code blocks are not "
                                       "supported."))
                    blocks.append(('raw', text))
                    idx += 1
                    continue
                if not tok.content:
                    _unsupported(_("Empty code blocks are not supported."))
                blocks.append(('code', tok.content,
                               self.languages.label(language)))
                idx += 1
            elif ttype == 'table_open':
                node, idx = self._table(tokens, idx)
                blocks.append(node)
            elif ttype == 'hr':
                blocks.append(('hr',))
                idx += 1
            elif ttype == 'html_block':
                fragment = _HTMLFragment(tok.content)
                blocks.extend(fragment.blocks(fragment.nodes))
                idx += 1
            else:
                _unsupported(_("Unsupported Markdown syntax: %(name)s",
                               name=ttype))
        return blocks, idx

    def _list(self, tokens, idx):
        open_tok = tokens[idx]
        ordered = open_tok.type == 'ordered_list_open'
        close = open_tok.type.replace('_open', '_close')
        start = 1
        if ordered:
            start = int(open_tok.attrGet('start') or 1)
        items = []
        idx += 1
        while tokens[idx].type != close:
            if tokens[idx].type != 'list_item_open':
                _unsupported(_("Unsupported Markdown syntax: %(name)s",
                               name=tokens[idx].type))
            inner, idx = self._blocks(tokens, idx + 1, 'list_item_close')
            if not inner or inner[0][0] != 'p' or \
                    any(b[0] != 'list' for b in inner[1:]):
                _unsupported(_("List items must be a single paragraph, "
                               "optionally followed by nested lists."))
            items.append((inner[0][1], inner[1:]))
        return ('list', ordered, start, items), idx + 1

    def _table(self, tokens, idx):
        rows = []
        row = None
        start = idx
        idx += 1
        while tokens[idx].type != 'table_close':
            tok = tokens[idx]
            if tok.type == 'tr_open':
                row = []
            elif tok.type == 'tr_close':
                rows.append(row)
            elif tok.type in ('th_open', 'td_open'):
                if tok.attrGet('style'):
                    _unsupported(_("Column alignment in tables is not "
                                   "supported."))
                row.append(self._inlines(tokens[idx + 1].children))
                idx += 2
            idx += 1
        if not rows:
            _unsupported(_("Tables need a header row."))
        # cells beyond the header are dropped by the parser, don't lose them
        if any(width != len(rows[0])
               for width in tokens[start].meta['body_widths']):
            _unsupported(_("Table rows must all have the same number of "
                           "cells."))
        for row in rows:
            for cell in row:
                if any(n[0] in ('hb', 'sb') for n in cell):
                    _unsupported(_("Line breaks in table cells are not "
                                   "supported."))
        return ('table', rows[0], rows[1:]), idx + 1

    # Inlines

    def _inlines(self, children):
        if any(tok.type == 'html_inline' for tok in children or ()):
            parser = _get_md_parser()
            options = {**parser.options, 'breaks': self.preserve}
            html = parser.renderer.renderInline(children, options, {})
            fragment = _HTMLFragment(html)
            return list(fragment.inlines(fragment.nodes))
        stack = [[]]
        info = [None]
        for tok in children or ():
            ttype = tok.type
            if ttype in ('text', 'text_special'):
                if _IMAGE_LIKE_RE.search(tok.content):
                    _unsupported(_("Image sizes are not supported."))
                if stack[-1] and stack[-1][-1][0] == 'img' and \
                        tok.content.startswith('{'):
                    _unsupported(_("Image attributes are not supported."))
                stack[-1].append(('t', tok.content))
            elif ttype == 'softbreak':
                stack[-1].append(('sb',))
            elif ttype == 'hardbreak':
                stack[-1].append(('hb',))
            elif ttype == 'code_inline':
                stack[-1].append(('c', tok.content))
            elif ttype in ('em_open', 'strong_open', 's_open'):
                stack.append([])
                info.append(ttype[:-5])
            elif ttype in ('em_close', 'strong_close', 's_close'):
                inner = stack.pop()
                info.pop()
                stack[-1].append(({'em_close': 'i', 'strong_close': 'b',
                                   's_close': 's'}[ttype], inner))
            elif ttype == 'link_open':
                stack.append([])
                info.append(tok)
            elif ttype == 'link_close':
                inner = stack.pop()
                open_tok = info.pop()
                stack[-1].append(self._link(open_tok, inner))
            elif ttype == 'image':
                stack[-1].append(self._image(tok))
            else:
                _unsupported(_("Unsupported Markdown syntax: %(name)s",
                               name=ttype))
        return stack[0]

    def _link(self, tok, inner):
        if tok.attrGet('title'):
            _unsupported(_("Link titles are not supported."))
        href = tok.attrGet('href') or ''
        label = _label_text(inner, 'link')
        if tok.markup == 'autolink':
            # <target> is a link without a label
            if not _LINK_TARGET_RE.match(href) or ' ' in href:
                _unsupported(_("Link targets must be a URL or a Trac link: "
                               "%(target)s", target=href))
            return ('a', href, None if label == href else label)
        if not _LINK_TARGET_RE.match(href):
            _unsupported(_("Link targets must be a URL or a Trac link: "
                           "%(target)s", target=href))
        if not label.strip():
            _unsupported(_("Links need a label."))
        return ('a', href, label)

    def _image(self, tok):
        src = tok.attrGet('src') or ''
        if not _valid_image_src(src):
            _unsupported(_("Image sources must be a web URL or the name of "
                           "an attachment of the ticket: %(src)s", src=src))
        alt = ''.join(c.content for c in tok.children or ()
                      if c.type in ('text', 'text_special', 'code_inline'))
        return ('img', src, alt, tok.attrGet('title') or '')


# ---------------------------------------------------------------------------
# Wiki reader

_TABLE_SEP_RE = re.compile(r'(?<!!)=?(?:\|\|)+=?')
_LIST_RE = re.compile(r'(\s*)(?:([-*\u2022])|(\d+)\.)\s+(?=\S)')
_ALPHA_LIST_RE = re.compile(r'\s*(?:[a-zA-Z]|[ivxIVX]{1,5})\.\s')
_HR_RE = re.compile(r'-{4,}\s*$')
_HEADING_RE = re.compile(r'(={1,6})\s+(.*?)\s*$')
_IMAGE_RE = re.compile(r'\[\[Image\((.*)\)\]\]$')
_SPLIT_ARGS_RE = re.compile(r'''((?:[^,"']|"[^"]*"|'[^']*')+)''')

_ESCAPED = {'bolditalic', 'bold', 'bold_wc', 'italic', 'italic_wc',
            'underline', 'strike', 'subscript', 'superscript', 'inlinecode',
            'inlinecode2', 'lhref', 'anchor', 'macrolink', 'linebreak_wc',
            'table_cell'}
_FORMAT_TOKENS = {'bold': 'b', 'bold_wc': 'b', 'italic': 'i',
                  'italic_wc': 'i', 'strike': 's', 'bolditalic': 'bi'}


def _match_type(fullmatch, helpers):
    for itype, match in fullmatch.groupdict().items():
        if match and itype not in helpers:
            return itype, match
    return None, None


class _WikiReader(object):

    def __init__(self, env, languages, preserve):
        self.languages = languages
        self.preserve = preserve
        self.wiki = WikiSystem(env)
        self.parser = WikiParser(env)
        self.rules = self.parser.rules
        self.helpers = self.parser.helper_patterns

    def parse(self, text):
        lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        return _norm_blocks(self._blocks(lines), self.preserve)

    # Blocks

    def _blocks(self, lines, depth=0):
        blocks = []
        para = []
        para_start = 0
        idx = 0

        def raw(start, end):
            """Keep lines the Markdown can't express as Trac Wiki text."""
            text = '\n'.join(lines[start:end]).rstrip('\n')
            blocks.append(('raw', text))

        def flush():
            if para:
                try:
                    blocks.append(('p', self._join_lines(para)))
                except _Unsupported:
                    raw(para_start, para_start + len(para))
                del para[:]

        while idx < len(lines):
            line = lines[idx]
            if not line.strip():
                flush()
                idx += 1
                continue
            if '}}}' not in line:
                start = WikiParser._startblock_re.match(line)
                if start:
                    flush()
                    try:
                        node, end = self._code(lines, idx, start)
                    except _Unsupported:
                        end = self._code_end(lines, idx)
                        raw(idx, end)
                    else:
                        blocks.append(node)
                    idx = end
                    continue
            if line.strip().startswith('>'):
                if depth >= _MAX_WIKI_NESTING:
                    _unsupported(_("The text has too many nested blocks."))
                flush()
                quoted = []
                while idx < len(lines) and lines[idx].strip().startswith('>'):
                    text = lines[idx]
                    quoted.append(text[text.find('>') + 1:])
                    idx += 1
                if all(not l or l[0] in '> ' for l in quoted):
                    quoted = [l[bool(l and l[0] == ' '):] for l in quoted]
                blocks.append(('quote', self._blocks(quoted, depth + 1)))
                continue
            line = line.replace('\t', ' ' * 8)
            if line.startswith('----'):
                flush()
                if _HR_RE.match(line):
                    blocks.append(('hr',))
                else:
                    raw(idx, idx + 1)
                idx += 1
                continue
            if line.startswith('||'):
                flush()
                end = idx
                while end < len(lines) and lines[end].startswith('||'):
                    end += 1
                try:
                    node, _end = self._table(lines, idx)
                except _Unsupported:
                    raw(idx, end)
                else:
                    blocks.append(node)
                idx = end
                continue
            if line.startswith(' ') and not _LIST_RE.match(line):
                # indented text, definition lists and lists with letters
                flush()
                end = idx
                while end < len(lines) and lines[end].strip() and \
                        lines[end].replace('\t', ' ' * 8).startswith(' ') \
                        and not _LIST_RE.match(
                            lines[end].replace('\t', ' ' * 8)):
                    end += 1
                raw(idx, end)
                idx = end
                continue
            if _LIST_RE.match(line):
                flush()
                end = self._list_end(lines, idx)
                try:
                    node, parsed_end = self._list(lines, idx)
                except _Unsupported:
                    raw(idx, end)
                else:
                    if parsed_end == end:
                        blocks.extend(node)
                    else:
                        raw(idx, end)
                idx = end
                continue
            heading = _HEADING_RE.match(line)
            if heading:
                flush()
                try:
                    blocks.append(self._heading(heading))
                except _Unsupported:
                    raw(idx, idx + 1)
                idx += 1
                continue
            if re.match(r'\|-', line.strip()):
                flush()
                raw(idx, idx + 1)
                idx += 1
                continue
            if not para:
                para_start = idx
            para.append(line)
            idx += 1
        flush()
        return blocks

    def _code_end(self, lines, idx):
        """Return the index after the code block starting at `idx`."""
        depth = 1
        idx += 1
        while idx < len(lines):
            line = lines[idx]
            if '}}}' not in line and WikiParser._startblock_re.match(line):
                depth += 1
            elif line.strip() == '}}}':
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
        return len(lines)

    def _list_end(self, lines, idx):
        """Return the index after the list starting at `idx`."""
        indent = len(_LIST_RE.match(lines[idx].replace('\t', ' ' * 8))
                     .group(1))
        while idx < len(lines):
            source = lines[idx]
            line = source.replace('\t', ' ' * 8)
            match = _LIST_RE.match(line)
            if match:
                indent = min(indent, len(match.group(1)))
            elif '}}}' not in source and WikiParser._startblock_re.match(
                    source):
                # The formatter leaves the list item open across a code block.
                idx = self._code_end(lines, idx)
                continue
            elif source.strip().startswith('>'):
                if source.find('>') < indent:
                    break
                while idx < len(lines) and lines[idx].strip().startswith('>'):
                    idx += 1
                continue
            elif not (line.startswith(' ') and line.strip()):
                break
            idx += 1
        return idx

    def _heading(self, match):
        depth = len(match.group(1))
        text = match.group(2)
        text = re.sub(r'\s*=+$', '', text) if text.endswith('=') else text
        if re.search(r'\s#[\w:.-]+$', ' ' + text):
            _unsupported(_("Heading anchors are not supported."))
        return ('h', depth, self._inline_line(text.strip()))

    def _code(self, lines, idx, start):
        prefix = lines[idx].split(WikiParser.STARTBLOCK, 1)[0]
        processor = start
        header = lines[idx]
        depth = 1
        buf = []
        idx += 1
        if not start.group(2) and idx < len(lines):
            directive = WikiParser._processor_re.match(lines[idx])
            if directive:
                processor = directive
                header = lines[idx]
                prefix = directive.group(1)
                idx += 1
        language = processor.group(2) or ''
        if language:
            if header[processor.end():].strip():
                _unsupported(_("This Wiki processor cannot be converted."))
            if language == 'default':
                language = ''
            elif language.startswith(_PYGMENTS_PREFIX):
                language = self.languages.label(
                    language.removeprefix(_PYGMENTS_PREFIX))
                if not language:
                    _unsupported(_("This Wiki processor cannot be converted."))
            elif not self.languages.legacy(language) or \
                    not self.languages.label(language):
                _unsupported(_("This Wiki processor cannot be converted."))
        while idx < len(lines):
            line = lines[idx]
            if '}}}' not in line and WikiParser._startblock_re.match(line):
                depth += 1
            elif line.strip() == '}}}':
                depth -= 1
                if depth == 0:
                    break
            buf.append(line)
            idx += 1
        else:
            _unsupported(_("The code block is not closed."))
        if depth != 0 or any('{{{' in l.strip()[:3] and
                             WikiParser._startblock_re.match(l)
                             for l in buf):
            _unsupported(_("Nested code blocks are not supported."))
        if not buf:
            _unsupported(_("Empty code blocks are not supported."))
        if prefix and all(not line or line.startswith(prefix) for line in buf):
            buf = [line[len(prefix):] for line in buf]
        return ('code', ''.join(line + '\n' for line in buf), language), idx + 1

    def _table(self, lines, idx):
        rows = []
        while idx < len(lines) and lines[idx].startswith('||'):
            rows.append(self._table_row(lines[idx]))
            idx += 1
        header = rows[0]
        if any(kind != 'th' for kind, _c in header):
            _unsupported(_("Tables need a header row as the first row."))
        for row in rows[1:]:
            if any(kind != 'td' for kind, _c in row):
                _unsupported(_("Header cells are only supported in the "
                               "first row of a table."))
        if any(len(r) != len(header) for r in rows):
            _unsupported(_("Table rows must all have the same number of "
                           "cells."))
        return ('table', [c for _k, c in header],
                [[c for _k, c in row] for row in rows[1:]]), idx

    def _table_row(self, line):
        line = line.rstrip()
        if line.endswith('\\'):
            _unsupported(_("Table rows continued on the next line are not "
                           "supported."))
        seps = list(_TABLE_SEP_RE.finditer(line))
        cells = []
        for pos, sep in enumerate(seps):
            end = seps[pos + 1].start() if pos + 1 < len(seps) else len(line)
            raw = line[sep.end():end]
            pipes = len(sep.group().strip('='))
            if pipes > 2 and (pos + 1 < len(seps) or raw.strip()):
                _unsupported(_("Merged table cells are not supported."))
            if pos + 1 == len(seps) and not raw.strip():
                break
            if raw.strip():
                if raw.startswith(' ') != raw.endswith(' ') or \
                        raw.startswith('  ') and raw.endswith('  '):
                    _unsupported(_("Column alignment in tables is not "
                                   "supported."))
            kind = 'th' if sep.group().endswith('=') else 'td'
            cells.append((kind, self._inline_range(line, sep.end(), end)))
        if not cells or line[:2] != '||':
            _unsupported(_("Unsupported table syntax."))
        return cells

    def _list(self, lines, idx):
        """Read a list; returns (blocks, next index)."""
        root = []                 # [(indent, ordered, start, items)]
        stack = []                # open lists, deepest last
        last_items = []

        def new_list(indent, ordered, start):
            if len(stack) >= _MAX_WIKI_NESTING:
                _unsupported(_("The text has too many nested blocks."))
            node = [indent, ordered, start, []]
            if stack:
                parent_item = stack[-1][3][-1]
                parent_item[1].append(node)
            else:
                root.append(node)
            stack.append(node)
            return node

        while idx < len(lines):
            line = lines[idx].replace('\t', ' ' * 8)
            match = _LIST_RE.match(line)
            if not match:
                if _ALPHA_LIST_RE.match(line):
                    _unsupported(_("Lists with letters or roman numerals "
                                   "are not supported."))
                if line.startswith(' ') and line.strip() and \
                        not line.strip().startswith('>') and \
                        not WikiParser._startblock_re.match(line):
                    stack[-1][3][-1][2].append(line)
                    idx += 1
                    continue
                break
            indent = len(match.group(1))
            number = match.group(3)
            if number and len(number) > 9:
                _unsupported(_("The list start number is too long."))
            ordered = number is not None
            start = int(number) if ordered else 1
            while stack and stack[-1][0] > indent:
                stack.pop()
            if stack and stack[-1][0] == indent and stack[-1][1] != ordered:
                stack.pop()
            if not stack or stack[-1][0] < indent:
                node = new_list(indent, ordered, start)
            else:
                node = stack[-1]
            item = [None, [], [line[match.end():]]]
            node[3].append(item)
            idx += 1
        return [self._list_node(n) for n in root], idx

    def _list_node(self, node):
        indent, ordered, start, items = node
        out = []
        for item in items:
            inl = self._join_lines([l.strip() for l in item[2]])
            out.append((inl, [self._list_node(n) for n in item[1]]))
        return ('list', ordered, start, out)

    # Inlines

    def _join_lines(self, lines):
        result = []
        for pos, line in enumerate(lines):
            nodes = self._inline_line(line.strip())
            result.extend(nodes)
            if pos + 1 < len(lines) and not (nodes and nodes[-1][0] == 'hb'):
                result.append(('sb',))
        if result and result[-1][0] == 'hb':
            # Markdown has no hard break at the end of a paragraph.
            raise _Unsupported
        return result

    def _inline_line(self, text):
        return self._inline_range(text, 0, len(text))

    def _inline_range(self, text, start, end):
        out = []
        stack = [(None, out)]

        def add_text(value):
            if value:
                stack[-1][1].append(('t', value))

        pos = start
        for fullmatch in self.rules.finditer(text, start, end):
            add_text(text[pos:fullmatch.start()])
            pos = fullmatch.end()
            itype, match = _match_type(fullmatch, self.helpers)
            if match[0] == '!':
                add_text(match[1:])
            elif itype in _FORMAT_TOKENS:
                kind = _FORMAT_TOKENS[itype]
                if stack[-1][0] == (kind, itype):
                    _k, inner = stack.pop()
                    if kind == 'bi':
                        # the same model as of ***text*** in Markdown
                        stack[-1][1].append(('i', [('b', inner)]))
                    else:
                        stack[-1][1].append((kind, inner))
                elif any(s[0] == (kind, itype) for s in stack):
                    _unsupported(_("Overlapping bold and italic text is "
                                   "not supported."))
                else:
                    stack.append(((kind, itype), []))
            elif itype in ('inlinecode', 'inlinecode2'):
                code = fullmatch.group('inline' if itype == 'inlinecode'
                                       else 'inline2')
                stack[-1][1].append(('c', code))
            elif itype == 'lhref':
                stack[-1][1].append(self._lhref(fullmatch))
            elif itype == 'macrolink':
                stack[-1][1].append(self._macro(match))
            elif itype == 'linebreak_wc':
                stack[-1][1].append(('hb',))
            elif itype in ('underline', 'subscript', 'superscript'):
                _unsupported(_("Unsupported text style: %(markup)s",
                               markup=match))
            elif itype == 'anchor':
                _unsupported(_("Anchors are not supported."))
            elif itype == 'table_cell':
                add_text(match)
            elif itype in ('heading', 'list', 'definition', 'indent',
                           'table_row_sep'):
                add_text(match)
            else:
                # email, bracketed and short TracLinks, WikiPageNames,
                # #123 and friends: left as text, Trac links them itself
                add_text(match)
        add_text(text[pos:end])
        if len(stack) != 1:
            _unsupported(_("Bold or italic text is not closed."))
        return out

    def _lhref(self, fullmatch):
        rel = fullmatch.group('rel')
        ns = fullmatch.group('lns')
        target = fullmatch.group('ltgt')
        label = fullmatch.group('label')
        if rel:
            target = rel
        elif ns:
            target = ns + ':' + (target or '')
        if target.count(' '):
            _unsupported(_("Link targets with spaces are not supported."))
        label = unquote_label(label.strip()) if label else None
        return ('a', target, label or None)

    def _macro(self, match):
        if match in ('[[BR]]', '[[br]]'):
            return ('hb',)
        m = _IMAGE_RE.match(match)
        if not m:
            _unsupported(_("Unsupported macro or link: %(markup)s",
                           markup=match))
        args = [a.strip() for a in _SPLIT_ARGS_RE.split(m.group(1))[1::2]]
        if not args:
            _unsupported(_("Unsupported macro or link: %(markup)s",
                           markup=match))
        src = args.pop(0)
        if not _valid_image_src(src):
            _unsupported(_("Image sources must be a web URL or the name of "
                           "an attachment of the ticket: %(src)s", src=src))
        nolink = False
        alt = title = ''
        for arg in args:
            if arg == 'nolink':
                nolink = True
                continue
            kv = re.match(r'(alt|title)=(.*)$', arg, re.S)
            if not kv:
                _unsupported(_("Unsupported image option: %(option)s",
                               option=arg))
            value = kv.group(2)
            quoted = re.match(r'(["\'])(.*)\1$', value, re.S)
            if quoted:
                value = quoted.group(2)
            if kv.group(1) == 'alt':
                alt = value
            else:
                title = value
        if not nolink:
            _unsupported(_("Images with a link are not supported. Add "
                           "nolink to the Image macro."))
        return ('img', src, alt, title)


# ---------------------------------------------------------------------------
# Writers

class _MarkdownWriter(object):

    _text_re = re.compile(r'([\\`*_\[\]<>&|~])')

    def __init__(self, preserve):
        self.preserve = preserve

    def write(self, blocks):
        return self._blocks(blocks) + ('\n' if blocks else '')

    def _blocks(self, blocks):
        parts = []
        previous_list = None
        alternate = False
        for block in blocks:
            list_type = block[1] if block[0] == 'list' else None
            # A blank line alone does not separate lists in Markdown when
            # both use the same marker.
            alternate = list_type is not None and \
                previous_list == list_type and not alternate
            parts.append(self._block(block, alternate))
            previous_list = list_type
        return '\n\n'.join(parts)

    def _block(self, block, alternate):
        kind = block[0]
        if kind == 'p':
            return self._lines(self._inlines(block[1]))
        if kind == 'h':
            return '#' * block[1] + ' ' + \
                   self._inlines(block[2]).replace('\n', ' ')
        if kind == 'quote':
            inner = self._blocks(block[1])
            return '\n'.join('> ' + l if l else '>'
                             for l in inner.split('\n'))
        if kind == 'list':
            return self._list(block, alternate)
        if kind == 'code':
            body = block[1]
            runs = [len(m) for m in _FENCE_RE.findall(body)]
            fence = '`' * max(3, max(runs or [0]) + 1)
            return '%s%s\n%s%s' % (fence, block[2], body, fence)
        if kind == 'table':
            return self._table(block)
        if kind == 'hr':
            return '---'
        if kind == 'raw':
            runs = [len(m) for m in _FENCE_RE.findall(block[1])]
            fence = '`' * max(3, max(runs or [0]) + 1)
            return '%s%s\n%s\n%s' % (fence, _WIKI_FENCE, block[1], fence)
        raise AssertionError(kind)

    def _lines(self, text):
        """Escape characters that would start a block at a line start."""
        out = []
        for line in text.split('\n'):
            line = re.sub(r'^(\s*)([#>+=-])', r'\1\\\2', line)
            line = re.sub(r'^(\s*\d+)([.)])', r'\1\\\2', line)
            out.append(line)
        return '\n'.join(out)

    def _list(self, block, alternate=False):
        _kind, ordered, start, items = block
        out = []
        for num, (inl, subs) in enumerate(items):
            if ordered:
                delimiter = ')' if alternate else '.'
                marker = '%d%s ' % (start + num, delimiter)
            else:
                marker = '+ ' if alternate else '- '
            pad = ' ' * len(marker)
            text = self._lines(self._inlines(inl)).split('\n')
            lines = [marker + text[0]] + [pad + l for l in text[1:]]
            for sub in subs:
                lines.extend(pad + l for l in self._list(sub).split('\n'))
            out.append('\n'.join(lines))
        return '\n'.join(out)

    def _table(self, block):
        _kind, header, rows = block

        def row(cells):
            return '| ' + ' | '.join(
                self._inlines(c).replace('|', '\\|') or ' '
                for c in cells) + ' |'
        lines = [row(header), '| ' + ' | '.join('---' for _ in header) + ' |']
        lines.extend(row(r) for r in rows)
        return '\n'.join(lines)

    def _inlines(self, inlines):
        return ''.join(self._inline(n) for n in inlines)

    def _inline(self, node):
        kind = node[0]
        if kind == 't':
            return self._text_re.sub(r'\\\1', node[1])
        if kind == 'b':
            return '**' + self._inlines(node[1]) + '**'
        if kind == 'i':
            return '*' + self._inlines(node[1]) + '*'
        if kind == 's':
            return '~~' + self._inlines(node[1]) + '~~'
        if kind == 'c':
            return self._code(node[1])
        if kind == 'a':
            if node[2] is None:
                return '<%s>' % node[1]
            return '[%s](%s)' % (self._text_re.sub(r'\\\1', node[2]),
                                 self._dest(node[1]))
        if kind == 'img':
            alt = self._text_re.sub(r'\\\1', node[2])
            title = ' "%s"' % node[3].replace('\\', '\\\\') \
                                     .replace('"', '\\"') if node[3] else ''
            return '![%s](%s%s)' % (alt, self._dest(node[1]), title)
        if kind == 'sb':
            return '\n'
        if kind == 'hb':
            return '\\\n'
        raise AssertionError(kind)

    @staticmethod
    def _code(text):
        runs = [len(m) for m in _FENCE_RE.findall(text)]
        tick = '`' * (max(runs or [0]) + 1 if runs else 1)
        pad = ' ' if text.startswith('`') or text.endswith('`') or \
                     (text.startswith(' ') and text.endswith(' ') and
                      text.strip()) else ''
        return tick + pad + text + pad + tick

    @staticmethod
    def _dest(dest):
        if re.search(r'[\s()<>]', dest):
            return '<%s>' % dest.replace('<', '%3C').replace('>', '%3E')
        return dest.replace('\\', '\\\\')


class _WikiWriter(object):

    def __init__(self, env, languages, preserve):
        self.languages = languages
        self.preserve = preserve
        parser = WikiParser(env)
        self.rules = parser.rules
        self.helpers = parser.helper_patterns

    def write(self, blocks):
        return '\n\n'.join(self._block(b) for b in blocks) + \
               ('\n' if blocks else '')

    def _block(self, block):
        kind = block[0]
        if kind == 'p':
            return self._inlines(block[1])
        if kind == 'h':
            marks = '=' * block[1]
            return '%s %s %s' % (marks,
                                 self._inlines(block[2]).replace('\n', ' '),
                                 marks)
        if kind == 'quote':
            inner = '\n\n'.join(self._block(b) for b in block[1])
            return '\n'.join('> ' + l if l else '>'
                             for l in inner.split('\n'))
        if kind == 'list':
            return self._list(block, 0)
        if kind == 'code':
            body, language = block[1:]
            if language:
                directive = '#!' + self.languages.processor(language)
            elif WikiParser._processor_re.match(body.partition('\n')[0]):
                # The first line of a plain block is otherwise treated as a
                # Wiki processor directive, not as literal source text.
                directive = '#!default'
            else:
                directive = ''
            return '{{{%s\n%s}}}' % (directive, body)
        if kind == 'table':
            return self._table(block)
        if kind == 'hr':
            return '----'
        if kind == 'raw':
            return block[1]
        raise AssertionError(kind)

    def _list(self, block, depth):
        _kind, ordered, start, items = block
        indent = ' ' * (1 + 2 * depth)
        out = []
        for num, (inl, subs) in enumerate(items):
            marker = '%d. ' % (start if num == 0 else 1) if ordered else '* '
            pad = indent + ' ' * len(marker)
            text = self._inlines(inl).split('\n')
            lines = [indent + marker + text[0]] + [pad + l for l in text[1:]]
            for sub in subs:
                lines.append(self._list(sub, depth + 1))
            out.append('\n'.join(lines))
        return '\n'.join(out)

    def _table(self, block):
        _kind, header, rows = block

        def row(cells, head):
            parts = []
            for c in cells:
                text = self._inlines(c) or ' '
                parts.append(' %s ' % text)
            if head:
                return ''.join('||= %s =' % p.strip() if p.strip() else
                               '||=  =' for p in parts) + '||'
            return '||' + '||'.join(parts) + '||'
        lines = [row(header, True)]
        lines.extend(row(r, False) for r in rows)
        return '\n'.join(lines)

    def _inlines(self, inlines):
        out = []
        for index, node in enumerate(inlines):
            if node[0] == 'hb' and (index + 1 == len(inlines) or
                                    inlines[index + 1][0] == 'hb' or
                                    index > 0 and
                                    inlines[index - 1][0] == 'hb'):
                # Keep consecutive explicit breaks together, including
                # with preserve_newlines enabled.
                out.append('\\\\')
            else:
                out.append(self._inline(node))
        return ''.join(out)

    def _inline(self, node):
        kind = node[0]
        if kind == 't':
            return self._escape(node[1])
        if kind == 'b':
            return '**' + self._inlines(node[1]) + '**'
        if kind == 'i':
            return "''" + self._inlines(node[1]) + "''"
        if kind == 's':
            return '~~' + self._inlines(node[1]) + '~~'
        if kind == 'c':
            if '`' not in node[1] and node[1]:
                return '`' + node[1] + '`'
            return '{{{' + node[1] + '}}}'
        if kind == 'a':
            _kind, target, label = node
            if label is None:
                return '[%s]' % target
            if unquote_label(label) != label:
                quote = "'" if label.startswith('"') else '"'
                label = quote + label + quote
            return '[%s %s]' % (target, label)
        if kind == 'img':
            _kind, src, alt, title = node
            args = [src, 'nolink']
            for key, value in (('alt', alt), ('title', title)):
                if value:
                    if re.search(r'[,"\']|^\s|\s$|^\w+=', value) or \
                            ')' in value:
                        if '"' in value:
                            value = "'%s'" % value
                        else:
                            value = '"%s"' % value
                    args.append('%s=%s' % (key, value))
            return '[[Image(%s)]]' % ', '.join(args)
        if kind == 'sb':
            return '\n'
        if kind == 'hb':
            return '\n' if self.preserve else '\\\\\n'
        raise AssertionError(kind)

    def _escape(self, text):
        out = []
        pos = 0
        for fullmatch in self.rules.finditer(text):
            itype, match = _match_type(fullmatch, self.helpers)
            if itype in _ESCAPED or match[0] == '!':
                out.append(text[pos:fullmatch.start()])
                out.append('!' + match)
                pos = fullmatch.end()
        out.append(text[pos:])
        return ''.join(out)


# ---------------------------------------------------------------------------
# Public API

def _check_conversion_size(text):
    if len(text) > _MAX_CONVERSION_SIZE:
        raise ConversionError(_("The text is too long to convert "
                                "(maximum %(num)s characters).",
                                num=_MAX_CONVERSION_SIZE))
    # A length limit alone permits many costly retries in inline matching.
    # Charge long lines cumulatively while allowing normally wrapped text.
    work = 0
    for line in re.split(r'\r\n?|\n', text):
        length = len(line)
        work += length * max(0, length - 256)
        if work > _MAX_LINE_WORK:
            raise ConversionError(_("The text has too much content on long "
                                    "lines to convert."))


def _convert(source, reader, writer, back_reader, preserve):
    _check_conversion_size(source)
    source = source.replace('\r\n', '\n').replace('\r', '\n')
    try:
        model = reader.parse(source)
    except _Unsupported as e:
        raise ConversionError(str(e))
    result = writer.write(model)
    _check_conversion_size(result)
    try:
        again = back_reader.parse(result)
    except _Unsupported as e:
        raise ConversionError(
            [_("The text can't be converted without changing it: "
               "%(reason)s", reason=str(e))])
    expected = _norm_blocks(model, preserve)
    actual = _norm_blocks(again, preserve)
    if expected != actual:
        where = _first_difference(expected, actual)
        raise ConversionError(
            _("The text can't be converted without changing its content "
              "or formatting: %(where)s", where=where or '-'))
    return result


def markdown_to_wiki(env, text, preserve_newlines=False):
    """Convert Markdown `text` to Trac Wiki text.

    Raises `ConversionError` if the text uses something the Trac Wiki
    can't express or the result can't be read back unchanged.
    """
    languages = _CodeLanguages(env)
    return _convert(text or '', _MarkdownReader(languages, preserve_newlines),
                    _WikiWriter(env, languages, preserve_newlines),
                    _WikiReader(env, languages, preserve_newlines),
                    preserve_newlines)


def wiki_to_markdown(env, text, preserve_newlines=False):
    """Convert Trac Wiki `text` to Markdown.

    Raises `ConversionError` if the text uses something Markdown (with the
    supported syntax) can't express or the result can't be read back
    unchanged.
    """
    languages = _CodeLanguages(env)
    return _convert(text or '', _WikiReader(env, languages, preserve_newlines),
                    _MarkdownWriter(preserve_newlines),
                    _MarkdownReader(languages, preserve_newlines),
                    preserve_newlines)
