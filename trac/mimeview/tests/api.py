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

import collections
import doctest
import io
import unittest

from trac.core import Component, implements
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.mimeview import api
from trac.mimeview.api import (IContentConverter, Mimeview, RenderingContext,
                               get_mimetype)
from trac.resource import Resource
from trac.web.api import RequestDone


class GetMimeTypeTestCase(unittest.TestCase):

    def test_from_suffix_using_MIME_MAP(self):
        self.assertEqual('text/plain', get_mimetype('README', None))
        self.assertEqual('text/plain', get_mimetype('README.txt', None))

    def test_from_suffix_using_mimetypes(self):
        accepted = ('image/png', 'image/x-png')
        self.assertIn(get_mimetype('doc/trac_logo.png', None), accepted)

    def test_from_content_using_CONTENT_RE(self):
        self.assertEqual('text/x-python',
                         get_mimetype('xxx', """
#!/usr/bin/python
# This is a python script
"""))
        self.assertEqual('text/x-python',
                         get_mimetype('xxx', """
#!/usr/bin/env python
# This is a python script
"""))
        self.assertEqual('text/x-ksh',
                         get_mimetype('xxx', """
#!/bin/ksh
# This is a shell script
"""))
        self.assertEqual('text/x-python',
                         get_mimetype('xxx', """
# -*- Python -*-
# This is a python script
"""))
        self.assertEqual('text/x-ruby',
                         get_mimetype('xxx', """
# -*- mode: ruby -*-
# This is a ruby script
"""))
        self.assertEqual('text/x-python',
                         get_mimetype('xxx', ' ' * 2000 + '# vim: ft=python'))

    def test_from_content_using_is_binary(self):
        self.assertEqual('application/octet-stream',
                         get_mimetype('xxx', "abc\0xyz"))


class MimeviewTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=False,
            enable=['%s.%s' % (self.__module__, c)
                    for c in ['Converter0', 'Converter1', 'Converter2']])

    def tearDown(self):
        pass

    def test_get_supported_conversions(self):
        class Converter0(Component):
            implements(IContentConverter)
            def get_supported_conversions(self):
                yield 'key0', 'Format 0', 'c0', 'text/x-sample', 'text/html', 8

        class Converter2(Component):
            implements(IContentConverter)
            def get_supported_conversions(self):
                yield 'key2', 'Format 2', 'c2', 'text/x-sample', 'text/html', 2

        class Converter1(Component):
            implements(IContentConverter)
            def get_supported_conversions(self):
                yield 'key1', 'Format 1', 'c1', 'text/x-sample', 'text/html', 4

        mimeview = Mimeview(self.env)
        conversions = mimeview.get_supported_conversions('text/x-sample')
        self.assertEqual(Converter0(self.env), conversions[0].converter)
        self.assertEqual(Converter1(self.env), conversions[1].converter)
        self.assertEqual(Converter2(self.env), conversions[2].converter)


class TestMimeviewConverter(Component):

    implements(IContentConverter)

    in_mimetype = __module__ + '.' + __name__

    def get_supported_conversions(self):
        yield ('text', self.__module__, 'txt', self.in_mimetype, 'text/plain',
               8)

    def convert_content(self, req, mimetype, content, key):
        if content == 'iterable-bytes':
            def fn_bytes():
                for idx in range(256):
                    yield b'c' * 256
            return fn_bytes(), 'text/plain'
        if content == 'iterable-unicode':
            def fn_unicode():
                for idx in range(0x10000):
                    yield 'ü'
            return fn_unicode(), 'text/plain'
        if content == 'bytes':
            return b'a' * 0x10000, 'text/plain'
        if content == 'unicode':
            return 'Ü' * 0x10000, 'text/plain'


