# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software.
# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.

import contextlib
import io
import tempfile
import unittest

from trac.test import makeSuite, rmtree
from trac.web.standalone import AuthenticationMiddleware, parse_args


class DigestPublicUrlTestCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        rmtree(self.dir)

    def _parse(self, *args):
        return parse_args(['-s', self.dir] + list(args))

    def _parse_error(self, url):
        with contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            self._parse('--digest-public-url=' + url)

    def test_default(self):
        self.assertIsNone(self._parse().digest_public_url)

    def test_valid_url(self):
        url = self._parse('--digest-public-url=https://trac.example.org:8443'
                          '/trac').digest_public_url
        self.assertEqual('https', url.scheme)
        self.assertEqual('trac.example.org:8443', url.netloc)
        self.assertEqual('/trac', url.path)

    def test_invalid_url(self):
        for url in ('/trac', 'ftp://trac.example.org/trac',
                    'https:///trac', 'https://user@trac.example.org/trac',
                    'https://trac.example.org/trac?a=1',
                    'https://trac.example.org/trac#a',
                    'https://trac.example.org:port/trac',
                    'https://trac.example.org/t rac'):
            self._parse_error(url)

    def test_middleware_passes_public_url_to_auth(self):
        url = self._parse('--digest-public-url=https://trac.example.org/trac'
                          ).digest_public_url
        seen = []

        class Auth(object):
            def do_auth(self, environ, start_response):
                seen.append(environ.get('trac.digest_public_url'))
                return 'user1'

        app = AuthenticationMiddleware(lambda environ, sr: [], {'*': Auth()},
                                       'proj', url)
        app({'PATH_INFO': '/login'}, None)
        app({'PATH_INFO': '/wiki'}, None)
        self.assertEqual([url], seen)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(DigestPublicUrlTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
