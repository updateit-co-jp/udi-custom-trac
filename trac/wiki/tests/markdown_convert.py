# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software.
# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.

import re
import unittest

from trac.mimeview.api import get_pygments_renderer
from trac.test import EnvironmentStub, MockRequest
from trac.ticket.test import insert_ticket
from trac.web.chrome import web_context
from trac.wiki.formatter import format_to_html
from trac.wiki.markdown_convert import (
    ConversionError, markdown_to_wiki, wiki_to_markdown)


class MarkdownConvertTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)

    def tearDown(self):
        self.env.reset_db()

    def to_wiki(self, text, preserve=False):
        return markdown_to_wiki(self.env, text, preserve)

    def to_md(self, text, preserve=False):
        return wiki_to_markdown(self.env, text, preserve)

    def render(self, wiki, preserve=False):
        req = MockRequest(self.env)
        context = web_context(req, 'ticket', 1)
        return str(format_to_html(self.env, context, wiki,
                                  escape_newlines=preserve))

    def assertUnsupported(self, convert, text, expected=None):
        with self.assertRaises(ConversionError) as cm:
            convert(text)
        if expected:
            self.assertIn(expected, ' '.join(cm.exception.messages))

    def require_pygments(self):
        if get_pygments_renderer(self.env) is None:
            self.skipTest('Pygments syntax highlighting is not available')

    # Supported syntax

    def test_empty(self):
        self.assertEqual('', self.to_wiki(''))
        self.assertEqual('', self.to_wiki(' \n'))
        self.assertEqual('', self.to_md(''))

    def test_paragraph_and_headings(self):
        self.assertEqual("= Title =\n\n=== Sub ===\n\nbody\n",
                         self.to_wiki("# Title\n\n### Sub\n\nbody\n"))
        self.assertEqual("# Title\n\n### Sub\n\nbody\n",
                         self.to_md("= Title =\n\n=== Sub ===\n\nbody\n"))
        self.assertEqual("= Setext =\n", self.to_wiki("Setext\n======\n"))

    def test_inline_styles(self):
        self.assertEqual("**b** and ''i'' and `c` and ''**both**''\n",
                         self.to_wiki("**b** and *i* and `c` and ***both***"))
        self.assertEqual("**b** and *i* and `c`\n",
                         self.to_md("'''b''' and ''i'' and {{{c}}}"))
        self.assertEqual("{{{a`b}}}\n", self.to_wiki("`` a`b ``"))

    def test_quote(self):
        self.assertEqual("> a ''b''\n> c\n", self.to_wiki("> a *b*\n> c"))
        self.assertEqual("> a\n>\n> > nested\n",
                         self.to_wiki("> a\n>\n> > nested"))
        self.assertEqual("> a\n>\n> - x\n> - y\n",
                         self.to_md("> a\n>\n>  * x\n>  * y\n"))

    def test_lists(self):
        md = "- one\n- two\n  - nested\n  - nested 2\n- three\n"
        wiki = " * one\n * two\n   * nested\n   * nested 2\n * three\n"
        self.assertEqual(wiki, self.to_wiki(md))
        self.assertEqual(md, self.to_md(wiki))
        md = "1. a\n2. b\n   1. c\n"
        wiki = " 1. a\n 1. b\n   1. c\n"
        self.assertEqual(wiki, self.to_wiki(md))
        self.assertEqual(md, self.to_md(wiki))
        self.assertEqual(" 3. a\n 1. b\n", self.to_wiki("3. a\n4. b"))

    def test_code_block(self):
        self.assertEqual("{{{\nx {{{y\n  z\n}}}\n",
                         self.to_wiki("```\nx {{{y\n  z\n```"))
        self.assertEqual("```\nx\n\ny\n```\n",
                         self.to_md("{{{\nx\n\ny\n}}}"))
        self.assertEqual("{{{\na\n}}}\n", self.to_wiki("    a\n"))
        self.assertEqual("````\n```\n````\n", self.to_md("{{{\n```\n}}}"))

    def test_code_block_with_language(self):
        self.require_pygments()
        code = "print(1)\n"
        md = "```python\n" + code + "```\n"
        inline = "{{{#!python\n" + code + "}}}\n"
        separate = "{{{\n  #!python\n  " + code + "}}}\n"
        self.assertEqual(inline, self.to_wiki(md))
        for wiki in (inline, separate):
            self.assertEqual(md, self.to_md(wiki))
            self.assertEqual(self.render(inline), self.render(wiki))

    def test_plain_fence_when_language_has_no_highlighter(self):
        body = "通常起動：\n  処理を開始\n\n災害復旧：\n  復旧する\n"
        expected = "{{{\n" + body + "}}}\n"
        for label in ('text', 'unknown-lexer', 'comment', 'trac-option value',
                      'python lineno'):
            with self.subTest(label=label):
                md = "```" + label + "\n" + body + "```\n"
                wiki = self.to_wiki(md)
                self.assertEqual(expected, wiki)
                self.assertEqual('<pre class="wiki">' + body + '</pre>',
                                 self.render(wiki))
                self.assertEqual("```\n" + body + "```\n", self.to_md(wiki))

    def test_source_lexers_are_used_without_calling_wiki_processors(self):
        self.require_pygments()
        for label, source, escaped in (('Go', 'package main', 'package'),
                                       ('rust', 'fn main() {}', 'fn'),
                                       ('ts', 'const n: number = 1;', 'const'),
                                       ('html', '<strong>literal</strong>',
                                        '&lt;')):
            with self.subTest(label=label):
                md = "```" + label + "\n" + source + "\n```\n"
                expected = "{{{#!pygments/" + label.lower() + "\n" + \
                           source + "\n}}}\n"
                wiki = self.to_wiki(md)
                self.assertEqual(expected, wiki)
                html = self.render(wiki)
                self.assertIn('class="wiki-code"', html)
                self.assertIn('<span class=', html)
                self.assertIn(escaped, html)
                self.assertNotIn('<strong>', html)
                self.assertEqual(md.replace('```Go', '```go'), self.to_md(wiki))

    def test_plain_multiline_fence_keeps_first_line_as_text(self):
        body = "#!comment\nKeep this line and the rest.\n"
        for label in ('', 'unknown-lexer'):
            md = "```" + label + "\n" + body + "```\n"
            wiki = self.to_wiki(md)
            self.assertEqual("{{{#!default\n" + body + "}}}\n", wiki)
            self.assertEqual('<pre class="wiki">' + body + '</pre>',
                             self.render(wiki))
            self.assertEqual("```\n" + body + "```\n", self.to_md(wiki))

    def test_unavailable_highlighter_leaves_code_visible(self):
        renderer = get_pygments_renderer(self.env)
        if renderer is not None:
            self.env.disable_component(renderer)
        body = 'package main\n'
        self.assertEqual("{{{\n" + body + "}}}\n",
                         self.to_wiki("```go\n" + body + "```\n"))
        self.assertEqual("<pre class=\"wiki\">" + body + "</pre>",
                         self.render("{{{#!pygments/go\n" + body + "}}}\n"))

    def test_quoted_code_block_with_language(self):
        self.require_pygments()
        wiki = "> {{{#!python\n>   print(1)\n> }}}\n"
        md = "> ```python\n>   print(1)\n> ```\n"
        self.assertEqual(md, self.to_md(wiki))
        self.assertEqual(wiki, self.to_wiki(md))

    def test_code_block_with_directive_as_body(self):
        self.require_pygments()
        md = "```sh\n#!/bin/sh\necho hi\n```\n"
        wiki = "{{{#!sh\n#!/bin/sh\necho hi\n}}}\n"
        self.assertEqual(wiki, self.to_wiki(md))
        self.assertEqual(md, self.to_md(wiki))

    def test_links(self):
        self.assertEqual("[https://example.com/a?b=1&c=2 Example]\n",
                         self.to_wiki("[Example](https://example.com/a?b=1&c=2)"))
        self.assertEqual("[Example](https://example.com/)\n",
                         self.to_md("[https://example.com/ Example]"))
        self.assertEqual("[ticket:12 #12 title]\n",
                         self.to_wiki("[#12 title](ticket:12)"))
        self.assertEqual("[Foo](wiki:Foo)\n",
                         self.to_md("[wiki:Foo Foo]"))
        self.assertEqual("[../x Foo]\n", self.to_wiki("[Foo](../x)"))

    def test_links_without_label(self):
        self.assertEqual("[comment:1:ticket:2]\n",
                         self.to_wiki("<comment:1:ticket:2>"))
        self.assertEqual("<comment:1:ticket:2>\n",
                         self.to_md("[comment:1:ticket:2]"))
        self.assertEqual("<https://e.com/>\n", self.to_md("[https://e.com/]"))
        self.assertEqual("[https://e.com/]\n",
                         self.to_wiki("<https://e.com/>"))
        self.assertEqual("[mailto:a@e.com a@e.com]\n",
                         self.to_wiki("<a@e.com>"))
        self.assertIn('```trac-wiki\n[wiki:"A B"]\n```',
                      self.to_md('[wiki:"A B"]'))

    def test_reply_links(self):
        """Text made by the reply buttons."""
        wiki = ("Replying to [comment:3 admin]:\n"
                "> first\n> second\n\nanswer\n")
        md = self.to_md(wiki)
        self.assertEqual("Replying to [admin](comment:3):\n\n"
                         "> first\n> second\n\nanswer\n", md)
        self.assertEqual("Replying to [comment:3 admin]:\n\n"
                         "> first\n> second\n\nanswer\n", self.to_wiki(md))
        wiki = "Replying to [ticket:5 reporter]:\n> text\n\n"
        self.assertIn("[reporter](ticket:5)", self.to_md(wiki))

    def test_traclinks_are_kept(self):
        for text in ("see #12 and ticket:3 and comment:4 and r12 and "
                     "wiki:WikiStart", "WikiStart and [12] and {1}"):
            self.assertEqual(text + '\n', self.to_wiki(text))
            self.assertEqual(text + '\n', self.to_wiki(self.to_md(text)))

    def test_table(self):
        md = "| H1 | H2 |\n| --- | --- |\n| a | b |\n| `c` | **d** |\n"
        wiki = "||= H1 =||= H2 =||\n|| a || b ||\n|| `c` || **d** ||\n"
        self.assertEqual(wiki, self.to_wiki(md))
        self.assertEqual(md, self.to_md(wiki))
        self.assertEqual("||= H =||\n", self.to_wiki("| H |\n| - |"))
        self.assertEqual("|| x || b ||",
                         self.to_wiki("| h | i |\n|-|-|\n| x | b |")
                         .splitlines()[1])
        self.assertEqual("||= a|b =||\n|| !||x ||\n",
                         self.to_wiki("| a\\|b |\n|-|\n| \\|\\|x |"))

    def test_images(self):
        wiki = self.to_wiki('![alt text](https://example.com/a.png "Title")')
        self.assertEqual("[[Image(https://example.com/a.png, nolink, "
                         "alt=alt text, title=Title)]]\n", wiki)
        self.assertEqual('![alt text](https://example.com/a.png "Title")\n',
                         self.to_md(wiki))
        self.assertEqual("[[Image(shot.png, nolink)]]\n",
                         self.to_wiki("![](shot.png)"))
        self.assertEqual('![a, b](shot.png "say \\"hi\\"")\n',
                         self.to_md("[[Image(shot.png, nolink, "
                                    "alt=\"a, b\", title='say \"hi\"')]]"))
        self.assertEqual("[[Image(shot.png, nolink, alt=\"a, b\")]]\n",
                         self.to_wiki("![a, b](shot.png)"))

    def test_examples_of_tractickets(self):
        """The examples of the TracTickets page."""
        self.assertEqual("||= Name =||= Status =||\n|| Alpha || `done` ||\n"
                         "|| Beta || **open** ||\n",
                         self.to_wiki("| Name  | Status |\n"
                                      "| ----- | ------ |\n"
                                      "| Alpha | `done` |\n"
                                      "| Beta  | **open** |\n"))
        self.assertEqual(
            "[[Image(dialog.png, nolink, alt=Screenshot of the dialog, "
            "title=The dialog)]]\n"
            "[[Image(https://example.com/logo.png, nolink, alt=Logo)]]\n",
            self.to_wiki('![Screenshot of the dialog](dialog.png '
                         '"The dialog")\n'
                         '![Logo](https://example.com/logo.png)\n'))

    def test_escapes(self):
        for md in ("not *emph* ** and `` ` `` and 1 * 2",
                   "a ''b'' '''c''' [x] [[BR]] {{{z}}} __u__ ~~s~~ "
                   ",,sub,, ^up^",
                   "a || b !x !! \\\\ and a < b & c",
                   "a [x y](https://a.example/?q=1) text"):
            wiki = self.to_wiki(md)
            # the text survives a round trip
            self.assertEqual(wiki, self.to_wiki(self.to_md(wiki)))
        self.assertEqual("!''b!'' **c**\n", self.to_wiki("''b'' **c**"))
        self.assertEqual("!''b!'' !**c!**\n",
                         self.to_wiki("''b'' \\*\\*c\\*\\*"))
        html = self.render(self.to_wiki("''b'' \\*\\*c\\*\\* 1 \\* 2"))
        self.assertIn("''b'' **c** 1 * 2", html)
        self.assertNotIn('<strong>', html)
        self.assertNotIn('<em>', html)
        self.assertIn("!\\\\", self.to_wiki("a \\\\\\\\ b"))

    def test_markdown_escapes(self):
        md = self.to_md("a * b _c_ [d] `e` # f")
        self.assertEqual("a \\* b \\_c\\_ \\[d\\] `e` # f\n", md)
        self.assertEqual("a * b _c_ [d] `e` # f\n", self.to_wiki(md))
        self.assertEqual("!1. not a list\n", self.to_md("!1. not a list"))
        # text that would start a Trac Wiki list can't be written as such
        self.assertUnsupported(self.to_wiki, "1\\. not a list",
                               "changing")

    def test_newlines(self):
        md = "line1\nline2\n\nline3  \nline4\n"
        # [ticket] preserve_newlines = disabled
        wiki = self.to_wiki(md)
        self.assertEqual("line1\nline2\n\nline3\\\\\nline4\n", wiki)
        self.assertEqual("line1\nline2\n\nline3\\\nline4\n",
                         self.to_md(wiki))
        # [ticket] preserve_newlines = enabled
        wiki = self.to_wiki(md, True)
        self.assertEqual("line1\nline2\n\nline3\nline4\n", wiki)
        self.assertEqual("line1\\\nline2\n\nline3\\\nline4\n",
                         self.to_md(wiki, True))
        self.assertEqual(self.to_wiki(self.to_md(wiki, True), True), wiki)

    def test_crlf(self):
        self.assertEqual("a\nb\n\nc\n", self.to_wiki("a\r\nb\r\n\r\nc"))

    def test_html_inline_formatting_and_text(self):
        self.assertEqual(
            "A **bold** and ''italic'' with ~~old~~, `x` and plain.\n",
            self.to_wiki("A **bold** and <em>italic</em> with <del>old</del>, "
                         "<code>x</code> and <span class='note'>plain</span>."))

    def test_html_blocks(self):
        text = ("<div><h2>Heading</h2><p>One<br>Two</p>"
                "<ol start='3'><li>First<li>Second<ul><li>Nested</ul></ol>"
                "<table><tr><th>Head</th></tr><tr><td>Cell</td></tr></table>"
                "<pre><code>&lt;x&gt;\n  indented</code></pre></div>")
        self.assertEqual(
            "== Heading ==\n\nOne\\\\\nTwo\n\n"
            " 3. First\n 1. Second\n   * Nested\n\n"
            "||= Head =||\n|| Cell ||\n\n{{{\n<x>\n  indented\n}}}\n",
            self.to_wiki(text))

    def test_html_too_deeply_nested_is_reported(self):
        self.assertUnsupported(self.to_wiki, '<div>' * 25 + 'x',
                               'too many nested tags')

    def test_html_links_images_and_discarded_tags(self):
        text = ("<div><script>discarded text</script>"
                "<a href='https://example.org/'>guide</a> "
                "<a>label</a> "
                "<img src='photo.png' alt='Photo' title='Title'>"
                "<style>discarded styles</style></div>")
        self.assertEqual(
            "[https://example.org/ guide] label "
            "[[Image(photo.png, nolink, alt=Photo, title=Title)]]\n",
            self.to_wiki(text))

    def test_markdown_copied_with_html_remains_literal_in_code(self):
        text = "`<b>inline</b>`\n\n```\n<div>block</div>\n```"
        self.assertEqual(
            "`<b>inline</b>`\n\n{{{\n<div>block</div>\n}}}\n",
            self.to_wiki(text))

    # Unsupported syntax

    def test_markdown_unsupported(self):
        for md, expected in (
                ("| a | b |\n|:--|--:|\n| 1 | 2 |", "alignment"),
                ("![a](https://e.com/a.png =10x10)", "sizes"),
                ("![a](a.png){width=10}", "attributes"),
                ("| a |\n|-|\n| b | c |", "same number"),
                ("[![a](https://e.com/a.png)](https://e.com/)", "link"),
                ("[a](https://e.com/ \"title\")", "title"),
                ("[a](WikiStart)", "target"),
                ("![a](dir/a.png)", "attachment"),
                ("- a\n\n  b", "List items"),
                ("- ```\n  x\n  ```", "List items")):
            self.assertUnsupported(self.to_wiki, md, expected)

    def test_markdown_unsupported_reports_everything_checked(self):
        # a reread of the generated text must not drop content
        self.assertUnsupported(self.to_wiki, "= not heading")

    def test_wiki_kept_as_wiki_text(self):
        # What Markdown can't express stays Trac Wiki text in a fenced
        # block, which converts back unchanged.
        for wiki in ("[[Image(a.png)]]",
                     "[[Image(a.png, nolink, 20)]]",
                     "[[Image(a.png, nolink, width=20)]]",
                     "[[Image(wiki:Foo:a.png, nolink)]]",
                     "[[TracGuideToc]]",
                     "{{{#!python lineno=3 marks=3\nx\n}}}",
                     "{{{\n#!python lineno\nx\n}}}",
                     "{{{#!div\nx\n}}}",
                     "{{{#!html\nx\n}}}",
                     "{{{#!unknown\nx\n}}}",
                     "__u__", ",,s,,", "^s^",
                     "**b ''i** x''", "**unclosed",
                     " indented", " term:: def", " a. letters",
                     "[=#anchor]", "= Heading = #label",
                     "||a||b||\n||c||",
                     "||=a=||=b=||\n||c||",
                     "||=a=||\n||=b=||",
                     "||=a=||=b=||\n||||c||",
                     "||=a=||\n||a ||",
                     "||=a=||\n|| a||",
                     "||=a=||\n||  a  ||",
                     "||=a=||=b=||\n|| a || b \\\n|| c ||",
                     "[[Image(a.png, nolink)]] [[Foo]]",
                     "[wiki:\"A B\"]",
                     "text[[BR]]", "[[BR]]", " * text[[BR]]",
                     " 1. a\n   a. b\n"):
            with self.subTest(wiki=wiki):
                md = self.to_md(wiki)
                self.assertIn('```trac-wiki\n', md)
                self.assertEqual(wiki.rstrip() + '\n', self.to_wiki(md))

    def test_wiki_list_with_embedded_blocks(self):
        for embedded in (" {{{#!div\n content\n }}}",
                         "{{{\ncode\n}}}",
                         " > quotation\n> continued"):
            with self.subTest(embedded=embedded):
                wiki = " * first\n%s\n * second" % embedded
                md = self.to_md(wiki)
                self.assertEqual("```trac-wiki\n%s\n```\n" % wiki, md)
                result = self.to_wiki(md)
                self.assertEqual(wiki + '\n', result)
                self.assertEqual(self.render(wiki), self.render(result))

    def test_wiki_raw_mixed_with_markdown_syntax(self):
        wiki = ("= Title =\n\n"
                "text ''em'' and [[TicketQuery(status=new)]]\n\n"
                " * a\n * b\n\n"
                " term:: def\n\n"
                "> quoted\n> {{{#!html\n> <b>x</b>\n> }}}\n\n"
                "last **bold**\n")
        md = self.to_md(wiki)
        self.assertEqual(
            "# Title\n\n"
            "```trac-wiki\ntext ''em'' and [[TicketQuery(status=new)]]\n```"
            "\n\n- a\n- b\n\n"
            "```trac-wiki\n term:: def\n```\n\n"
            "> quoted\n>\n"
            "> ```trac-wiki\n> {{{#!html\n> <b>x</b>\n> }}}\n> ```\n\n"
            "last **bold**\n", md)
        self.assertEqual("= Title =\n\n"
                         "text ''em'' and [[TicketQuery(status=new)]]\n\n"
                         " * a\n * b\n\n"
                         " term:: def\n\n"
                         "> quoted\n>\n"
                         "> {{{#!html\n> <b>x</b>\n> }}}\n\n"
                         "last **bold**\n", self.to_wiki(md))

    def test_wiki_raw_fence_with_backticks(self):
        wiki = " term:: ```\n"
        md = self.to_md(wiki)
        self.assertEqual("````trac-wiki\n term:: ```\n````\n", md)
        self.assertEqual(wiki, self.to_wiki(md))

    def test_markdown_wiki_fence(self):
        self.assertEqual("[[Foo]]\n",
                         self.to_wiki("```trac-wiki\n[[Foo]]\n```"))
        self.assertUnsupported(self.to_wiki, "```trac-wiki\n\n```",
                               "Empty")
        # text which Markdown can express is not kept as it is
        self.assertUnsupported(self.to_wiki, "```trac-wiki\nplain\n```",
                               "changing")

    def test_horizontal_rule(self):
        self.assertEqual("a\n\n----\n\nb\n",
                         self.to_wiki("a\n\n---\n\nb"))
        self.assertEqual("----\n", self.to_wiki("* * *"))
        self.assertEqual("a\n\n---\n\nb\n", self.to_md("a\n\n----\n\nb"))
        self.assertEqual("---\n", self.to_md("------"))
        self.assertIn('<hr', self.render(self.to_wiki("a\n\n---\n\nb")))

        # The Wiki formatter consumes the rest of a line starting with
        # four hyphens, so Markdown literal text cannot use that spelling.
        wiki = "---- trailing text"
        md = self.to_md(wiki)
        self.assertEqual("```trac-wiki\n%s\n```\n" % wiki, md)
        self.assertEqual(wiki + '\n', self.to_wiki(md))
        self.assertUnsupported(self.to_wiki, r"\---- trailing text",
                               "changing")

    def test_line_break_macro(self):
        self.assertEqual("a\\\nb\n", self.to_md("a[[BR]]b"))
        self.assertEqual("a\\\nb\n", self.to_md("a[[br]]b"))
        self.assertEqual("a\\\\\nb\n", self.to_wiki("a\\\nb"))

    def test_strikethrough(self):
        self.assertEqual("a ~~b~~ c\n", self.to_md("a ~~b~~ c"))
        self.assertEqual("a ~~b~~ c\n", self.to_wiki("a ~~b~~ c"))
        self.assertEqual("~~**b**~~\n", self.to_wiki("~~**b**~~"))
        self.assertIn('<del>b</del>', self.render("a ~~b~~"))

    def test_bold_italic(self):
        self.assertEqual("***a***\n", self.to_md("'''''a'''''"))
        self.assertEqual("''**a**''\n", self.to_wiki("***a***"))
        self.assertEqual("x ***a*** b\n",
                         self.to_md("x '''''a''''' b"))

    def test_conversion_limits(self):
        for convert in (self.to_md, self.to_wiki):
            self.assertUnsupported(convert, 'word\n' * 55000, 'too long')
            self.assertUnsupported(convert, 'word ' * 2000, 'long lines')
            self.assertUnsupported(convert, ('word ' * 400 + '\n') * 20,
                                   'long lines')
        self.assertUnsupported(self.to_md, '> ' * 21 + 'quote',
                               'nested blocks')

    def test_markdown_long_input(self):
        long_line = 'word ' * 1600 + 'end'
        self.assertEqual(long_line + '\n', self.to_wiki(long_line))
        long_document = 'paragraph\n\n' * 6000 + 'end'
        self.assertEqual(long_document + '\n', self.to_wiki(long_document))

    # Rendering by the Trac formatter

    def test_rendered_links(self):
        insert_ticket(self.env, summary='target')
        wiki = self.to_wiki("[ext](https://e.com/p?a=1&b=2) "
                            "[t](ticket:1) [c](comment:2) #1")
        html = self.render(wiki)
        self.assertIn('href="https://e.com/p?a=1&amp;b=2"', html)
        self.assertIn('href="/trac.cgi/ticket/1"', html)
        self.assertIn('>ext</a>', html)
        self.assertIn('>t</a>', html)
        self.assertEqual(html, self.render(
            "[https://e.com/p?a=1&b=2 ext] [ticket:1 t] [comment:2 c] #1"))

    def test_rendered_images(self):
        wiki = self.to_wiki('![alt & text](https://e.com/a.png "The title")'
                            ' ![](https://e.com/b.png)')
        html = self.render(wiki)
        self.assertRegex(html, r'<img [^>]*src="https://e.com/a.png"')
        self.assertIn('alt="alt &amp; text"', html)
        self.assertIn('title="The title"', html)
        self.assertNotIn('<a ', html)  # nolink
        self.assertRegex(html, r'<img [^>]*src="https://e.com/b.png"')
        md = self.to_md(wiki)
        self.assertEqual(wiki, self.to_wiki(md))

    def test_rendered_attachment_image(self):
        wiki = self.to_wiki("![shot](shot.png)")
        html = self.render(wiki)
        self.assertIn('shot.png', html)
        self.assertIn('alt="shot"', html)

    def test_rendered_table(self):
        wiki = self.to_wiki("| A | B |\n|---|---|\n| 1 | **2** |\n| 3 | 4 |")
        html = self.render(wiki)
        def cells(tag):
            found = re.findall(r'<%s>(.*?)</%s>' % (tag, tag), html, re.S)
            return [c.strip() for c in found]
        self.assertEqual(['A', 'B'], cells('th'))
        self.assertEqual(['1', '<strong>2</strong>', '3', '4'], cells('td'))
        self.assertEqual(3, html.count('<tr>'))

    def test_rendered_same_as_converted(self):
        for md in ("a *b* **c** `d`\n\n- x\n- y\n\n> q\n\n1. a\n2. b",
                   "# H\n\ntext [l](https://e.com/)\n\n```\ncode\n```"):
            wiki = self.to_wiki(md)
            self.assertEqual(self.render(wiki),
                             self.render(self.to_wiki(self.to_md(wiki))))

    def test_rendered_newlines(self):
        wiki = self.to_wiki("a\nb\n\nc  \nd", True)
        html = self.render(wiki, True)
        self.assertEqual(4, html.count('<br />'))
        self.assertEqual(wiki, self.to_wiki(self.to_md(wiki, True), True))

    def test_rendered_consecutive_hard_breaks(self):
        old = r"a\\\\b"
        markdown = "a\\\n\\\nb\n"
        for preserve in (False, True):
            with self.subTest(preserve=preserve):
                self.assertEqual(markdown, self.to_md(old, preserve))
                new = self.to_wiki(markdown, preserve)
                self.assertEqual(self.render(old, preserve),
                                 self.render(new, preserve))
                self.assertIn('a<br /><br />b', self.render(new, preserve))

    def test_rendered_code_preserves_tabs_and_blank_lines(self):
        old = "  {{{\n  \tcode\n  \n  }}}"
        markdown = "```\n\tcode\n\n```\n"
        self.assertEqual(markdown, self.to_md(old))
        self.assertEqual('<pre class="wiki">\tcode\n\n</pre>',
                         self.render(self.to_wiki(markdown)))
        self.assertEqual(self.render(old),
                         self.render(self.to_wiki(markdown)))
        self.assertUnsupported(self.to_wiki, "```\n```", 'Empty code blocks')

    def test_rendered_lists_keep_separate_start_numbers(self):
        old = "1. first\n\n7. seventh"
        markdown = "1. first\n\n7) seventh\n"
        self.assertEqual(markdown, self.to_md(old))
        self.assertEqual(self.render(old),
                         self.render(self.to_wiki(markdown)))
        self.assertIn('</ol><ol start="7">', self.render(self.to_wiki(markdown)))

    def test_rendered_link_label_preserves_literal_quotes(self):
        url = 'https://e.com/'
        self.assertEqual('[Label](%s)\n' % url,
                         self.to_md('[%s "Label"]' % url))
        markdown = '["Label"](%s)' % url
        wiki = self.to_wiki(markdown)
        self.assertIn('"Label"</a>', self.render(wiki))
        self.assertEqual(markdown + '\n', self.to_md(wiki))

    def test_table_inside_quote_counts_its_own_cells(self):
        markdown = "> | a | b |\n> | --- | --- |\n> | 1 | 2 |\n"
        wiki = self.to_wiki(markdown)
        self.assertEqual(markdown, self.to_md(wiki))
        self.assertIn('<table class="wiki">', self.render(wiki))
        self.assertUnsupported(self.to_wiki, markdown + '> | 3 |\n',
                               'same number')
        self.assertUnsupported(self.to_wiki, markdown + '> | 3 | 4 | 5 |\n',
                               'same number')

    def test_reference_definition_is_not_silently_discarded(self):
        self.assertUnsupported(self.to_wiki, '[ref]: https://e.com/',
                               'Reference link definitions')

    def test_used_reference_definition_becomes_a_wiki_link(self):
        self.assertEqual(
            '[https://e.com/ Guide]\n',
            self.to_wiki('[Guide][ref]\n\n[ref]: https://e.com/'))

    def test_roundtrip_stable(self):
        for md in ("# A\n\ntext with [l](ticket:1) and ![i](p.png) "
                   "and `c`\n\n- 1\n  - 2\n\n| h |\n| --- |\n| c |\n\n"
                   "> q\n>\n> - l\n\n```\ncode\n```\n",):
            wiki = self.to_wiki(md)
            self.assertEqual(wiki, self.to_wiki(self.to_md(wiki)))
            self.assertEqual(md, self.to_md(self.to_wiki(md)))


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(unittest.TestLoader().loadTestsFromTestCase(
        MarkdownConvertTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