class MimeviewConverterTestCase(unittest.TestCase):

    in_mimetype = TestMimeviewConverter.in_mimetype

    def setUp(self):
        self.env = EnvironmentStub(enable=['trac.*', TestMimeviewConverter])

    def tearDown(self):
        pass

    def _test_convert_content(self, expected, content, iterable):
        mimeview = Mimeview(self.env)
        output = mimeview.convert_content(MockRequest(self.env),
                                          self.in_mimetype,
                                          content, 'text', iterable=iterable)
        content, ctype, ext = output
        if iterable:
            self.assertNotIsInstance(content, (str, bytes))
            self.assertIsInstance(content, collections.abc.Iterable)
            join = ''.join if isinstance(expected, str) else b''.join
            self.assertEqual(expected, join(content))
        else:
            self.assertEqual(type(expected), type(content))
            self.assertEqual(expected, content)
        self.assertEqual('text/plain', ctype)
        self.assertEqual('txt', ext)

    def test_convert_content_iterable_bytes(self):
        self._test_convert_content(b'c' * 0x10000, 'iterable-bytes', False)

    def test_convert_content_iterable_unicode(self):
        self._test_convert_content('ü' * 0x10000, 'iterable-unicode', False)

    def test_convert_content_bytes(self):
        self._test_convert_content(b'a' * 0x10000, 'bytes', False)

    def test_convert_content_unicode(self):
        self._test_convert_content('Ü' * 0x10000, 'unicode', False)

    def test_convert_content_iterable_bytes_iterable(self):
        self._test_convert_content(b'c' * 0x10000, 'iterable-bytes', True)

    def test_convert_content_iterable_unicode_iterable(self):
        self._test_convert_content('ü' * 0x10000, 'iterable-unicode', True)

    def test_convert_content_bytes_iterable(self):
        self._test_convert_content(b'a' * 0x10000, 'bytes', True)

    def test_convert_content_unicode_iterable(self):
        self._test_convert_content('Ü' * 0x10000, 'unicode', True)

    def _test_send_converted(self, expected, content, use_chunked_encoding):
        self.env.config.set('trac', 'use_chunked_encoding',
                            'true' if use_chunked_encoding else 'false')
        mimeview = Mimeview(self.env)
        req = MockRequest(self.env)
        self.assertRaises(RequestDone, mimeview.send_converted, req,
                          self.in_mimetype, content, 'text')
        sent_bytes = req.response_sent.getvalue()  # always a bytes instance
        expected_bytes = expected.encode('utf-8') \
                         if isinstance(expected, str) else expected
        if use_chunked_encoding:
            self.assertNotIn('Content-Length', req.headers_sent)
        else:
            self.assertIn('Content-Length', req.headers_sent)
            self.assertEqual(str(len(expected_bytes)),
                             req.headers_sent['Content-Length'])
        self.assertEqual('text/plain', req.headers_sent['Content-Type'])
        self.assertEqual(expected_bytes, sent_bytes)

    def test_send_converted_iterable_bytes(self):
        self._test_send_converted(b'c' * 0x10000, 'iterable-bytes', False)

    def test_send_converted_iterable_unicode(self):
        self._test_send_converted('ü' * 0x10000, 'iterable-unicode', False)

    def test_send_converted_bytes(self):
        self._test_send_converted(b'a' * 0x10000, 'bytes', False)

    def test_send_converted_unicode(self):
        self._test_send_converted('Ü' * 0x10000, 'unicode', False)

    def test_send_converted_iterable_bytes_chunked(self):
        self._test_send_converted(b'c' * 0x10000, 'iterable-bytes', True)

    def test_send_converted_iterable_unicode_chunked(self):
        self._test_send_converted('ü' * 0x10000, 'iterable-unicode', True)

    def test_send_converted_bytes_chunked(self):
        self._test_send_converted(b'a' * 0x10000, 'bytes', True)

    def test_send_converted_unicode_chunked(self):
        self._test_send_converted('Ü' * 0x10000, 'unicode', True)


class MimeviewRenderTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()

    def test_plain_text_content(self):
        """Render simple plain text content."""
        mimeview = Mimeview(self.env)
        req = MockRequest(self.env)
        context = RenderingContext(Resource('wiki', 'readme.txt'))
        context.req = req
        content = io.BytesIO(b"""\
Some text.
""")

        rendered = mimeview.render(context, 'text/plain', content)

        self.assertEqual('<div class="code"><pre>Some text.\n</pre></div>',
                         str(rendered))



    def _preview(self, raw, choice=None, mimetype='text/plain', size=None):
        mimeview = Mimeview(self.env)
        context = RenderingContext(Resource('attachment', 'notes.txt'))
        args = {'rev': '12', 'marks': '1', 'ignored': 'value'}
        if choice is not None:
            args['encoding'] = choice
        context.req = MockRequest(self.env, args=args)
        return mimeview.preview_data(
            context, io.BytesIO(raw), len(raw) if size is None else size,
            mimetype, 'notes.txt', annotations=['lineno'],
            encoding_query=('rev', 'marks'))

    def test_preview_auto_detects_japanese_encodings(self):
        text = '日本語の添付ファイル'
        for encoding, label in (('utf-8', 'UTF-8'),
                                ('cp932', 'Windows-31J (CP932)'),
                                ('euc_jp', 'EUC-JP'),
                                ('iso2022_jp', 'ISO-2022-JP')):
            with self.subTest(encoding=encoding):
                preview = self._preview(text.encode(encoding),
                                        mimetype='text/plain; charset=utf-8')
                self.assertEqual(label, preview['encoding'])
                self.assertIn(text, str(preview['rendered']))
                self.assertEqual('auto', preview['encoding_choice'])
                self.assertEqual([('rev', '12'), ('marks', '1')],
                                 preview['encoding_query'])

    def test_preview_bom_overrides_configured_charset(self):
        preview = self._preview('日本語'.encode('utf-16'),
                                mimetype='text/plain; charset=utf-8')
        self.assertIn('日本語', str(preview['rendered']))
        self.assertNotIn('\ufeff', str(preview['rendered']))
        self.assertEqual('UTF-16 LE', preview['encoding'])

    def test_preview_bomless_utf16_can_be_detected_or_selected(self):
        text = 'header=1\n日本語の行\n'
        for encoding, label in (('utf-16-le', 'UTF-16 LE'),
                                ('utf-16-be', 'UTF-16 BE')):
            for choice in ('auto', encoding):
                with self.subTest(encoding=encoding, choice=choice):
                    preview = self._preview(text.encode(encoding), choice)
                    self.assertEqual(label, preview['encoding'])
                    self.assertEqual(choice, preview['encoding_choice'])
                    self.assertIn('日本語の行', str(preview['rendered']))

    def test_preview_bomless_utf16_keeps_the_selector_after_wrong_choice(self):
        preview = self._preview('header=1\n日本語の行\n'.encode('utf-16-le'),
                                'utf-8')
        self.assertEqual('UTF-8', preview['encoding'])
        self.assertEqual('replacement', preview['encoding_source'])
        self.assertNotIn('\0', str(preview['rendered']))

    def test_preview_bomless_utf16_does_not_promote_binary(self):
        for raw, mimetype in ((b'BIN\0ARY\0', 'application/octet-stream'),
                              (b'header\0body', 'text/plain'),
                              (b'A\0B\0\x05\0', 'text/plain'),
                              (b'\0' * 40, 'text/plain')):
            with self.subTest(raw=raw, mimetype=mimetype):
                preview = self._preview(raw, 'utf-16-le', mimetype=mimetype)
                self.assertNotIn('encoding', preview)

    def test_preview_manual_override_and_invalid_choice(self):
        raw = 'cafés'.encode('cp1252')
        preview = self._preview(raw, 'cp1252')
        self.assertEqual('Windows-1252', preview['encoding'])
        self.assertIn('cafés', str(preview['rendered']))
        wrong = self._preview(raw, 'utf-8')
        self.assertEqual('replacement', wrong['encoding_source'])
        self.assertEqual('UTF-8', wrong['encoding'])
        self.assertIn('caf\ufffds', str(wrong['rendered']))
        invalid = self._preview(raw, 'base64_codec')
        self.assertEqual('auto', invalid['encoding_choice'])
        self.assertEqual('fallback', invalid['encoding_source'])
        self.assertEqual('ISO-8859-1', invalid['encoding'])

    def test_preview_keeps_configured_or_declared_charset(self):
        self.env.config.set('trac', 'default_charset', 'cp1252')
        raw = 'café'.encode('cp1252')
        preview = self._preview(raw)
        self.assertEqual('system', preview['encoding_source'])
        self.assertIn('café', str(preview['rendered']))
        declared = self._preview(b'\xa4',
                                 mimetype='text/plain; charset="iso8859-15"; '
                                          'x-test=abc')
        self.assertEqual('declared', declared['encoding_source'])
        self.assertIn('€', str(declared['rendered']))
        forced = self._preview(raw, 'system',
                               mimetype='text/plain; charset=iso8859-15')
        self.assertEqual('Windows-1252', forced['encoding'])

    def test_preview_without_encoding_for_binary_empty_or_large_files(self):
        for raw, mimetype, size in ((b'binary\0', 'text/plain', None),
                                    (b'image', 'image/png', None),
                                    (b'', 'text/plain', None),
                                    (b'large', 'text/plain',
                                     Mimeview(self.env).max_preview_size)):
            with self.subTest(raw=raw):
                preview = self._preview(raw, 'cp932', mimetype, size)
                self.assertNotIn('encoding', preview)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(doctest.DocTestSuite(api))
    suite.addTest(makeSuite(GetMimeTypeTestCase))
    suite.addTest(makeSuite(MimeviewTestCase))
    suite.addTest(makeSuite(MimeviewConverterTestCase))
    suite.addTest(makeSuite(MimeviewRenderTestCase))
    return suite

if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
