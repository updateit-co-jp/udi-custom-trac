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
        code = "print(1)\n"
        md = "```python\n" + code + "```\n"
        inline = "{{{#!python\n" + code + "}}}\n"
        separate = "{{{\n  #!python\n  " + code + "}}}\n"
        self.assertEqual(inline, self.to_wiki(md))
        for wiki in (inline, separate):
            self.assertEqual(md, self.to_md(wiki))
            self.assertEqual(self.render(inline), self.render(wiki))

    def test_quoted_code_block_with_language(self):
        wiki = "> {{{#!python\n>   print(1)\n> }}}\n"
        md = "> ```python\n>   print(1)\n> ```\n"
        self.assertEqual(md, self.to_md(wiki))
        self.assertEqual(wiki, self.to_wiki(md))

    def test_code_block_with_directive_as_body(self):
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
        self.assertUnsupported(self.to_md, '[wiki:"A B"]', "spaces")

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

    # Unsupported syntax

    def test_markdown_unsupported(self):
        for md, expected in (
                ("a\n\n---", "Horizontal"),
                ("<div>x</div>", "HTML"),
                ("a <b>x</b>", "HTML"),
                ("```html\nx\n```", "language"),
                ("```python lineno\nx\n```", "language"),
                ("```\n#!python\nx\n```", "changing"),
                ("| a | b |\n|:--|--:|\n| 1 | 2 |", "alignment"),
                ("![a](https://e.com/a.png =10x10)", "sizes"),
                ("![a](a.png){width=10}", "attributes"),
                ("| a |\n|-|\n| b | c |", "same number"),
                ("[![a](https://e.com/a.png)](https://e.com/)", "link"),
                ("[a](https://e.com/ \"title\")", "title"),
                ("[a](WikiStart)", "target"),
                ("![a](dir/a.png)", "attachment"),
                ("- a\n\n  b", "List items"),
                ("- ```\n  x\n  ```", "List items"),
                ("# h\n\n* * *", "Horizontal")):
            self.assertUnsupported(self.to_wiki, md, expected)

    def test_markdown_unsupported_reports_everything_checked(self):
        # a reread of the generated text must not drop content
        self.assertUnsupported(self.to_wiki, "= not heading")

    def test_wiki_unsupported(self):
        for wiki, expected in (
                ("----", "Horizontal"),
                ("[[BR]]", "macro"),
                ("[[Image(a.png)]]", "nolink"),
                ("[[Image(a.png, nolink, 20)]]", "option"),
                ("[[Image(a.png, nolink, width=20)]]", "option"),
                ("[[Image(a.png, nolink, left)]]", "option"),
                ("[[Image(wiki:Foo:a.png, nolink)]]", "source"),
                ("[[TracGuideToc]]", "macro"),
                ("{{{#!python lineno=3 marks=3\nx\n}}}", "processor"),
                ("{{{\n#!python lineno\nx\n}}}", "processor"),
                ("{{{#!div\nx\n}}}", "processor"),
                ("{{{#!html\nx\n}}}", "processor"),
                ("{{{#!unknown\nx\n}}}", "processor"),
                ("__u__", "style"),
                ("~~s~~", "style"),
                (",,s,,", "style"),
                ("^s^", "style"),
                ("'''''bi'''''", "style"),
                ("**b ''i** x''", "Overlapping"),
                ("**unclosed", "closed"),
                (" indented", "Indented"),
                (" term:: def", "Definition"),
                (" a. letters", "letters"),
                ("[=#anchor]", "Anchors"),
                ("= Heading = #label", "anchors"),
                ("||a||b||\n||c||", "Tables need"),
                ("||=a=||=b=||\n||c||", "same number"),
                ("||=a=||\n||=b=||", "Header cells"),
                ("||=a=||=b=||\n||||c||", "Merged"),
                ("||=a=||\n||a ||", "alignment"),
                ("||=a=||\n|| a||", "alignment"),
                ("||=a=||\n||  a  ||", "alignment"),
                ("||=a=||\n|-", "row"),
                ("||=a=||=b=||\n|| a || b \\\n|| c ||", "continued"),
                ("[[Image(a.png, nolink)]] [[Foo]]", "macro")):
            self.assertUnsupported(self.to_md, wiki, expected)

    def test_wiki_unchanged_text_conversion_errors(self):
        try:
            self.to_md("a\n\n----\n")
        except ConversionError as e:
            self.assertEqual(["Horizontal rules are not supported."],
                             e.messages)

    def test_conversion_limits(self):
        for convert in (self.to_md, self.to_wiki):
            self.assertUnsupported(convert, 'word\n' * 14000, 'too long')
            self.assertUnsupported(convert, 'word ' * 300, 'long lines')
            self.assertUnsupported(convert, ('word ' * 100 + '\n') * 10,
                                   'long lines')
        self.assertUnsupported(self.to_md, '> ' * 21 + 'quote',
                               'nested blocks')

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
