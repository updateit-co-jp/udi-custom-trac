# -*- coding: utf-8 -*-
#
# Copyright (C) 2005-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import base64
import os
import tempfile
from hashlib import md5
from urllib.parse import urlsplit

try:
    import crypt
except ImportError:
    crypt = None

try:
    import passlib
except ImportError:
    passlib = None
    has_method_sha256 = crypt and crypt.METHOD_SHA256 in crypt.methods
    has_method_sha512 = crypt and crypt.METHOD_SHA512 in crypt.methods
else:
    has_method_sha256 = True
    has_method_sha512 = True

has_method_bcrypt = crypt and hasattr(crypt, 'METHOD_BLOWFISH') and \
                    crypt.METHOD_BLOWFISH in crypt.methods
if not has_method_bcrypt and passlib:
    try:
        import bcrypt
    except ImportError:
        pass
    else:
        has_method_bcrypt = True

from trac.core import TracError
from trac.util.compat import verify_hash
from trac.util.text import unicode_to_base64
from trac.test import EnvironmentStub, MockRequest, makeSuite, rmtree
from trac.web.api import HTTPBadRequest
from trac.web.auth import (BasicAuthentication, DigestAuthentication,
                           LoginModule, _auth_cookie_hash)
from trac.upgrades import db46

from http.cookies import SimpleCookie as Cookie
import unittest
from unittest.mock import patch


class LoginModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.module = LoginModule(self.env)

    def tearDown(self):
        self.env.reset_db()

    def test_anonymous_access(self):
        req = MockRequest(self.env, remote_user=None)
        self.assertIsNone(self.module.authenticate(req))

    def test_unknown_cookie_access(self):
        incookie = Cookie()
        incookie['trac_auth'] = '123'
        req = MockRequest(self.env, remote_user=None)
        self.assertIsNone(self.module.authenticate(req))

    def test_known_cookie_access(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, remote_user=None)
        req.incookie['trac_auth'] = '123'
        self.assertEqual('john', self.module.authenticate(req))
        self.assertNotIn('auth_cookie', req.outcookie)

    def test_known_cookie_ip_check_enabled(self):
        self.env.config.set('trac', 'check_auth_ip', 'yes')
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, remote_addr='192.168.0.100',
                          remote_user=None)
        req.incookie['trac_auth'] = '123'
        self.assertIsNone(self.module.authenticate(req))
        self.assertIn('trac_auth', req.outcookie)

    def test_persistent_cookie_lifetime(self):
        self.env.config.set('trac', 'auth_cookie_lifetime', '60')
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr, time)
            VALUES (%s, 'john', '127.0.0.1', 1000)""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, remote_user=None, cookie='trac_auth=123')
        with patch('trac.web.auth.time_now', return_value=1059):
            self.assertEqual('john', self.module.authenticate(req))

        req = MockRequest(self.env, remote_user=None, cookie='trac_auth=123')
        with patch('trac.web.auth.time_now', return_value=1060):
            self.assertIsNone(self.module.authenticate(req))
        self.assertEqual('', req.outcookie['trac_auth'].value)
        self.assertEqual('Lax', req.outcookie['trac_auth']['samesite'])

    def test_login_renews_persistent_cookie_lifetime(self):
        self.env.config.set('trac', 'auth_cookie_lifetime', '60')
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr, time)
            VALUES (%s, 'john', '127.0.0.1', 1000)""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, authname='john', cookie='trac_auth=123')
        with patch('trac.web.auth.time_now', return_value=1059):
            self.module._do_login(req)
        self.assertEqual('123', req.outcookie['trac_auth'].value)
        self.assertEqual(60, req.outcookie['trac_auth']['expires'])
        self.assertEqual('Lax', req.outcookie['trac_auth']['samesite'])
        for name in ('trac_search_filters', 'trac_search_excerpts'):
            self.assertEqual('/trac.cgi/search', req.outcookie[name]['path'])
            self.assertEqual(0, req.outcookie[name]['max-age'])
        self.assertEqual([(1059,)], self.env.db_query(
            "SELECT time FROM auth_cookie WHERE cookie=%s",
            (_auth_cookie_hash('123'),)))

    def test_known_cookie_ip_check_disabled(self):
        self.env.config.set('trac', 'check_auth_ip', 'no')
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, remote_addr='192.168.0.100',
                          remote_user=None)
        req.incookie['trac_auth'] = '123'
        self.assertEqual('john', self.module.authenticate(req))
        self.assertNotIn('auth_cookie', req.outcookie)

    def test_login(self):
        # remote_user must be upper case to test that by default, case is
        # preserved.
        req = MockRequest(self.env, authname='john')
        self.module._do_login(req)

        self.assertIn('trac_auth', req.outcookie, '"trac_auth" Cookie not set')
        auth_cookie = req.outcookie['trac_auth'].value

        self.assertEqual([('john', '127.0.0.1')], self.env.db_query(
            "SELECT name, ipnr FROM auth_cookie WHERE cookie=%s",
            (_auth_cookie_hash(auth_cookie),)))

    def test_auth_cookie_secure_flag(self):
        for scheme, configured, secure in (('https', False, True),
                                            ('http', False, False),
                                            ('http', True, True)):
            with self.subTest(scheme=scheme, secure_cookies=configured):
                self.env.config.set('trac', 'secure_cookies', configured)
                req = MockRequest(self.env, authname='john')
                req.environ['wsgi.url_scheme'] = scheme
                self.module._do_login(req)
                self.assertEqual(secure,
                                 bool(req.outcookie['trac_auth']['secure']))

                req.outcookie.clear()
                self.module._expire_cookie(req)
                self.assertEqual(secure,
                                 bool(req.outcookie['trac_auth']['secure']))

    def test_upgrade_preserves_cookie(self):
        with self.env.db_transaction as db:
            db("INSERT INTO auth_cookie (cookie, name, ipnr, time) "
               "VALUES ('123', 'john', '127.0.0.1', 1000)")
            db46.do_upgrade(self.env, 46, db.cursor())
        self.assertEqual([(_auth_cookie_hash('123'), 1000)],
                         self.env.db_query("SELECT cookie, time FROM "
                                           "auth_cookie"))
        req = MockRequest(self.env, remote_user=None, cookie='trac_auth=123')
        self.assertEqual('john', self.module.authenticate(req))

    def test_login_ignore_case(self):
        """
        Test that login is successful when the usernames differ in case, but case
        is ignored.
        """
        self.env.config.set('trac', 'ignore_auth_case', 'yes')

        req = MockRequest(self.env, remote_user='John')

        self.module._do_login(req)

        self.assertIn('trac_auth', req.outcookie, '"trac_auth" Cookie not set')
        auth_cookie = req.outcookie['trac_auth'].value
        self.assertEqual([('john', '127.0.0.1')], self.env.db_query(
            "SELECT name, ipnr FROM auth_cookie WHERE cookie=%s",
            (_auth_cookie_hash(auth_cookie),)))

    def test_login_no_username(self):
        req = MockRequest(self.env, remote_user=None)
        self.assertRaises(TracError, self.module._do_login, req)

    def test_already_logged_in_same_user(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, authname='john')
        self.module._do_login(req)  # this shouldn't raise an error

    def test_already_logged_in_different_user(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, authname='john', remote_user='tom')
        self.assertRaises(TracError, self.module._do_login, req)

    def test_logout(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, authname='john', method='POST',
                          form_token='token', args={'__FORM_TOKEN': 'token'},
                          cookie='trac_auth=123')
        self.module._do_logout(req)
        self.assertIn('trac_auth', req.outcookie)
        self.assertFalse(self.env.db_query(
            "SELECT name, ipnr FROM auth_cookie WHERE name='john'"))

    def test_logout_not_logged_in(self):
        req = MockRequest(self.env, method='POST')
        self.module._do_logout(req)  # this shouldn't raise an error

    def test_logout_requires_valid_form_token(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        for args in ({}, {'__FORM_TOKEN': 'invalid'}):
            with self.subTest(args=args):
                req = MockRequest(self.env, authname='john', method='POST',
                                  path_info='/logout', form_token='token',
                                  cookie='trac_auth=123', args=args)
                with self.assertRaises(HTTPBadRequest):
                    self.module.process_request(req)
                self.assertNotIn('trac_auth', req.outcookie)
                self.assertEqual(
                    [(_auth_cookie_hash('123'),)], self.env.db_query("SELECT cookie FROM "
                                                  "auth_cookie"))

    def test_logout_protect(self):
        self.env.db_transaction("""
            INSERT INTO auth_cookie (cookie, name, ipnr)
            VALUES (%s, 'john', '127.0.0.1')""", (_auth_cookie_hash('123'),))
        req = MockRequest(self.env, authname='john')
        self.module._do_logout(req)
        self.assertNotIn('trac_auth', req.outcookie)
        self.assertEqual(
            [('john', '127.0.0.1')],
            self.env.db_query("SELECT name, ipnr FROM auth_cookie "
                              "WHERE cookie=%s", (_auth_cookie_hash('123'),)))


class DigestAuthenticationTestCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.filename = os.path.join(self.dir, 'htdigest.txt')

    def tearDown(self):
        rmtree(self.dir)

    def _make_auth(self):
        with open(self.filename, 'w', encoding='utf-8') as fd:
            fd.write('user1:trac:f21b2f8c5abd6baaeb3ffc28dce30e7c\n')
        return DigestAuthentication(self.filename, 'trac')

    def _do_auth(self, auth, uri, response=None, **environ):
        kd = lambda *x: md5(':'.join(x).encode('utf-8')).hexdigest()
        nonce = auth._new_nonce()
        a2 = kd('GET', uri)
        if response is None:
            response = kd('f21b2f8c5abd6baaeb3ffc28dce30e7c', nonce,
                          '00000001', 'cn', 'auth', a2)
        environ.update({
            'REQUEST_METHOD': 'GET',
            'HTTP_AUTHORIZATION':
                'Digest username="user1", realm="trac", nonce="%s", '
                'uri="%s", response="%s", qop=auth, nc=00000001, '
                'cnonce="cn"' % (nonce, uri, response),
        })
        statuses = []
        def start_response(status, headers):
            statuses.append((status, dict(headers)))
            return lambda body: None
        user = auth.do_auth(environ, start_response)
        return user, nonce, statuses

    def test_request_target_accepted(self):
        auth = self._make_auth()
        uri = '/login?referer=%2Fwiki%2FFoo'
        user, nonce, statuses = self._do_auth(
            auth, uri, **{'trac.request_target': uri})
        self.assertEqual('user1', user)
        self.assertEqual([], statuses)

    def test_invalid_response_rejected(self):
        auth = self._make_auth()
        uri = '/login'
        for response in ('0' * 32, '\xe9' * 32):
            with self.subTest(response=response):
                user, nonce, statuses = self._do_auth(
                    auth, uri, response, **{'trac.request_target': uri})
                self.assertIsNone(user)
                self.assertEqual('401 Unauthorized', statuses[0][0])

    def test_request_target_mismatch_rejected(self):
        auth = self._make_auth()
        target = '/login?referer=%2Fwiki%2FFoo'
        for uri in ('/other?referer=%2Fwiki%2FFoo', '/login?referer=%2F',
                    '/login', '/trac/login?referer=%2Fwiki%2FFoo'):
            user, nonce, statuses = self._do_auth(
                auth, uri, **{'trac.request_target': target})
            self.assertIsNone(user, uri)
            self.assertEqual('401 Unauthorized', statuses[0][0])
            self.assertIn('stale="false"',
                          statuses[0][1]['WWW-Authenticate'])
            # A rejected request does not consume the nonce.
            self.assertTrue(auth._consume_nonce(nonce))

    def test_gateway_fallback(self):
        auth = self._make_auth()
        environ = {'SCRIPT_NAME': '/trac', 'PATH_INFO': '/wiki/Caf\xc3\xa9',
                   'QUERY_STRING': 'a=1'}
        user = self._do_auth(auth, '/trac/wiki/Caf%C3%A9?a=1', **environ)[0]
        self.assertEqual('user1', user)
        for uri in ('/trac/wiki/Other?a=1', '/trac/wiki/Caf%C3%A9?a=2',
                    '/trac/wiki/Caf%C3%A9', 'wiki/Caf%C3%A9?a=1'):
            self.assertIsNone(self._do_auth(auth, uri, **environ)[0], uri)

    def test_gateway_fallback_with_public_prefix(self):
        auth = self._make_auth()
        environ = {'SCRIPT_NAME': '', 'PATH_INFO': '/login',
                   'QUERY_STRING': '',
                   'trac.digest_public_url':
                       urlsplit('https://trac.example.org/trac')}
        self.assertEqual('user1',
                         self._do_auth(auth, '/trac/login', **environ)[0])
        for uri in ('/login', '/tracx/login'):
            self.assertIsNone(self._do_auth(auth, uri, **environ)[0], uri)

    def test_absolute_request_target(self):
        uri = 'https://trac.example.org/login?referer=%2F'
        matches = DigestAuthentication._matches_request_target
        environ = {
            'trac.request_target': '/login?referer=%2F',
            'wsgi.url_scheme': 'https',
            'HTTP_HOST': 'trac.example.org',
        }
        self.assertTrue(matches(uri, environ))
        self.assertTrue(matches(uri.replace('trac.example.org',
                                            'TRAC.example.org'), environ))
        self.assertFalse(matches(uri.replace('https:', 'http:'), environ))
        self.assertFalse(matches(uri.replace('trac.example.org',
                                             'evil.example.org'), environ))
        self.assertFalse(matches(uri + '#frag', environ))
        self.assertTrue(matches('/login?referer=%2F', {
            'trac.request_target': uri,
        }))
        self.assertFalse(matches('/login?referer=%2F', {
            'trac.request_target': 'ftp://trac.example.org/login?referer=%2F',
        }))

    def test_request_target_with_public_prefix(self):
        matches = DigestAuthentication._matches_request_target
        environ = {
            'trac.request_target': '/login?referer=%2F',
            'trac.digest_public_url': urlsplit('https://trac.example.org/trac'),
        }
        self.assertTrue(matches(
            'https://trac.example.org/trac/login?referer=%2F', environ))
        self.assertTrue(matches('/trac/login?referer=%2F', environ))
        self.assertFalse(matches('/login?referer=%2F', environ))
        self.assertFalse(matches(
            'http://trac.example.org/trac/login?referer=%2F', environ))

    def test_nonce_remains_valid_after_other_challenges(self):
        auth = self._make_auth()
        original = auth._new_nonce()
        for _ in range(101):
            auth._new_nonce()
        self.assertTrue(auth._consume_nonce(original))
        self.assertFalse(auth._consume_nonce(original))

    def test_nonce_consumption_has_no_fixed_capacity(self):
        auth = self._make_auth()
        with patch('trac.web.auth.monotonic', return_value=1000):
            for _ in range(4097):
                self.assertTrue(auth._consume_nonce(auth._new_nonce()))

    @patch('trac.web.auth.monotonic', return_value=1000)
    def test_nonce_expires_and_used_entries_are_reclaimed(self, clock):
        auth = self._make_auth()
        first = auth._new_nonce()
        unused = auth._new_nonce()
        clock.return_value += 1
        self.assertTrue(auth._consume_nonce(first))
        recent = auth._new_nonce()
        self.assertTrue(auth._consume_nonce(recent))
        clock.return_value += auth.NONCE_LIFETIME - 1
        self.assertFalse(auth._consume_nonce(unused))
        self.assertTrue(auth._consume_nonce(auth._new_nonce()))
        self.assertNotIn(1000, auth._used_nonces)
        self.assertFalse(auth._consume_nonce(recent))

    def test_extra_entries_ignored(self):
        """Extra entries and comments are ignored."""
        with open(self.filename, 'w', encoding='utf-8') as fd:
            fd.write("user1:trac:f21b2f8c5abd6baaeb3ffc28dce30e7c:U One #cmt\n")
            fd.write("user2:trac:97a40f5b8d13962839f664534aa573ef:U Two \n")

        auth = DigestAuthentication(self.filename, 'trac')
        self.assertIn('user1', auth.hash)
        self.assertIn('f21b2f8c5abd6baaeb3ffc28dce30e7c', auth.hash['user1'])
        self.assertIn('user2', auth.hash)
        self.assertIn('97a40f5b8d13962839f664534aa573ef', auth.hash['user2'])


@unittest.skipUnless(verify_hash, 'verify_hash is unavailable')
class BasicAuthenticationTestCase(unittest.TestCase):

    _HASH_CRYPT= 'PgjnZnmDQ8S7w'
    _HASH_MD5 = '$apr1$PjxHNVvY$41a7qPozEZ1b47OomFoos/'
    _HASH_SHA = '{SHA}2PRZAyDhNDqRW2OUFwZQqPNdaSY='
    _HASH_BCRYPT = ('$2b$05$b6vmJqKFbMa9k0EYTbPn4OmniMo2cHULRX3C4FxbI2iijv1.qB'
                    't.e')
    _HASH_SHA256 = ('$5$GoITETngL2iA/Mkl$zOQuOlD10PvoELd9wQaV5YLWNun.iAm.pS8cK'
                    'XlUjO.')
    _HASH_SHA512 = ('$6$K0aa86U7nBj4rbxv$BI70lxTsmw9aN6OrUOrSb4h/CjZ0t5rCQMUY1'
                    'ag0UMQZceHkb8tgqn9X6WxjcXEpKfzE.sOeDz6qIeBQMUdXG/')
    _HASH_COLON = '$apr1$YMlTTmM3$01fy1fQDi4sc48d/FaohC/'
    _HASH_UNKNOWN = '$unknown$hash'

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.filename = os.path.join(self.dir, 'htpasswd.txt')

    def tearDown(self):
        rmtree(self.dir)

    def _write_default_htpasswd(self):
        with open(self.filename, 'w', encoding='utf-8') as fd:
            fd.write('crypt:{}\n'.format(self._HASH_CRYPT))
            fd.write('md5:{}\n'.format(self._HASH_MD5))
            fd.write('sha:{}\n'.format(self._HASH_SHA))
            fd.write('bcrypt:{}\n'.format(self._HASH_BCRYPT))
            fd.write('sha256:{}\n'.format(self._HASH_SHA256))
            fd.write('sha512:{}\n'.format(self._HASH_SHA512))
            fd.write('colon:{}\n'.format(self._HASH_COLON))
            fd.write('unknown:{}\n'.format(self._HASH_UNKNOWN))

    def test_crypt(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('crypt', 'crypt'))
        self.assertFalse(auth.test('crypt', 'other'))

    def test_md5(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('md5', 'md5'))
        self.assertFalse(auth.test('md5', 'other'))

    def test_unsalted_sha1_rejected(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertFalse(auth.test('sha', 'sha'))

    def test_colon_in_password(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        def do_auth(username, password):
            value = 'Basic ' + unicode_to_base64('%s:%s' %
                                                 (username, password))
            environ = {'HTTP_AUTHORIZATION': value}
            def start_response(status, headers):
                return lambda body: None
            return auth.do_auth(environ, start_response)
        self.assertEqual('colon', do_auth('colon', 'blah:blah'))
        self.assertIsNone(do_auth('colon', 'blah:blah:'))
        self.assertIsNone(do_auth('colon', 'blah:blah:blah'))

    def test_invalid_credentials_encoding_returns_unauthorized(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        environ = {'HTTP_AUTHORIZATION':
                   'Basic ' + unicode_to_base64('md5:md5')}
        statuses = []

        def start_response(status, headers):
            statuses.append(status)
            return lambda body: None

        with patch('trac.web.auth.b64decode',
                   side_effect=UnicodeError('invalid credentials encoding')), \
                patch.object(auth, 'test') as verify:
            self.assertIsNone(auth.do_auth(environ, start_response))
            verify.assert_not_called()
        self.assertEqual(['401 Unauthorized'], statuses)

    @unittest.skipUnless(has_method_bcrypt, 'bcrypt unavailable')
    def test_bcrypt(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('bcrypt', 'bcrypt'))
        self.assertFalse(auth.test('bcrypt', 'other'))

    @unittest.skipUnless(has_method_sha256, 'sha256 hash unavailable')
    def test_sha256(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('sha256', 'sha256'))
        self.assertFalse(auth.test('sha256', 'other'))

    @unittest.skipUnless(has_method_sha512, 'sha512 hash unavailable')
    def test_sha512(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('sha512', 'sha512'))
        self.assertFalse(auth.test('sha512', 'other'))

    def test_unknown(self):
        self._write_default_htpasswd()
        auth = BasicAuthentication(self.filename, 'realm')
        self.assertFalse(auth.test('unknown', 'unknown'))

    def test_extra_entries_ignored(self):
        """Extra entries and comments are ignored."""
        with open(self.filename, 'w', encoding='utf-8') as fd:
            fd.write('crypt:{}:User One #comment\n'.format(self._HASH_CRYPT))
            fd.write('md5:{}:User Two \n'.format(self._HASH_MD5))
            fd.write('sha:{}:User Three #\n'.format(self._HASH_SHA))
            fd.write('bcrypt:{}:User Four\n'.format(self._HASH_BCRYPT))
            fd.write('sha256:{}:User Five\n'.format(self._HASH_SHA256))
            fd.write('sha512:{}:User Six\n'.format(self._HASH_SHA512))
            fd.write('unknown:{}:User Unknown ?\n'.format(self._HASH_UNKNOWN))

        auth = BasicAuthentication(self.filename, 'realm')
        self.assertTrue(auth.test('crypt', 'crypt'))
        self.assertFalse(auth.test('crypt', 'other'))
        self.assertTrue(auth.test('md5', 'md5'))
        self.assertFalse(auth.test('md5', 'other'))
        self.assertFalse(auth.test('sha', 'sha'))
        if has_method_bcrypt:
            self.assertTrue(auth.test('bcrypt', 'bcrypt'))
            self.assertFalse(auth.test('bcrypt', 'other'))
        if has_method_sha256:
            self.assertTrue(auth.test('sha256', 'sha256'))
            self.assertFalse(auth.test('sha256', 'other'))
        if has_method_sha512:
            self.assertTrue(auth.test('sha512', 'sha512'))
            self.assertFalse(auth.test('sha512', 'other'))
        self.assertFalse(auth.test('unknown', 'unknown'))


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(LoginModuleTestCase))
    suite.addTest(makeSuite(DigestAuthenticationTestCase))
    suite.addTest(makeSuite(BasicAuthenticationTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
