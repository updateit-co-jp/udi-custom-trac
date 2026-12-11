# -*- coding: utf-8 -*-
#
# Copyright (C) 2006-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import os
import re
import sys
import textwrap
import unittest

from trac.mimeview.api import ImageRenderer, LineNumberAnnotator, Mimeview
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.util import get_pkginfo, parse_version
from trac.web.chrome import Chrome, web_context
from trac.wiki.formatter import format_to_html

try:
    import pygments
except ImportError:
    pygments = None
else:
    from trac.mimeview.pygments import PygmentsRenderer
    pygments_version = parse_version(get_pkginfo(pygments).get('version'))


class PygmentsRendererTestCase(unittest.TestCase):

    maxDiff = None

    def setUp(self):
        self.env = EnvironmentStub(enable=[Chrome, LineNumberAnnotator,
                                           PygmentsRenderer, ImageRenderer])
        self.pygments = PygmentsRenderer(self.env)
        self.req = MockRequest(self.env)
        self.context = web_context(self.req)
        self.pygments_html = {}
        testcase = []
        html_file = os.path.join(os.path.dirname(__file__), 'pygments.data')
        with open(html_file, 'r', encoding='utf-8') as f:
            for line in f.readlines():
                if line.startswith('#'):
                    self.pygments_html[line[1:].strip()] = testcase = []
                else:
                    testcase.append(line.rstrip())

    @property
    def python_mimetype(self):
        if pygments_version >= parse_version('2.5.0'):
            return 'text/x-python2'
        else:
            return 'text/x-python'

    def _expected(self, expected_id):
        return self.pygments_html[expected_id]

    def _test(self, expected_id, result):
        expected = self._expected(expected_id)
        result = str(result).splitlines()
        # from pprint import pformat
        # print("\nE: " + expected_id + "\n" + pformat(expected))
        # print("\nR: " + expected_id + "\n" + pformat(result))
        def split(s):
            sp = re.split('(>)', s)
            return [a + b for (a, b) in zip(sp[0::2], sp[1::2])]
        for exp, res in zip(expected, result):
            self.assertEqual(split(exp), split(res))
        self.assertEqual(len(expected), len(result))

    def test_python_hello(self):
        """
        Simple Python highlighting with Pygments (direct)
        """
        result = self.pygments.render(self.context, self.python_mimetype,
                                      textwrap.dedent("""\
            def hello():
                    return "Hello World!"
            """))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_hello'
        elif pygments_version < parse_version('2.19'):
            expected_id = 'python_hello_pygments_2.1plus'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_hello_pygments_2.19plus'
        else:
            expected_id = 'python_hello_pygments_2.21plus'
        self._test(expected_id, result)

    def test_python_hello_mimeview(self):
        """
        Simple Python highlighting with Pygments (through Mimeview.render)
        """
        result = Mimeview(self.env).render(self.context, self.python_mimetype,
                                           textwrap.dedent("""
            def hello():
                    return "Hello World!"
            """))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_hello_mimeview'
        elif pygments_version < parse_version('2.19'):
            expected_id = 'python_hello_mimeview_pygments_2.1plus'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_hello_mimeview_pygments_2.19plus'
        else:
            expected_id = 'python_hello_mimeview_pygments_2.21plus'
        self._test(expected_id, result)

    def test_python_with_lineno(self):
        result = format_to_html(self.env, self.context, textwrap.dedent("""\
            {{{#!%s lineno
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}
            """ % self.python_mimetype))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_with_lineno_1'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_with_lineno_1_pygments_2.1plus'
        else:
            expected_id = 'python_with_lineno_1_pygments_2.21plus'
        self._test(expected_id, result)

        result = format_to_html(self.env, self.context, textwrap.dedent("""\
            {{{#!%s lineno=3
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}
            """ % self.python_mimetype))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_with_lineno_2'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_with_lineno_2_pygments_2.1plus'
        else:
            expected_id = 'python_with_lineno_2_pygments_2.21plus'
        self._test(expected_id, result)

    def test_python_with_lineno_and_markups(self):
        """Python highlighting with Pygments and lineno annotator
        """
        result = format_to_html(self.env, self.context, textwrap.dedent("""\
            {{{#!%s lineno=3 id=b marks=4-5
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}
            """ % self.python_mimetype))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_with_lineno_and_markups'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_with_lineno_and_markups_pygments_2.1plus'
        else:
            expected_id = 'python_with_lineno_and_markups_pygments_2.21plus'
        self._test(expected_id, result)

    def test_python_with_invalid_arguments(self):
        result = format_to_html(self.env, self.context, textwrap.dedent("""\
            {{{#!%s lineno=-10
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}
            """ % self.python_mimetype))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_with_invalid_arguments_1'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_with_invalid_arguments_1_pygments_2.1plus'
        else:
            expected_id = 'python_with_invalid_arguments_1_pygments_2.21plus'
        self._test(expected_id, result)

        result = format_to_html(self.env, self.context, textwrap.dedent("""\
            {{{#!%s lineno=a id=d marks=a-b
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}
            """ % self.python_mimetype))
        self.assertTrue(result)
        if pygments_version < parse_version('2.1'):
            expected_id = 'python_with_invalid_arguments_2'
        elif pygments_version < parse_version('2.21'):
            expected_id = 'python_with_invalid_arguments_2_pygments_2.1plus'
        else:
            expected_id = 'python_with_invalid_arguments_2_pygments_2.21plus'
        self._test(expected_id, result)

    def test_pygments_lexer_options(self):
        self.env.config.set('pygments-lexer',
                            'php.startinline', True)
        self.env.config.set('pygments-lexer',
                            'php.funcnamehighlighting', False)
        result = format_to_html(self.env, self.context, textwrap.dedent("""
            {{{#!php
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """))
        self.assertTrue(result)
        if pygments_version < parse_version('2.21'):
            expected_id = 'pygments_lexer_options'
        else:
            expected_id = 'pygments_lexer_options_pygments_2.21plus'
        self._test(expected_id, result)

    def test_pygments_lexer_arguments(self):
        result = format_to_html(self.env, self.context, textwrap.dedent("""
            {{{#!php startinline=True funcnamehighlighting=False
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """))
        self.assertTrue(result)
        if pygments_version < parse_version('2.21'):
            expected_id = 'pygments_lexer_arguments'
        else:
            expected_id = 'pygments_lexer_arguments_pygments_2.21plus'
        self._test(expected_id, result)

    def test_pygments_lexer_arguments_override_options(self):
        self.env.config.set('pygments-lexer',
                            'php.startinline', True)
        self.env.config.set('pygments-lexer',
                            'php.funcnamehighlighting', False)
        result = format_to_html(self.env, self.context, textwrap.dedent("""
            {{{#!php funcnamehighlighting=True
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """))
        self.assertTrue(result)
        if pygments_version < parse_version('2.21'):
            expected_id = 'pygments_lexer_arguments_override_options'
        else:
            expected_id = 'pygments_lexer_arguments_override_options' + \
                          '_pygments_2.21plus'
        self._test(expected_id, result)

    def test_newline_content(self):
        """Regression test for newline-stripping behavior in Pygments.

        https://trac.edgewall.org/ticket/7705
        """
        result = self.pygments.render(self.context, self.python_mimetype,
                                      '\n\n\n\n')
        self.assertTrue(result)
        t = result

        self.assertEqual("\n\n\n\n", t)

    def test_empty_content(self):
        """
        A '\n' token is generated for an empty file, so we have to bypass
        pygments when rendering empty files.
        """
        result = self.pygments.render(self.context, self.python_mimetype, '')
        self.assertIsNone(result)

    def test_extra_mimetypes(self):
        """
        The text/x-ini mimetype is normally not known by Trac, but
        Pygments supports it.
        """
        mimeview = Mimeview(self.env)
        self.assertIn(mimeview.get_mimetype('file.ini'),
                      ('text/x-ini; charset=utf-8',
                       'text/inf; charset=utf-8'))  # Pygment 2.1+
        self.assertIn(mimeview.get_mimetype('file.cfg'),
                      ('text/x-ini; charset=utf-8',
                       'text/inf; charset=utf-8'))  # Pygment 2.1+
        self.assertEqual('text/x-ini; charset=utf-8',
                         mimeview.get_mimetype('file.text/x-ini'))

    def test_mimetype_for_c(self):
        """Test for regression of https://trac.edgewall.org/ticket/13483"""
        filename = 'foo.c'
        url = 'https://localhost/' + filename
        content = b'int main() { return 0; }\n'
        mimeview = Mimeview(self.env)
        mimetype = mimeview.get_mimetype(filename, content)
        self.assertEqual('text/x-csrc; charset=utf-8', mimetype)
        rendered = str(mimeview.render(self.context, mimetype, content,
                                       filename=filename, url=url))
        self.assertNotIn('<img ', rendered)
        self.assertIn('<div class="code"><pre><span class="kt">int</span>',
                      rendered)

    def test_dark_style_defs(self):
        """The style sheet carries a dark color scheme counterpart."""
        from trac.mimeview.pygments import _get_dark_style_defs
        selectors = ['div.code pre', 'table.code td']
        css = _get_dark_style_defs(selectors)
        self.assertIn('div.code pre, table.code td { '
                      'background: var(--tm-surface', css)
        self.assertIn('div.code pre .k, table.code td .k {', css)

    def test_separate_dark_stylesheet_follows_system(self):
        req = self.context.req
        renderer = PygmentsRenderer(self.env)
        rendered = renderer.render_source(self.context, 'python', 'pass')
        self.assertIsNotNone(rendered)
        normal, dark = req.chrome['links']['stylesheet'][-2:]
        self.assertNotIn('media', normal)
        self.assertEqual('/trac.cgi/pygments/trac-moon/dark.css', dark['href'])
        self.assertEqual('screen and (prefers-color-scheme: dark)',
                         dark['media'])
        self.assertIn('data-trac-dark-stylesheet', dark)

    def test_dark_style_defs_old_api(self):
        """Only the scoped token rules are kept without the new API."""
        from unittest import mock
        from trac.mimeview import pygments as trac_pygments

        class OldFormatter(object):
            def __init__(self, **kwargs):
                pass

            def get_style_defs(self, arg):
                return '\n'.join([
                    'pre { line-height: 125%; }',
                    'td.linenos pre { color: #000000; }',
                    'div.code pre .k, table.code td .k { color: #f92672 }'])

        with mock.patch.object(trac_pygments, 'HtmlFormatter', OldFormatter):
            css = trac_pygments._get_dark_style_defs(
                ['div.code pre', 'table.code td'])
        self.assertIn('div.code pre .k, table.code td .k { color: #f92672 }',
                      css)
        self.assertNotIn('line-height', css)
        self.assertNotIn('linenos', css)

    def test_dark_style_defs_unavailable(self):
        """No dark CSS is generated when the dark style is missing."""
        from unittest import mock
        from pygments.util import ClassNotFound
        from trac.mimeview import pygments as trac_pygments

        with mock.patch.object(trac_pygments, 'get_style_by_name',
                               side_effect=ClassNotFound('monokai')):
            self.assertEqual('', trac_pygments._get_dark_style_defs(
                ['div.code pre']))


def test_suite():
    suite = unittest.TestSuite()
    if pygments:
        suite.addTest(makeSuite(PygmentsRendererTestCase))
    else:
        print('SKIP: mimeview/tests/pygments (no pygments installed)')
    return suite

if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
